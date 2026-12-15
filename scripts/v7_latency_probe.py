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

Usage:  python scripts/v7_latency_probe.py --path v6 --minutes 20 --out C:/HT/data/temp/msas_v7/g0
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

ROOT = Path(__file__).resolve().parents[1]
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--path', choices=['v6', 'v7'], default='v6')
    ap.add_argument('--provider', default='binance', choices=list(WS_BASE))
    ap.add_argument('--symbol', default='BTCUSDT')
    ap.add_argument('--tf', default='M1', choices=list(TF_WS))
    ap.add_argument('--minutes', type=float, default=20)
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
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
