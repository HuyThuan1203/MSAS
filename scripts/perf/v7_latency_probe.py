"""V7 G0 latency probe (private diagnostic; never commit its output).

Runs the REAL gateway path in-process (``--path v6`` = REST polling, ``v7`` =
WebSocket stream when available) next to an INDEPENDENT reference connection to
the same venue, instrument and price basis (Binance Spot last trade):

  reference  wss aggTrade (every trade, source time E)  + wss kline (k.x final flag)
  candidate  LiveManager events: candle.partial / candle.closed (emit_ms)

Clock: Binance /api/v3/time sampled before and after; offset = server - local
midpoint, uncertainty = min RTT / 2. No exchange publication time is invented:
"source close" is the candle's exclusive end on the provider clock.

Metrics (all in ms unless stated):
  forming_info_age   sampled every 100 ms: now - source instant of the newest
                     information the candidate is displaying (v6: REST snapshot
                     instant ~= receive - rtt/2; v7: trade E of last applied trade)
  forming_price_err  |candidate forming close - latest reference trade| in bps
  final_latency      candidate candle.closed emit - candle end (provider clock)
  ref_final_latency  reference k.x=true receive - candle end
  final_parity       candidate closed OHLCV == reference final kline OHLCV

Usage:  python scripts/perf/v7_latency_probe.py --path v6 --minutes 20 --out qa-artifacts/v7

Desktop mode (G5 I19, offline, synthetic data, no network):
  python scripts/perf/v7_latency_probe.py --desktop --engine <msas_engine.exe> --minutes 2 --out qa-artifacts/g5
  1. engine benchmarks at 1k/5k/20k candles: Node reference stream, persistent native session (warm append +
     analyze head, ui view with deltas), cold prefix (one process per analysis, as the old bridge), plus the
     50k-candle Node reference and the G4 worker.js 50k RSS decomposition;
  2. the staged desktop page in headless Chromium against the real desktop lifecycle (desktop_service) with the
     simulated feed: gateway receive -> commit -> publish -> page SSE receive -> native analysis -> paint.
  Packaged WebView2/WKWebView GUI is NOT measured here (packaging toolchain not installed).
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import statistics
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from market_gateway import config as C            # noqa: E402
from market_gateway.manager import LiveManager      # noqa: E402
from market_gateway.ws_client import WebSocket      # noqa: E402

WS_BASE = {'binance': 'wss://stream.binance.com:9443/stream?streams=',
           'binance_usdm': 'wss://fstream.binance.com/market/stream?streams='}
TIME_URL = {'binance': 'https://api.binance.com/api/v3/time', 'binance_usdm': 'https://fapi.binance.com/fapi/v1/time'}
TF_WS = {'M1': '1m', 'M3': '3m', 'M5': '5m', 'M15': '15m'}


def now_ms() -> float:
    return time.time_ns() / 1e6


def clock_offset(provider='binance', samples: int = 7):
    best = None
    for _ in range(samples):
        t0 = now_ms()
        with urllib.request.urlopen(TIME_URL[provider], timeout=5) as r:
            server = json.loads(r.read())['serverTime']
        t1 = now_ms()
        rtt = t1 - t0
        if best is None or rtt < best[1]:
            best = (server - (t0 + t1) / 2, rtt)
        time.sleep(0.2)
    return {'offset_ms': round(best[0], 1), 'min_rtt_ms': round(best[1], 1), 'uncertainty_ms': round(best[1] / 2, 1)}


def pct(values, q):
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo), 2)


def dist(values):
    return {'n': len(values), 'p50': pct(values, .5), 'p95': pct(values, .95), 'p99': pct(values, .99),
            'max': round(max(values), 2) if values else None,
            'mean': round(statistics.fmean(values), 2) if values else None}


class Reference(threading.Thread):
    """Independent same-venue reference: aggTrade + kline on one combined stream."""

    def __init__(self, provider, symbol, tf, log):
        super().__init__(daemon=True)
        s = symbol.lower()
        self.url = WS_BASE[provider] + f'{s}@aggTrade/{s}@kline_{TF_WS[tf]}'
        self.log = log
        self.lock = threading.Lock()
        self.last_trade = None          # (local_ms, E, price)
        self.finals = {}                # open_ms -> (local_ms, kline dict)
        self.kline_updates = []         # local_ms of each kline message
        self.trades = 0
        self.stop = threading.Event()
        self.reconnects = 0

    def run(self):
        while not self.stop.is_set():
            try:
                ws = WebSocket(self.url, timeout=10)
                ws.settimeout(30)
                while not self.stop.is_set():
                    msg = json.loads(ws.recv())
                    t = now_ms()
                    d = msg['data']
                    if d['e'] == 'aggTrade':
                        with self.lock:
                            self.last_trade = (t, d['E'], float(d['p']))
                            self.trades += 1
                    elif d['e'] == 'kline':
                        k = d['k']
                        with self.lock:
                            self.kline_updates.append(t)
                            if k['x']:
                                self.finals[k['t']] = (t, k)
                        if k['x']:
                            self.log.write(json.dumps({'src': 'ref', 'type': 'final', 'local_ms': t, 'E': d['E'],
                                                       'k': {x: k[x] for x in 'tTohlcvx'}}) + '\n')
                ws.close()
            except (OSError, socket.timeout, ValueError, KeyError) as exc:
                self.reconnects += 1
                self.log.write(json.dumps({'src': 'ref', 'type': 'error', 'local_ms': now_ms(), 'error': repr(exc)}) + '\n')
                time.sleep(2)


NODE_BENCH = r"""
const E=require(process.argv[2]+'/static/engine.js'),A=require(process.argv[2]+'/static/advanced_engine.js');
const {performance}=require('node:perf_hooks');
function synth(n,seed){let s=seed>>>0;const r=()=>((s=(Math.imul(s,1664525)+1013904223)>>>0)/4294967296);
 const out=[];let p=100;for(let j=0;j<n;j++){const o=p,c=Math.round((o+(r()-0.5)*8)*100)/100;
 out.push({index:j,time:new Date(Date.UTC(2026,0,1)+j*900000).toISOString().replace('.000Z','Z'),open:o,close:c,
  high:Math.round((Math.max(o,c)+r()*2)*100)/100,low:Math.round((Math.min(o,c)-r()*2)*100)/100,volume:null});p=c;}return out;}
