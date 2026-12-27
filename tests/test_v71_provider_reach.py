"""V7.1 G7 / I25: scripts/perf/v71_provider_reach.py classification and output, against local fake servers only."""
from __future__ import annotations

import http.server
import json
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests'), str(ROOT / 'scripts' / 'perf')]
import v71_provider_reach as R  # noqa: E402
from market_gateway.adapters import BybitSpot  # noqa: E402
from v71_provider_ws_harness import FakeVenue, text, wait_for  # noqa: E402
from test_v7_stream import frame  # noqa: E402


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        code = int(self.path.strip('/').split('?')[0] or 200)
        body = json.dumps({'time': 1_700_000_000_000}).encode()
        self.send_response(code)
        self.send_header('Content-Length', str(len(body) if code == 200 else 0))
        self.end_headers()
        if code == 200:
            self.wfile.write(body)


class TestRest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f'http://127.0.0.1:{cls.srv.server_address[1]}'

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def test_statuses_are_classified_without_payload(self):
        want = {451: 'region_block', 403: 'forbidden_or_waf', 429: 'rate_limited', 503: 'server_error', 404: 'http_error'}
        for code, label in want.items():
            r = R.probe_rest(f'{self.base}/{code}', lambda j: j['time'])
            self.assertEqual((r['status'], r['http_status']), (label, code), code)
            self.assertNotIn('clock', r)

    def test_ok_records_clock_offset_and_uncertainty_from_the_lowest_rtt_sample(self):
        r = R.probe_rest(f'{self.base}/200', lambda j: j['time'], samples=3, pause=0)
        self.assertEqual((r['status'], r['http_status'], r['samples']), ('ok', 200, 3))
        self.assertEqual(set(r['clock']), {'offset_ms', 'min_rtt_ms', 'resolution_ms', 'uncertainty_ms'})
        self.assertAlmostEqual(r['clock']['uncertainty_ms'], r['clock']['min_rtt_ms'] / 2, delta=0.1)

    def test_one_second_clock_widens_the_uncertainty(self):
        r = R.probe_rest(f'{self.base}/200', lambda j: j['time'], resolution_ms=1000)
        self.assertGreaterEqual(r['clock']['uncertainty_ms'], 500.0)

    def test_malformed_body_is_an_error_not_a_crash(self):
        r = R.probe_rest(f'{self.base}/200', lambda j: j['missing'])
        self.assertEqual(r['status'], 'error:KeyError')

    def test_refused_connection_is_reported(self):
        s = socket.socket()
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
        s.close()
        r = R.probe_rest(f'http://127.0.0.1:{port}/200', lambda j: j['time'], timeout=2)
        self.assertIn(r['status'], ('network_error', 'connection_reset', 'timeout'))

    def test_environment_proxies_are_ignored(self):
        with mock.patch.dict('os.environ', {'HTTP_PROXY': 'http://127.0.0.1:9', 'http_proxy': 'http://127.0.0.1:9'}):
            r = R.probe_rest(f'{self.base}/200', lambda j: j['time'])
        self.assertEqual(r['status'], 'ok')


