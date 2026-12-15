"""V7 G3 synthetic load test (private diagnostic; synthetic data, not market data).

N series on the real gateway (stream path, REST reconcile against a local fake,
server-side engine worker on) and C SSE clients over real HTTP, each client
watching N/C series. Time is accelerated: every series closes one M1 candle per
``--bar-seconds`` and receives ``--trades`` trades per second.

Checks: every closed candle reaches every connected client in order with no
gap (else the client must have received ``resync``), publish -> client receive
latency, engine queue/latency, process CPU and RSS.

  python scripts/v7_load_test.py --series 100 --clients 20 --seconds 120 --out C:/HT/data/temp/msas_v7/g3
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

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'app'), str(ROOT / 'tests'), str(ROOT / 'scripts')]
import server  # noqa: E402
from market_gateway import config as C  # noqa: E402
from market_gateway.adapters import PROVIDERS, Bar  # noqa: E402
from market_gateway.manager import LiveManager  # noqa: E402
from test_live_gateway import M1, T0, FakeExchange  # noqa: E402
from v7_latency_probe import dist  # noqa: E402


def rss_mb():
    if os.name != 'nt':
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
    psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(PMC), ctypes.c_ulong]
    psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
    return pmc.WorkingSetSize / 2**20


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
        self.closed = {k: [] for k in keys}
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
                        continue
                    if ev['type'] == 'candle.closed':
                        self.lat_closed.append(now - ev['emit_ms'])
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
    http_srv = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
    http_srv.daemon_threads = True
    threading.Thread(target=http_srv.serve_forever, daemon=True).start()
    per = max(1, a.series // a.clients)
    clients = [Client(http_srv.server_port, keys[i * per:(i + 1) * per]) for i in range(a.clients)]
    for c in clients:
        c.start()
    time.sleep(3)

    series = [mgr.get(k) for k in keys]
    emitted = {k: 0 for k in keys}
    t_start, cpu0 = time.monotonic(), time.process_time()
    rss_start = rss_mb()
    bar = 100
    rss_samples = []
    next_bar = time.monotonic() + a.bar_seconds
    trade_gap = 1.0 / max(a.trades, 0.001)
    next_trade = time.monotonic()
    tick = 0
    while time.monotonic() - t_start < a.seconds:
        now = time.monotonic()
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
            tick = 0
            rss_samples.append(rss_mb())
        time.sleep(0.001)
    wall = time.monotonic() - t_start
    cpu = time.process_time() - cpu0
    time.sleep(3)                                  # let the last finals drain
    for c in clients:
        c.stop.set()
    engine = mgr.engine.status() if mgr.engine else None
    finals_ok = []
    gaps = []
    for c in clients:
        for k, idx in c.closed.items():
            contiguous = all(b == a2 + 1 for a2, b in zip(idx, idx[1:]))
            finals_ok.append(len(idx))
            if not contiguous:
                gaps.append(k)
    store_rows = {k: len(mgr.get(k).candles) for k in keys[:3]}
    mgr.stop()
    http_srv.shutdown()
    lat_c = [x for c in clients for x in c.lat_closed]
    lat_p = [x for c in clients for x in c.lat_partial]
    summary = {
        'tag': tag, 'synthetic': True, 'series': a.series, 'clients': a.clients, 'connections': per * a.clients,
        'bootstrapped': boot_ok, 'seconds': round(wall, 1), 'bars_per_series': bar - 100,
        'trades_per_sec_total': a.trades * a.series, 'engine_mode': a.engine,
        'finals_emitted_per_series': min(emitted.values()) if emitted else 0,
        'finals_received_min': min(finals_ok) if finals_ok else 0, 'finals_received_max': max(finals_ok) if finals_ok else 0,
        'connections_with_gap': len(gaps), 'resyncs': sum(c.resyncs for c in clients),
        'client_errors': [e for c in clients for e in c.errors][:5],
        'publish_to_client_closed_ms': dist(lat_c), 'publish_to_client_partial_ms': dist(lat_p),
        'cpu_percent_of_one_core': round(100 * cpu / wall, 1), 'rss_mb_start': round(rss_start, 1),
        'rss_mb_end': round(rss_samples[-1], 1) if rss_samples else None,
        'rss_mb_max': round(max(rss_samples), 1) if rss_samples else None,
        'engine': engine, 'sample_rows': store_rows,
        'limitations': ['synthetic accelerated clock (1 M1 bar per bar-seconds)', 'single host, localhost HTTP',
                        'one Python process (gateway + HTTP + clients share the GIL; client cost included in CPU)',
                        'Node engine worker CPU/RSS not included in rss/cpu above'],
    }
    (out / f'{tag}.summary.json').write_text(json.dumps(summary, indent=1), encoding='utf-8')
    print(json.dumps(summary, indent=1))


if __name__ == '__main__':
    main()