const N=+process.argv[3],rows=synth(N,7),st=A.createStream(),lat=[];
const t0=performance.now();
for(const c of rows){const t=performance.now();st.append(c);lat.push(performance.now()-t);}
const total=performance.now()-t0;lat.sort((a,b)=>a-b);
const q=f=>+lat[Math.min(lat.length-1,Math.floor(f*(lat.length-1)))].toFixed(4);
let t=performance.now();const r=E.analyzePrefix(rows,N-1),a=A.analyzeAdvancedPrefix(rows,N-1,r);const coldMs=performance.now()-t;
global.gc&&global.gc();const m=process.memoryUsage();
const h=st.current(),v={...h,advanced:{...h.advanced}};delete v.candles;delete v.path;delete v.advanced._state;
console.log(JSON.stringify({n:N,stream_total_ms:+total.toFixed(1),append_ms:{p50:q(.5),p95:q(.95),p99:q(.99),max:q(1)},
 cold_prefix_ms:+coldMs.toFixed(1),rss_mb:+(m.rss/2**20).toFixed(1),heap_used_mb:+(m.heapUsed/2**20).toFixed(1),
 head_full_json_mb:+(JSON.stringify(h).length/1e6).toFixed(2),head_ui_json_mb:+(JSON.stringify(v).length/1e6).toFixed(2)}));
