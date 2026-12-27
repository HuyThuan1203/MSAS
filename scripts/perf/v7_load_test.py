"""V7 G3 synthetic load test (private diagnostic; synthetic data, not market data).

N series on the real gateway (stream path, REST reconcile against a local fake,
server-side engine worker on) and C SSE clients over real HTTP, each client
watching N/C series. Time is accelerated: every series closes one M1 candle per
``--bar-seconds`` and receives ``--trades`` trades per second.

Checks: every closed candle reaches every connected client in order with no
gap (else the client must have received ``resync``), publish -> client receive
latency, engine queue/latency, process CPU and RSS.

  python scripts/perf/v7_load_test.py --series 100 --clients 20 --seconds 120 --out qa-artifacts/v7
"""
from __future__ import annotations

import argparse
import ctypes
import http.client
import json
import os
import random
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / 'app'), str(ROOT / 'tests'), str(ROOT / 'scripts' / 'perf')]
import server  # noqa: E402
from market_gateway import config as C  # noqa: E402
from market_gateway.adapters import PROVIDERS, Bar  # noqa: E402
from market_gateway.manager import LiveManager  # noqa: E402
from test_live_gateway import M1, T0, FakeExchange  # noqa: E402
from v7_latency_probe import dist  # noqa: E402


def rss_mb(pid=None):
    """Working set (Windows) / max RSS (POSIX self only) in MB; pid=None is this process."""
    if os.name != 'nt':
        if pid is not None:
            try:
                with open(f'/proc/{pid}/status') as f:
                    return next(int(l.split()[1]) for l in f if l.startswith('VmRSS')) / 1024
            except (OSError, StopIteration):
                return None
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024

    class PMC(ctypes.Structure):
        _fields_ = [('cb', ctypes.c_ulong), ('PageFaultCount', ctypes.c_ulong), ('PeakWorkingSetSize', ctypes.c_size_t),
                    ('WorkingSetSize', ctypes.c_size_t), ('QuotaPeakPagedPoolUsage', ctypes.c_size_t),
                    ('QuotaPagedPoolUsage', ctypes.c_size_t), ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t),
                    ('QuotaNonPagedPoolUsage', ctypes.c_size_t), ('PagefileUsage', ctypes.c_size_t),
                    ('PeakPagefileUsage', ctypes.c_size_t)]
    pmc = PMC()
    pmc.cb = ctypes.sizeof(PMC)
    k32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
    k32.GetCurrentProcess.restype = ctypes.c_void_p
    k32.OpenProcess.restype = ctypes.c_void_p
    psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(PMC), ctypes.c_ulong]
    h = k32.GetCurrentProcess() if pid is None else k32.OpenProcess(0x1000 | 0x0010, False, pid)
    if not h:
        return None
    ok = psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb)
    if pid is not None:
        k32.CloseHandle(ctypes.c_void_p(h))
    return pmc.WorkingSetSize / 2**20 if ok else None


def slope_mb_per_min(samples, warmup=0.3):
    """Least-squares slope of (seconds, MB) after the warm-up fraction."""
    pts = [(t, v) for t, v in samples if v is not None]
    pts = pts[int(len(pts) * warmup):]
    if len(pts) < 3:
        return None
    n = len(pts)
    mt, mv = sum(t for t, _ in pts) / n, sum(v for _, v in pts) / n
    den = sum((t - mt) ** 2 for t, _ in pts)
    return round(60 * sum((t - mt) * (v - mv) for t, v in pts) / den, 3) if den else None


class SynthHub:
    instances = []

    def __init__(self, provider):
        self.provider, self.sinks = provider, []
        SynthHub.instances.append(self)

    def add(self, streams, sink):
        self.sinks.append(sink)
        sink.on_stream_state(True, 'synthetic stream')

    def remove(self, sink):
        if sink in self.sinks:
            self.sinks.remove(sink)

    def stop(self):
        pass

    def status(self):
        return {'provider': 'synthetic', 'up': True, 'streams': len(self.sinks)}


