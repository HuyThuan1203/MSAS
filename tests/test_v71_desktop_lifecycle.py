"""G5 I17: one desktop service lifecycle (app/desktop_service.py) for both desktop entries.

Runs the same run_self_test the packaged entries run (--self-test / --live-test), on a staged payload,
with the session engine under Node (the packaged build uses msas_engine.exe; see the builder)."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'app'), str(ROOT / 'scripts')]
import build_desktop_windows as B  # noqa: E402
import desktop_service as D  # noqa: E402
import server  # noqa: E402
from engine_worker.native_session import node_command  # noqa: E402

NODE = shutil.which('node')


@unittest.skipUnless(NODE, 'node required (qa_gate --require-node fails without it)')
class LifecycleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.bundle = Path(cls.tmp.name) / 'bundle'
        B.stage_payload(cls.bundle)
        cls.saved = (server.STATIC, server.SAMPLES, dict(server.BUILTIN), server.LEGACY_DATA, server.APP_VERSION,
                     server.CONFIG, server.DATA)

    @classmethod
    def tearDownClass(cls):
        (server.STATIC, server.SAMPLES, builtin, server.LEGACY_DATA, server.APP_VERSION, cfg, data) = cls.saved
        server.BUILTIN = builtin
        server.CONFIG, server.DATA = cfg, data
        cls.tmp.cleanup()

    def tearDown(self):
        (server.STATIC, server.SAMPLES, builtin) = self.saved[:3]
        server.BUILTIN = dict(builtin)

    def run_mode(self, mode):
        home = Path(self.tmp.name) / ('home-' + mode)
        report = Path(self.tmp.name) / (mode + '.json')
        result = D.run_self_test(self.bundle, home, node_command(), report, mode=mode)
        self.assertEqual(result['status'], 'PASS')
        self.assertEqual(json.loads(report.read_text('utf-8'))['status'], 'PASS')
        c = result['checks']
        self.assertEqual(c['core_js_routes_404'], len(D.CORE_ROUTES))
        self.assertEqual(c['shutdown'], {'native_exited': True, 'port_released': True, 'second_instance_refused': True,
                                         'restart_same_home': True})
        self.assertGreaterEqual(c['crash_recovery']['restarts'], 1)
        self.assertIsNone(server.LIVE)
        self.assertIsNone(server.DESKTOP_ENGINE)
        return c

    def test_replay_lifecycle(self):
        c = self.run_mode('replay')
        self.assertEqual(c['replay_prefixes'], 40)

    def test_simulated_live_lifecycle(self):
        c = self.run_mode('simulated')
        self.assertGreaterEqual(c['gateway_simulated']['appended_live'], 1)

    def test_config_policy(self):
        home = Path(self.tmp.name) / 'home-config'
        home.mkdir()
        (home / 'msas.config.json').write_text(json.dumps({
            'notifications': {'enabled': True}, 'server': {'host': '0.0.0.0'},
            'realtime': {'autostart': [{'provider': 'okx', 'symbol': 'BTC-USDT', 'timeframes': ['M5']}]}}), encoding='utf-8')
        cfg = D.desktop_config(home, 'gui')
        self.assertFalse(cfg['notifications']['enabled'])                 # external notifications stay OFF
        self.assertEqual(cfg['server']['host'], '127.0.0.1')              # loopback only
        self.assertEqual(cfg['realtime']['autostart'][0]['provider'], 'okx')   # the user file beats desktop defaults
        self.assertEqual(cfg['realtime']['engine_worker'], 'off')          # no silent use of a host Node
        self.assertEqual(cfg['plugins']['enabled'], [])                    # trusted plugins only when enabled
        self.assertFalse(D.desktop_config(home, 'replay')['realtime']['enabled'])
        sim = D.desktop_config(home, 'simulated')['realtime']
        self.assertTrue(sim['simulator'] and sim['default_provider'] == 'simulated')

    def test_services_start_once(self):
        cfg = D.desktop_config(Path(self.tmp.name) / 'home-once', 'replay')
        server.start_services(cfg, notifications=False)      # realtime off: nothing to start
        self.assertIsNone(server.LIVE)
        server.stop_services()
        server.stop_services()                               # idempotent


class WebServerTest(unittest.TestCase):
    def test_desktop_route_absent_on_the_web_server(self):
        import threading
        import urllib.error
        import urllib.request
        self.assertIsNone(server.DESKTOP_ENGINE)
        http = server.Server(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        try:
            req = urllib.request.Request(f'http://127.0.0.1:{http.server_port}/api/desktop/analyze', data=b'{}',
                                         headers={'Content-Type': 'application/json'})
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=10)
            self.assertEqual(ctx.exception.code, 404)
        finally:
            http.shutdown()
            http.server_close()


class PortProbeTest(unittest.TestCase):
    def test_port_free_sees_a_listener_but_not_time_wait(self):
        import socket
        srv = socket.socket()
        srv.bind(('127.0.0.1', 0))
        srv.listen(8)
        port = srv.getsockname()[1]
        self.assertFalse(D.port_free(port), 'a live listener must count as bound')
        cli = socket.create_connection(('127.0.0.1', port))
        conn, _ = srv.accept()
        conn.close()                                    # server closes first: TIME_WAIT stays on the server side
        cli.close()
        srv.close()
        self.assertTrue(D.port_free(port), 'TIME_WAIT leftovers are not a running server')



if __name__ == '__main__':
    unittest.main()