"""


def synth_rows(n, seed=7):
    out, s, p = [], seed, 100.0

    def r():
        nonlocal s
        s = (s * 1664525 + 1013904223) % 2**32
        return s / 2**32
    for j in range(n):
        o = p
        c = round(o + (r() - 0.5) * 8, 2)
        out.append({'index': j, 'time': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(1767225600 + j * 900)),
                    'open': o, 'close': c, 'high': round(max(o, c) + r() * 2, 2), 'low': round(min(o, c) - r() * 2, 2),
                    'volume': None})
        p = c
    return out


def engine_bench(engine: str, sizes=(1000, 5000, 20000), finals=200, big=50000) -> dict:
    import shutil
    import subprocess
    sys.path[:0] = [str(ROOT / 'scripts' / 'perf')]
    from engine_worker.native_session import NativeEngine
    from v7_load_test import rss_mb
    node = shutil.which('node')
    out = {'node_reference': [], 'native_session': [], 'cold_prefix_one_process': [], 'notes': []}
    script = Path(tempfile.mkdtemp(prefix='msas_g5_bench_')) / 'node_bench.cjs'
    script.write_text(NODE_BENCH, encoding='utf-8')
    for n in (*sizes, big):
        res = subprocess.run([node, '--expose-gc', str(script), str(ROOT), str(n)], capture_output=True, text=True, timeout=900)
        out['node_reference'].append(json.loads(res.stdout))
    for n in sizes:
        rows = synth_rows(n + finals)
        eng = NativeEngine([engine], timeout=600).start()
        try:
            t0 = time.perf_counter()
            hdr, _ = eng.call({'op': 'open', 'session': 'b', 'revision': 1, 'candles': rows[:n]})
            assert hdr['ok'], hdr
            hdr, first = eng.call({'op': 'analyze', 'session': 'b', 'revision': 1, 'index': n - 1})
            cold_open = (time.perf_counter() - t0) * 1000
            lens = json.loads(first)[0]['lens']
            native, rtt, size = [], [], []
            for k in range(finals):
                i = n + k
                t1 = time.perf_counter()
                h1, _ = eng.call({'op': 'append', 'session': 'b', 'revision': 2 + k, 'base': i, 'candles': [rows[i]]})
                h2, payload = eng.call({'op': 'analyze', 'session': 'b', 'revision': 2 + k, 'index': i,
                                        'base': {'index': i - 1, 'lens': lens}})
                rtt.append((time.perf_counter() - t1) * 1000)
                assert h1['ok'] and h2['ok'], (h1, h2)
                native.append(h1['ms'] + h2['ms'])
                size.append(len(payload))
                lens = json.loads(payload)[0]['lens']
            out['native_session'].append({'n': n, 'open_and_first_analysis_ms': round(cold_open, 1),
                                          'warm_final_native_ms': dist(native), 'warm_final_roundtrip_ms': dist(rtt),
                                          'payload_kb': dist([x / 1024 for x in size]), 'rss_mb': round(rss_mb(eng.pid()) or 0, 1)})
        finally:
            eng.stop()
        times = []
        for _ in range(3):                                # the old bridge: one process + the full prefix per analysis
            t2 = time.perf_counter()
            line = json.dumps({'id': 1, 'op': 'cold', 'candles': rows[:n], 'end': n - 1}) + '\n'
            p = subprocess.run([engine], input=line.encode(), capture_output=True, timeout=900)
            assert p.returncode == 0 and b'"ok":true' in p.stdout.split(b'\n')[0]
            times.append((time.perf_counter() - t2) * 1000)
        out['cold_prefix_one_process'].append({'n': n, 'ms': dist(times), 'request_mb': round(len(line) / 1e6, 2),
                                               'reply_mb': round(len(p.stdout) / 1e6, 2)})
    out['worker_js_50k'] = worker_rss(big)
    return out


def worker_rss(n: int) -> dict:
    """G4 finding: Node worker.js RSS after opening n candles, against the bare stream (node_reference)."""
    import shutil
    import subprocess
    sys.path[:0] = [str(ROOT / 'scripts' / 'perf')]
    from v7_load_test import rss_mb
    rows = synth_rows(n)
    cands = [{'open_ms': 1767225600000 + i * 900000, 'open': c['open'], 'high': c['high'], 'low': c['low'],
              'close': c['close'], 'volume': None, 'revision': 1} for i, c in enumerate(rows)]
    p = subprocess.Popen([shutil.which('node'), str(ROOT / 'engine_worker' / 'worker.js')], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, text=True, encoding='utf-8')
    p.stdout.readline()
    t0 = time.perf_counter()
    p.stdin.write(json.dumps({'op': 'open', 'key': 'k', 'provider': 'binance', 'symbol': 'BTCUSDT', 'tf': 'M15',
                              'lineage': 'bench', 'candles': cands}) + '\n')
    p.stdin.flush()
    reply = json.loads(p.stdout.readline())
    ms = (time.perf_counter() - t0) * 1000
    rss = rss_mb(p.pid)
    p.stdin.close()
    p.wait(timeout=30)
    return {'n': n, 'open_ms': round(ms, 1), 'rss_mb': round(rss or 0, 1), 'seeded_signals': reply.get('seeded')}


PAGE_HOOK = r"""
(()=>{window.__closed=[];const ES=window.EventSource;
 window.EventSource=function(url,opt){const es=new ES(url,opt);
  es.addEventListener('candle.closed',e=>{try{const ev=JSON.parse(e.data);
   window.__closed.push({index:ev.candle.index,page_ms:performance.timeOrigin+performance.now(),trace:ev.trace,transport:ev.transport});}catch(_){}});
  return es;};
 window.EventSource.prototype=ES.prototype;})();