class Client(threading.Thread):
    def __init__(self, port, keys):
        super().__init__(daemon=True)
        self.port, self.keys = port, keys
        self.lat_closed, self.lat_partial = [], []
        self.stages = {'receive_to_normalize': [], 'normalize_to_commit': [], 'commit_to_publish': [], 'receive_to_client': []}
        self.closed = {k: [] for k in keys}
        self.resynced = {k: 0 for k in keys}
        self.resyncs = 0
        self.errors = []
        self.stop = threading.Event()

    def run(self):
        threads = [threading.Thread(target=self.read, args=(k,), daemon=True) for k in self.keys]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    def read(self, key):
        try:
            conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=30)
            hist = json.loads(self._get(f'/api/live/history?subscription_id={key}'))
            after = hist['live']['last_event_id']
            conn.request('GET', f'/api/live/events?subscription_id={key}&after={after}')
            resp = conn.getresponse()
            data = []
            while not self.stop.is_set():
                line = resp.readline()
                if not line:
                    break
                line = line.decode().rstrip('\n')
                if line.startswith('data: '):
                    data.append(line[6:])
                elif line == '' and data:
                    ev = json.loads(''.join(data))
                    data = []
                    now = time.time_ns() / 1e6
                    if ev.get('type') == 'resync':
                        self.resyncs += 1
                        self.resynced[key] += 1
                        continue
                    if ev['type'] == 'candle.closed':
                        self.lat_closed.append(now - ev['emit_ms'])
                        tr = ev.get('trace') or {}
                        r, n, c, p = (tr.get(k) for k in ('receive_ms', 'normalize_ms', 'commit_ms', 'publish_ms'))
                        if None not in (r, n, c, p) and ev.get('transport') == 'ws':
                            self.stages['receive_to_normalize'].append(n - r)
                            self.stages['normalize_to_commit'].append(c - n)
                            self.stages['commit_to_publish'].append(p - c)
                            self.stages['receive_to_client'].append(now - r)
                        self.closed[key].append(ev['candle']['index'])
                    elif ev['type'] == 'candle.partial':
                        self.lat_partial.append(now - ev['emit_ms'])
            conn.close()
        except Exception as exc:
            self.errors.append(f'{key}: {type(exc).__name__}: {exc}')

    def _get(self, path):
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=30)
        c.request('GET', path)
        body = c.getresponse().read()
        c.close()
        return body


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--series', type=int, default=100)
    ap.add_argument('--clients', type=int, default=20)
    ap.add_argument('--seconds', type=float, default=120)
    ap.add_argument('--bar-seconds', type=float, default=1.0)
    ap.add_argument('--trades', type=float, default=10.0, help='trades per second per series')
    ap.add_argument('--engine', default='auto', choices=['auto', 'off'])
    ap.add_argument('--burst', type=int, default=0, help='finals per series injected at once at --burst-at (overload)')
    ap.add_argument('--burst-at', type=float, default=0.5, help='fraction of --seconds when the burst is injected')
    ap.add_argument('--warmup', type=float, default=0.3, help='fraction of RSS samples ignored for the slope')
    ap.add_argument('--drain-seconds', type=float, default=120, help='max wait for backlog drain after the run')
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    tag = f'load_{a.series}s_{a.clients}c_{time.strftime("%Y%m%dT%H%M%S")}'
    rng = random.Random(7)
    fake = FakeExchange()
    price = 100.0
    for i in range(100):
        o = price
        price = max(1.0, price + rng.uniform(-1, 1))
        fake.add(i, o, max(o, price) + rng.random(), min(o, price) - rng.random(), price, 1.0)
    fake.now = T0 + 100 * M1
    tmp = tempfile.mkdtemp(prefix='msas_v7_load_')
    cfg = C.load(Path(tmp) / 'none.json', {'realtime': {
        'enabled': True, 'autostart': [], 'history_limit': 100, 'max_subscriptions': a.series + 5,
        'finality_settle_ms': {p: 0 for p in PROVIDERS}, 'engine_worker': a.engine, 'poll_seconds': 2.0,
        'ws_reconcile_seconds': 30}, 'storage': {'data_dir': tmp}}, env={})
    mgr = LiveManager(cfg, fetch=fake, start_threads=True, hub_factory=SynthHub)
    server.LIVE = mgr
    mgr.start()
    keys = []
    for n in range(a.series):
        sym = f'S{n:03d}USDT'
        keys.append(mgr.subscribe('binance', sym, 'M1').id)
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline and not all(mgr.get(k).bootstrapped and mgr.get(k).ws_up for k in keys):
        time.sleep(0.2)
    boot_ok = sum(mgr.get(k).bootstrapped for k in keys)
    http_srv = server.Server(("127.0.0.1", 0), server.Handler)
    http_srv.daemon_threads = True
    threading.Thread(target=http_srv.serve_forever, daemon=True).start()
    per = max(1, a.series // a.clients)
    clients = [Client(http_srv.server_port, keys[i * per:(i + 1) * per]) for i in range(a.clients)]
    for c in clients:
        c.start()
    time.sleep(3)

    series = [mgr.get(k) for k in keys]
    emitted = {k: 0 for k in keys}
    eng = mgr.engine
    samples = {'rss': [], 'node_rss': [], 'engine_depth': [], 'engine_age_ms': [], 'inbox_max': [], 'listener_max': [],
               'spool': []}
    stop_sampler = threading.Event()
    t_start, cpu0 = time.monotonic(), time.process_time()

    def sample():                     # queue depth / age / RSS every 0.5 s (separate thread: no effect on correctness)
        while not stop_sampler.wait(0.5):
            ts = time.monotonic() - t_start
            samples['rss'].append((ts, rss_mb()))
            if eng is not None:
                samples['node_rss'].append((ts, rss_mb(eng.proc.pid) if eng.proc else None))
                if hasattr(eng, 'metrics'):
                    st = eng.metrics()
                else:                          # older host: depth and age from the raw queue
                    q = list(eng.queue)[:1]
                    st = {'queued': len(eng.queue), 'oldest_ms': (time.perf_counter() - q[0]['_enq']) * 1000 if q else 0}
                samples['engine_depth'].append((ts, st['queued']))
                samples['engine_age_ms'].append((ts, st.get('oldest_ms')))
                samples['spool'].append((ts, st.get('spooled', 0)))
            samples['inbox_max'].append((ts, max(len(s._inbox) for s in series)))
            samples['listener_max'].append((ts, max([l.queue.qsize() for s in series for l in list(s.listeners)] or [0])))
    threading.Thread(target=sample, daemon=True).start()
    rss_start = rss_mb()
    bar = 100
    next_bar = time.monotonic() + a.bar_seconds
    trade_gap = 1.0 / max(a.trades, 0.001)
    next_trade = time.monotonic()
    tick = 0
    burst_done = a.burst <= 0

    def close_bar():
        nonlocal bar, price
        o = price
        price = max(1.0, price + rng.uniform(-1, 1))
        row = (o, max(o, price) + rng.random(), min(o, price) - rng.random(), price, 1.0)
        fake.candles[T0 + bar * M1] = row
        fb = Bar(T0 + bar * M1, *row, True)
        for s in series:
            s.on_stream('k', 'kline', (fb, T0 + (bar + 1) * M1), time.time_ns() // 1_000_000)
            emitted[s.id] += 1
        bar += 1
        fake.now = T0 + bar * M1

    while time.monotonic() - t_start < a.seconds:
        now = time.monotonic()
        if not burst_done and now - t_start >= a.seconds * a.burst_at:
            burst_done = True
            burst_t0 = time.monotonic()
            for _ in range(a.burst):                 # overload: a whole backlog of finals arrives at once
                close_bar()
            burst_inject_ms = (time.monotonic() - burst_t0) * 1000
            next_bar = time.monotonic() + a.bar_seconds
            continue
        if now >= next_trade:
            next_trade += trade_gap
            tick += 1
            open_ms = T0 + bar * M1
            p = price + rng.uniform(-0.5, 0.5)
            t_ms = open_ms + int(min(0.999, (tick % 50) / 50) * M1)
            for s in series:
                s.on_stream('t', 'trade', (t_ms, p, t_ms), time.time_ns() // 1_000_000)
            if tick % 5 == 0:
                kb = Bar(open_ms, price, price + 1, price - 1, p, 1.0, False)
                for s in series:
                    s.on_stream('k', 'kline', (kb, t_ms), time.time_ns() // 1_000_000)
        if now >= next_bar:
            next_bar += a.bar_seconds
            close_bar()
            tick = 0
        time.sleep(0.001)
    wall = time.monotonic() - t_start
    cpu = time.process_time() - cpu0

    def delivered(c, k):
        return len(c.closed[k]) >= emitted[k] or c.resynced[k] > 0
    drain_t0 = time.monotonic()                     # recovery: wait for the backlog, bounded (not a fixed sleep)
    while time.monotonic() - drain_t0 < a.drain_seconds:
        engine_idle = eng is None or (not eng.queue and eng.idle.is_set() and not getattr(eng, 'spooled', 0))
        if engine_idle and all(delivered(c, k) for c in clients for k in c.keys) and \
                all(not s._inbox for s in series):
            break
        time.sleep(0.05)
    drain_s = time.monotonic() - drain_t0
    stop_sampler.set()
    for c in clients:
        c.stop.set()
    engine = eng.status() if eng else None
    finals_ok, gaps, lost, conns = [], [], 0, 0
    for c in clients:
        for k, idx in c.closed.items():
            conns += 1
            contiguous = all(b == a2 + 1 for a2, b in zip(idx, idx[1:]))
            finals_ok.append(len(idx))
            if not contiguous:
                gaps.append(k)
            if c.resynced[k] == 0:
                lost += max(0, emitted[k] - len(idx))
    store_rows = {k: len(mgr.get(k).candles) for k in keys[:3]}
    inbox_shed = sum(getattr(s, 'inbox_shed', 0) for s in series)
    mgr.stop()
    http_srv.shutdown()
    lat_c = [x for c in clients for x in c.lat_closed]
    lat_p = [x for c in clients for x in c.lat_partial]
    peak = lambda key: max([v for _, v in samples[key] if v is not None] or [0])
    summary = {
        'tag': tag, 'synthetic': True, 'series': a.series, 'clients': a.clients, 'connections': conns,
        'bootstrapped': boot_ok, 'seconds': round(wall, 1), 'bars_per_series': bar - 100,
        'trades_per_sec_total': a.trades * a.series, 'engine_mode': a.engine, 'burst_finals_per_series': a.burst,
        'burst_inject_ms': round(burst_inject_ms, 1) if a.burst > 0 else None,
        'finals_emitted_per_series': min(emitted.values()) if emitted else 0,
        'finals_emitted_total': sum(emitted.values()),
        'finals_received_min': min(finals_ok) if finals_ok else 0, 'finals_received_max': max(finals_ok) if finals_ok else 0,
        'finals_lost_without_resync': lost, 'connections_with_gap': len(gaps), 'resyncs': sum(c.resyncs for c in clients),
        'inbox_shed_to_rest_repair': inbox_shed,
        'drain_seconds': round(drain_s, 2),
        'client_errors': [e for c in clients for e in c.errors][:5],
        'publish_to_client_closed_ms': dist(lat_c), 'publish_to_client_partial_ms': dist(lat_p),
        'closed_stage_ms': {k: dist([x for c in clients for x in c.stages[k]]) for k in clients[0].stages} if clients else {},
        'engine_queue_depth_max': peak('engine_depth'), 'engine_queue_age_ms_max': peak('engine_age_ms'),
        'engine_spool_max': peak('spool'),
        'series_inbox_max': peak('inbox_max'), 'listener_queue_max': peak('listener_max'),
        'cpu_percent_of_one_core': round(100 * cpu / wall, 1), 'rss_mb_start': round(rss_start, 1),
        'rss_mb_end': round(samples['rss'][-1][1], 1) if samples['rss'] else None,
        'rss_mb_max': round(peak('rss'), 1),
        'rss_slope_mb_per_min_after_warmup': slope_mb_per_min(samples['rss'], a.warmup),
        'rss_mb_last_quarter_delta': round(samples['rss'][-1][1] - samples['rss'][len(samples['rss']) * 3 // 4][1], 1)
        if len(samples['rss']) > 8 else None,
        'node_rss_mb_max': round(peak('node_rss'), 1) if samples['node_rss'] else None,
        'node_rss_slope_mb_per_min_after_warmup': slope_mb_per_min(samples['node_rss'], a.warmup), 'warmup_fraction': a.warmup,
        'ring_kb_per_series_max': round(max(s.ring.nbytes() for s in series) / 1024, 1) if hasattr(series[0].ring, 'nbytes') else None,
        'engine': engine, 'sample_rows': store_rows,
        'limitations': ['synthetic accelerated clock (1 M1 bar per bar-seconds)', 'single host, localhost HTTP',
                        'one Python process (gateway + HTTP + clients share the GIL; client cost included in CPU)',
                        'RSS = working set sampled every 0.5 s; slope = least squares after the first 30 % of samples',
                        'stage times come from the event trace (integer ms, one host clock, +-1 ms resolution)'],
    }
    (out / f'{tag}.summary.json').write_text(json.dumps(summary, indent=1), encoding='utf-8')
    print(json.dumps(summary, indent=1))


if __name__ == '__main__':
    main()
