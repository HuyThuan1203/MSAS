"""Offline tests for market_gateway.diagnostics."""
from __future__ import annotations

import json
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from market_gateway import diagnostics as D  # noqa: E402
from plugins import PluginHost, Registry  # noqa: E402
from test_live_gateway import FakeExchange, manager  # noqa: E402

LINE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{([a-zA-Z_][a-zA-Z0-9_]*="([^"\\]|\\.)*"(,|(?=\})))*\})? (-?\d+(\.\d+)?([eE][-+]?\d+)?)$')


def parse(text):
    n = 0
    for ln in text.splitlines():
        if not ln or ln.startswith('# HELP ') or ln.startswith('# TYPE '):
            continue
        assert LINE.match(ln), ln
        n += 1
    return n


class Hub:
    def stop(self):
        pass

    def status(self):
        return {'provider': 'binance', 'up': True, 'streams': 2, 'connects': 3, 'messages': 10, 'errors': 1}


class TestDiagnostics(unittest.TestCase):
    def build(self, tmp):
        fake = FakeExchange()
        for i in range(6):
            fake.add(i, 1, 2, .5, 1.5)
        fake.now = fake.now + 6 * 60000
        mgr = manager(tmp, fake)
        mgr.subscribe('binance', 'BTCUSDT', 'M1')
        return mgr

    def test_metrics_parse_and_content(self):
        with tempfile.TemporaryDirectory() as t:
            mgr = self.build(t)
            mgr.hubs['x'] = Hub()
            h = PluginHost(Registry().discover(), enabled=['sma_overlay@1.0.0'], log=lambda s: None)
            try:
                text = D.metrics(mgr, h)
            finally:
                h.stop()
            self.assertGreater(parse(text), 20)
            self.assertIn('msas_series_status{series="', text)
            self.assertRegex(text, r'msas_series_status\{series="[^"]+",status="live"\} [01]')
            self.assertEqual(len(re.findall(r'msas_series_status\{[^}]*\} 1\n', text)), 1)   # one-hot
            for name in ('msas_series_closed_rows', 'msas_series_ring_size', 'msas_hub_up', 'msas_hub_connects_total',
                         'msas_process_cpu_seconds_total', 'msas_plugin_state{plugin="sma_overlay",state="ok"} 1'):
                self.assertIn(name, text)
            self.assertTrue(text.endswith('\n'))
            mgr.stop()

    def test_snapshot_json(self):
        with tempfile.TemporaryDirectory() as t:
            mgr = self.build(t)
            snap = D.snapshot(mgr)
            json.dumps(snap)
            self.assertEqual(len(snap['series']), 1)
            self.assertIn('ring_size', snap['series'][0])
            self.assertIn('rss_bytes', snap['process'])
            mgr.stop()

    def test_never_raises_with_missing_parts(self):
        class Bare:
            pass

        class Broken:
            engine = None
            hubs = {'a': object()}
            signal_listeners = None

            class series:
                @staticmethod
                def values():
                    raise RuntimeError('x')

        for m in (Bare(), Broken(), None):
            text = D.metrics(m)
            parse(text)
            json.dumps(D.snapshot(m))

        class Eng:
            def status(self):
                raise RuntimeError('boom')
        b = Broken()
        b.engine = Eng()
        parse(D.metrics(b))

    def test_engine_metrics(self):
        class Eng:
            def status(self):
                return {'running': True, 'queued': 2, 'restarts': 1, 'errors': 0, 'engine_ms_p50': 0.5,
                        'engine_ms_p95': 1.5, 'roundtrip_ms_p95': None}

        class M:
            series, hubs, signal_listeners, engine = {}, {}, [], Eng()
        text = D.metrics(M())
        self.assertIn('msas_engine_queued 2', text)
        self.assertNotIn('roundtrip', text)       # None skipped, not rendered
        parse(text)

    def test_process_figures(self):
        rss = D.process_rss_bytes()
        self.assertTrue(rss is None or rss > 1_000_000)

    def test_profiler_off_by_default_and_writes(self):
        with tempfile.TemporaryDirectory() as t:
            with D.Profiler(t) as p:
                sum(range(1000))
            self.assertEqual(p.files, [])
            with D.Profiler(t, cpu=True, mem=True) as p:
                sum(range(10000))
            self.assertEqual(len(p.files), 2)
            self.assertTrue(all(f.exists() for f in p.files))

    def test_does_not_hold_series_lock(self):
        with tempfile.TemporaryDirectory() as t:
            mgr = self.build(t)
            t0 = time.perf_counter()
            for _ in range(50):
                D.metrics(mgr)
            self.assertLess((time.perf_counter() - t0) / 50, 0.05)
            mgr.stop()


if __name__ == '__main__':
    unittest.main()