class TestWs(unittest.TestCase):
    def tearDown(self):
        for v in getattr(self, 'venues', []):
            v.close()

    def venue(self, scripts):
        v = FakeVenue(scripts)
        self.venues = getattr(self, 'venues', []) + [v]
        return v

    def test_refusals_are_classified_by_http_status(self):
        for code, label in ((429, 'rate_limited'), (403, 'forbidden_or_waf'), (451, 'region_block')):
            v = self.venue([code])
            r = R.probe_ws(v.url('/x'), ['{}'], BybitSpot().ws_parse, first_frame_seconds=1)
            self.assertEqual((r['status'], r['http_status']), (label, code))

    def test_data_frame_is_counted_through_the_real_parser(self):
        frame = json.dumps({'topic': 'kline.1.BTCUSDT', 'type': 'snapshot', 'ts': 1_700_000_000_500, 'data': [{
            'start': 1_699_999_980_000, 'end': 1_700_000_039_999, 'interval': '1', 'open': '1', 'close': '1.5',
            'high': '2', 'low': '0.5', 'volume': '3', 'turnover': '1', 'confirm': False, 'timestamp': 1}]})

        subscribe = '{"op":"subscribe","args":["kline.1.BTCUSDT"]}'

        def script(conn, rec):
            # Model the venue protocol: ACK and kline follow an actual subscription.
            # The harness reader runs on another thread; without this bounded wait,
            # a fast probe can return before the reader records the sent message.
            if not wait_for(lambda: rec['got'] == [subscribe], timeout=4):
                return  # no ACK/data on a missing or incorrect subscription; assertions below fail
            text(conn, '{"success":true,"ret_msg":"subscribe","op":"subscribe"}')
            text(conn, 'garbage')
            text(conn, frame)
            rec['closed'].wait(3)

        v = self.venue([script])
        r = R.probe_ws(v.url('/'), [subscribe], BybitSpot().ws_parse,
                       first_frame_seconds=5)
        self.assertEqual((r['status'], r['frames'], r['data_frames'], r['unparsable_frames']), ('ok', 3, 1, 1))
        self.assertEqual(v.conns[0]['got'], [subscribe])

    def test_connected_but_silent_is_not_reported_as_ok(self):
        v = self.venue([FakeVenue.hold])
        r = R.probe_ws(v.url('/'), [], BybitSpot().ws_parse, first_frame_seconds=1.2)
        self.assertEqual((r['status'], r['data_frames']), ('connected_no_data', 0))

    CLOSED = ('closed_by_venue', 'network_error', 'connection_reset')

    def test_connection_closed_by_venue(self):
        # Abrupt TCP EOF through the real client path. The harness sends the FIN with shutdown(): a bare close()
        # from the script thread leaves the connection open on Linux while the reader thread blocks in recv(), and
        # the client then (correctly) reports connected_no_data. That was a harness defect, not a client one.
        v = self.venue([FakeVenue.drop])
        r = R.probe_ws(v.url('/'), [], BybitSpot().ws_parse, first_frame_seconds=2)
        self.assertIn(r['status'], self.CLOSED)
        self.assertEqual(r['data_frames'], 0)

    def test_close_frame_is_closed_by_venue(self):
        v = self.venue([lambda conn, rec: conn.sendall(frame(8, b'\x03\xe8bye'))])
        r = R.probe_ws(v.url('/'), [], BybitSpot().ws_parse, first_frame_seconds=2)
        self.assertEqual(r['status'], 'closed_by_venue')

    def test_tcp_reset_is_not_reported_as_connected(self):
        v = self.venue([FakeVenue.reset])
        r = R.probe_ws(v.url('/'), [], BybitSpot().ws_parse, first_frame_seconds=2)
        self.assertIn(r['status'], self.CLOSED)

    def test_silent_open_connection_stays_connected_no_data_even_when_it_ends_later(self):
        # negative control: a venue that never speaks and never closes inside the window must NOT be 'closed'
        v = self.venue([FakeVenue.hold])
        r = R.probe_ws(v.url('/'), [], BybitSpot().ws_parse, first_frame_seconds=1.2)
        self.assertEqual(r['status'], 'connected_no_data')


class TestPlanAndReport(unittest.TestCase):
    def test_every_plan_uses_the_real_adapter_and_public_urls(self):
        for pid in R.ORDER:
            url, msgs, parse, series = R.ws_plan(pid)
            self.assertTrue(url.startswith('wss://'), pid)
            self.assertNotIn(':8443', url.replace('stream.binance.com:9443', ''), pid)
            self.assertTrue(callable(parse))
            for m in msgs:
                self.assertNotIn('jwt', m.lower())
                self.assertNotIn('apikey', m.lower())
        self.assertEqual(R.ws_plan('coinbase')[3], 'BTCUSD/M5')
        self.assertIn('?streams=btcusdt@kline_1m', R.ws_plan('binance')[0])

    def test_report_is_written_and_marks_the_rules(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(R, 'probe_rest', return_value={'status': 'ok', 'http_status': 200}), \
                mock.patch.object(R, 'probe_ws', return_value={'status': 'region_block', 'http_status': 451}), \
                mock.patch.object(R.time, 'sleep'):
            out = Path(tmp) / 'sub' / 'reach.json'
            self.assertEqual(R.main(['--out', str(out), '--only', 'binance,bybit']), 0)
            rep = json.loads(out.read_text())
        self.assertEqual(sorted(rep['venues']), ['binance', 'bybit'])
        self.assertEqual(rep['venues']['binance']['ws']['status'], 'region_block')
        self.assertEqual(rep['rules'], {'public_only': True, 'credentials': False, 'proxy': False,
                                        'region_bypass': False, 'user_agent': R.UA, 'per_endpoint_cap_s': 20})

    def test_default_output_path_is_inside_the_ignored_artifact_directory(self):
        import re
        text_ = Path(R.__file__).read_text(encoding='utf-8')
        self.assertTrue(re.search(r"default='qa-artifacts/v71/provider-reach.json'", text_))
        self.assertIn('qa-artifacts/', (ROOT / '.gitignore').read_text())


if __name__ == '__main__':
    unittest.main()
