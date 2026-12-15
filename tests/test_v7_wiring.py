"""V7 wiring (offline): plugin host receives gateway events; diagnostics endpoints are served."""
from __future__ import annotations

import http.client
import io
import json
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'app'), str(ROOT / 'tests')]
import server  # noqa: E402
from market_gateway import config as C  # noqa: E402
from market_gateway.adapters import PROVIDERS  # noqa: E402
from market_gateway.manager import LiveManager  # noqa: E402
from plugins.runtime import PluginHost  # noqa: E402
from test_live_gateway import M1, T0, FakeExchange  # noqa: E402


class TestWiring(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        tmp = Path(self.tmp.name)
        self.fake = FakeExchange()
        for i in range(5):
            self.fake.add(i, 100 + i, 101 + i, 99 + i, 100.5 + i, 1.0)
        self.fake.now = T0 + 5 * M1
        cfg = C.load(tmp / 'none.json', {
            'realtime': {'enabled': True, 'autostart': [], 'history_limit': 50,
                         'finality_settle_ms': {p: 0 for p in PROVIDERS}},
            'storage': {'data_dir': str(tmp)}}, env={})
        self.assertEqual(cfg['plugins'], {'enabled': [], 'config': {}})
        self.mgr = LiveManager(cfg, fetch=self.fake, start_threads=False)
        self.mgr.plugin_host = PluginHost(enabled=['jsonl_export@1.0.0'], data_dir=tmp / 'plugins',
                                          log=lambda s: None)
        self.addCleanup(self.mgr.stop)

    def test_plugin_gets_closed_candles_and_cannot_mutate_them(self):
        s = self.mgr.subscribe('binance', 'BTCUSDT', 'M1')
        s.step()
        self.fake.add(5, 105, 106, 104, 105.5, 1.0)
        self.fake.now = T0 + 6 * M1
        s.step()
        self.assertTrue(self.mgr.plugin_host.flush())
        files = list((Path(self.tmp.name) / 'plugins').rglob('events.jsonl'))
        self.assertEqual(len(files), 1, files)
        rows = [json.loads(x) for x in files[0].read_text(encoding='utf-8').splitlines()]
        closed = [r for r in rows if r['kind'] == 'candle.closed']
        self.assertTrue(closed, rows)
        self.assertEqual(closed[-1]['data']['candle']['close'], 105.5)
        # the ring event is untouched by whatever the plugin did with its copy
        self.assertEqual([e for e in s.ring if e['type'] == 'candle.closed'][-1]['candle']['close'], 105.5)

    def test_diagnostics_endpoints(self):
        self.mgr.subscribe('binance', 'BTCUSDT', 'M1').step()
        old_live, old_token = server.LIVE, server.API_TOKEN
        server.LIVE, server.API_TOKEN = self.mgr, None
        http_srv = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=http_srv.serve_forever, daemon=True).start()
        try:
            def get(path):
                c = http.client.HTTPConnection('127.0.0.1', http_srv.server_port, timeout=10)
                c.request('GET', path)
                r = c.getresponse()
                body = r.read()
                c.close()
                return r.status, r.getheader('Content-Type'), body
            with redirect_stderr(io.StringIO()):
                st, ct, body = get('/api/diagnostics/metrics')
                self.assertEqual(st, 200)
                self.assertTrue(ct.startswith('text/plain; version=0.0.4'), ct)
                self.assertIn(b'# TYPE', body)
                st, ct, body = get('/api/diagnostics/snapshot')
                self.assertEqual(st, 200)
                self.assertIsInstance(json.loads(body), dict)
                self.assertEqual(get('/api/diagnostics/nope')[0], 404)
        finally:
            http_srv.shutdown()
            http_srv.server_close()
            server.LIVE, server.API_TOKEN = old_live, old_token


if __name__ == '__main__':
    unittest.main()