"""


def desktop_page(engine: str, minutes: float) -> dict:
    sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'scripts'), str(ROOT / 'scripts' / 'perf')]
    import build_desktop_windows as B
    import desktop_service as D
    from playwright.sync_api import sync_playwright
    tmp = Path(tempfile.mkdtemp(prefix='msas_g5_page_'))
    B.stage_payload(tmp / 'bundle')
    svc = D.DesktopService(tmp / 'bundle', tmp / 'home', [engine], mode='simulated', port=0)
    url = svc.start()
    errors = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={'width': 1440, 'height': 900})
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.add_init_script(PAGE_HOOK)
            page.goto(url + '/')
            page.wait_for_function("window.MSASNativeBridge && window.MSASNativeBridge.stats().ok>0 && window.MSASStudio.isLive()",
                                   timeout=30000)
            time.sleep(minutes * 60)          # measurement window (data collection, not a correctness wait)
            closed = page.evaluate('window.__closed')
            stats = page.evaluate('MSASNativeBridge.stats()')
            browser.close()
    finally:
        engine_status = svc.engine.status()
        svc.stop()
    painted = {i: t for i, t in stats.pop('painted')}
    stages = {'gateway_receive_to_commit': [], 'commit_to_publish': [], 'publish_to_page_receive': [],
              'page_receive_to_paint': [], 'gateway_receive_to_paint': []}
    for c in closed:
        tr, t_paint = c['trace'] or {}, painted.get(c['index'])
        if tr.get('receive_ms') is None or t_paint is None:
            continue
        stages['gateway_receive_to_commit'].append(tr['commit_ms'] - tr['receive_ms'])
        stages['commit_to_publish'].append(tr['publish_ms'] - tr['commit_ms'])
        stages['publish_to_page_receive'].append(c['page_ms'] - tr['publish_ms'])
        stages['page_receive_to_paint'].append(t_paint - c['page_ms'])
        stages['gateway_receive_to_paint'].append(t_paint - tr['receive_ms'])
    return {'finals_seen': len(closed), 'finals_painted_matched': len(stages['gateway_receive_to_paint']),
            'stages_ms': {k: dist(v) for k, v in stages.items()}, 'bridge': stats, 'engine': engine_status,
            'page_errors': errors[:5],
            'clock': 'one host: Python time.time_ns vs Chromium performance.timeOrigin+now (wall clock); '
                     'trace fields are integer ms; uncertainty about +-1 ms',
            'limits': 'headless Chromium on the staged desktop payload, simulated 30x feed (transport rest), '
                      'not the packaged WebView2/WKWebView GUI'}


def desktop_main(a) -> None:
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    tag = f'desktop_{time.strftime("%Y%m%dT%H%M%S")}'
    engine = str(Path(a.engine).resolve())
    result = {'tag': tag, 'engine': Path(engine).name, 'python': sys.version.split()[0], 'synthetic': True}
    if not a.skip_bench:
        result['bench'] = engine_bench(engine)
    result['page'] = desktop_page(engine, a.minutes)
    (out / f'{tag}.summary.json').write_text(json.dumps(result, indent=1), encoding='utf-8')
    print(json.dumps(result, indent=1)[:6000])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--desktop', action='store_true', help='G5 desktop engine + page benchmarks (offline)')
    ap.add_argument('--engine', help='--desktop: path of msas_engine(.exe) (QuickJS-NG build of the session)')
    ap.add_argument('--skip-bench', action='store_true', help='--desktop: only the page measurement')
    ap.add_argument('--path', choices=['v6', 'v7'], default='v6')
    ap.add_argument('--provider', default='binance', choices=list(WS_BASE))
    ap.add_argument('--symbol', default='BTCUSDT')
    ap.add_argument('--tf', default='M1', choices=list(TF_WS))
    ap.add_argument('--minutes', type=float, default=20)
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    if a.desktop:
        return desktop_main(a)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    tag = f'{a.path}_{a.provider}_{a.symbol}_{a.tf}_{time.strftime("%Y%m%dT%H%M%S")}'
    log = open(out / f'{tag}.jsonl', 'w', encoding='utf-8', buffering=1)

    clk0 = clock_offset(a.provider)
    off = clk0['offset_ms']
    data_dir = tempfile.mkdtemp(prefix='msas_v7_probe_')
    overrides = {'realtime': {'enabled': True, 'default_provider': a.provider, 'autostart': [], 'additional_providers': [] if a.provider == 'binance' else [a.provider],
                              'fallback_providers': [], 'transport': 'ws' if a.path == 'v7' else 'rest'},
                 'storage': {'data_dir': data_dir}}
    cfg = C.load(path=os.devnull, overrides=overrides, env={})
    mgr = LiveManager(cfg)
    ref = Reference(a.provider, a.symbol, a.tf, log)
    ref.start()
    time.sleep(3)
    series = mgr.subscribe(a.provider, a.symbol, a.tf)
    lst = series.listen(None)

    state = {'partial': None}   # (info_source_ms_on_provider_clock, close)
    finals, partial_times, samples_age, samples_err = {}, [], [], []
    corrections = []
    rtt_half = clk0['min_rtt_ms'] / 2
    deadline = time.monotonic() + a.minutes * 60
    next_sample = time.monotonic() + 1

    def drain(timeout):
        try:
            ev = lst.queue.get(timeout=timeout)
        except Exception:
            return
        t = now_ms()
        typ = ev['type']
        rec = {'src': 'cand', 'type': typ, 'local_ms': t, 'emit_ms': ev.get('emit_ms')}
        if typ == 'candle.partial' and ev.get('candle'):
            c = ev['candle']
            src_ms = ev.get('source_event_ms')            # v7: trade E (provider clock)
            info = src_ms if src_ms else (ev['emit_ms'] + off - rtt_half)
            state['partial'] = (info, c['close'], c['open_ms'])
            partial_times.append(t)
            rec.update(open_ms=c['open_ms'], close=c['close'], info_ms=info)
        elif typ == 'candle.closed':
            c = ev['candle']
            finals[c['open_ms']] = (ev['emit_ms'] + off, c)
            rec.update(open_ms=c['open_ms'], close_ms=c['close_ms'], ohlcv=[c['open'], c['high'], c['low'], c['close'], c['volume']])
        elif typ == 'candle.corrected':
            corrections.append(ev['candle']['open_ms'])
            rec.update(open_ms=ev['candle']['open_ms'])
        elif typ == 'feed.status':
            rec.update(status=ev.get('status'), detail=ev.get('detail'))
        log.write(json.dumps(rec) + '\n')

    while time.monotonic() < deadline:
        drain(0.05)
        if time.monotonic() >= next_sample:
            next_sample += 0.1
            with ref.lock:
                lt = ref.last_trade
            p = state['partial']
            if p and lt and series.status == 'live':
                srv_now = now_ms() + off
                samples_age.append(srv_now - p[0])
                samples_err.append(abs(p[1] - lt[2]) / lt[2] * 1e4)
    ref.stop.set()
    mgr.stop()
    clk1 = clock_offset(a.provider)

    fin_lat, ref_lat, parity_ok, parity_bad, missing = [], [], 0, [], []
    with ref.lock:
        ref_finals = dict(ref.finals)
        kl = list(ref.kline_updates)
    for open_ms, (emit_srv, c) in sorted(finals.items()):
        if open_ms < min(ref_finals or [0]):
            continue        # closed before the reference connected (bootstrap history)
        fin_lat.append(emit_srv - c['close_ms'])
        r = ref_finals.get(open_ms)
        if not r:
            missing.append(open_ms)
            continue
        k = r[1]
        ref_ohlcv = [float(k['o']), float(k['h']), float(k['l']), float(k['c']), float(k['v'])]
        cand = [c['open'], c['high'], c['low'], c['close'], c['volume']]
        if all(abs(x - y) <= 1e-9 * max(1, abs(y)) for x, y in zip(cand, ref_ohlcv)):
            parity_ok += 1
        else:
            parity_bad.append({'open_ms': open_ms, 'candidate': cand, 'reference': ref_ohlcv})
    for open_ms, (t, k) in ref_finals.items():
        ref_lat.append(t + off - (k['T'] + 1))
    gaps = [b - a2 for a2, b in zip(partial_times, partial_times[1:])]
    kgaps = [b - a2 for a2, b in zip(kl, kl[1:])]
    summary = {
        'tag': tag, 'path': a.path, 'symbol': a.symbol, 'tf': a.tf, 'minutes': a.minutes,
        'provider': a.provider, 'price_basis': 'last_trade',
        'clock_before': clk0, 'clock_after': clk1, 'reference_trades': ref.trades,
        'reference_reconnects': ref.reconnects,
        'forming_info_age_ms': dist(samples_age), 'forming_price_err_bps': dist(samples_err),
        'candidate_partial_interval_ms': dist(gaps), 'reference_kline_interval_ms': dist(kgaps),
        'final_latency_ms': dist(fin_lat), 'reference_final_latency_ms': dist(ref_lat),
        'corrections_after_final': len(corrections),
        'final_parity': {'match': parity_ok, 'mismatch': len(parity_bad), 'missing_reference': len(missing),
                         'mismatches': parity_bad[:10]},
        'host': socket.gethostname()[:3] + '***', 'python': sys.version.split()[0],
        'limitations': ['local wall clock corrected by one Binance /time offset; uncertainty = min RTT/2',
                        'v6 forming info instant estimated as emit - min RTT/2 (REST snapshot time not published)',
                        'gateway level only: excludes SSE transport and browser paint (measured in G3)'],
    }
    (out / f'{tag}.summary.json').write_text(json.dumps(summary, indent=1), encoding='utf-8')
    print(json.dumps({k: summary[k] for k in ('tag', 'forming_info_age_ms', 'forming_price_err_bps',
                                              'final_latency_ms', 'reference_final_latency_ms', 'final_parity')}, indent=1))


if __name__ == '__main__':
    main()
