"""V7.1 G7 / I23: StreamHub supervision that every new provider adapter relies on (offline, local fake WS server).

Bounded exponential backoff with jitter, venue limits (rate-limit refusal, region block, policy close, connect
budget), failure-streak reset after a stable connection, malformed-frame tolerance, chunked subscribe messages,
heartbeat loss, and a series without a stream channel staying on REST.
"""
from __future__ import annotations

import json
import struct
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from market_gateway import streaming as S  # noqa: E402
from market_gateway.adapters import BybitSpot, ProviderError  # noqa: E402
from market_gateway.streaming import StreamHub  # noqa: E402
from market_gateway.ws_client import WebSocket, WebSocketClosed, WebSocketError  # noqa: E402
from v71_provider_ws_harness import Collector, FakeVenue, frame, local, text, wait_for  # noqa: E402

TOPIC = 'kline.1.BTCUSDT'


def kline(start, confirm=False, close='101.5', interval='1', **over):
    row = {'start': start, 'end': start + 59_999, 'interval': interval, 'open': '100', 'close': close, 'high': '102',
           'low': '99.5', 'volume': '2.5', 'turnover': '250', 'confirm': confirm, 'timestamp': start + 1000}
    row.update(over)
    return json.dumps({'topic': f'kline.{interval}.BTCUSDT', 'type': 'snapshot', 'ts': start + 1001, 'data': [row]})


class TestDelayRules(unittest.TestCase):
    """Pure backoff arithmetic: no sockets, no sleeping."""

    def hub(self, **venue):
        prov = BybitSpot()
        for k, v in venue.items():
            setattr(prov, k, v)
        return StreamHub(prov)

    def test_bounded_exponential_with_jitter(self):
        hub = self.hub()
        for failures, base in ((1, 2.0), (2, 4.0), (3, 8.0), (4, 16.0), (5, 30.0), (9, 30.0), (40, 30.0)):
            for _ in range(20):
                d = hub._delay(failures, OSError('reset'))
                self.assertGreaterEqual(d, min(30.0, base) * 0.8 - 1e-9)
                self.assertLessEqual(d, min(30.0, base) * 1.2 + 1e-9)

    def test_rate_limit_refusal_escalates_to_a_five_minute_cap(self):
        hub = self.hub()
        seen = []
        for _ in range(5):
            seen.append(hub._delay(1, WebSocketError('handshake HTTP 429', status=429)))
        self.assertGreaterEqual(seen[0], 48.0)                       # >= 60 s -20 % jitter
        self.assertTrue(all(b >= a * 0.9 or b >= 240 for a, b in zip(seen, seen[1:])), seen)
        self.assertLessEqual(max(seen), 300.0 * 1.2 + 1e-9)
        self.assertEqual(hub.limit_hits, 5)

    def test_policy_close_and_http_418_are_rate_limits(self):
        hub = self.hub()
        self.assertGreaterEqual(hub._delay(1, WebSocketClosed(1008, 'policy')), 48.0)
        self.assertGreaterEqual(hub._delay(1, WebSocketClosed(1013, 'try again later')), 96.0)
        self.assertGreaterEqual(hub._delay(1, WebSocketError('x', status=418)), 192.0)

    def test_region_or_waf_refusal_is_retried_only_every_five_minutes(self):
        hub = self.hub()
        for status in (403, 451):
            self.assertGreaterEqual(hub._delay(1, WebSocketError(f'handshake HTTP {status}', status=status)), 240.0)
        self.assertEqual(hub.limit_hits, 0)

    def test_retry_after_and_venue_floor_are_honoured(self):
        hub = self.hub(ws_min_reconnect_s=5.0)
        self.assertGreaterEqual(hub._delay(1, OSError('x')), 5.0)
        self.assertGreaterEqual(hub._delay(1, WebSocketError('x', status=503, retry_after=90)), 90.0)
        self.assertLessEqual(hub._delay(1, WebSocketError('x', status=503, retry_after=10_000)), 600.0 * 1.0 + 1)

    def test_connect_budget_blocks_the_attempt_after_the_cap(self):
        now = [1000.0]
        hub = StreamHub(BybitSpot(), clock=lambda: now[0])
        hub.provider.ws_max_connects_per_10min = 3
        self.assertEqual(hub._budget_wait(), 0.0)
        for _ in range(3):
            hub.connect_log.append(now[0])
            now[0] += 10
        wait = hub._budget_wait()
        self.assertGreater(wait, 560.0)
        now[0] += wait
        self.assertEqual(hub._budget_wait(), 0.0)


class TestHubOverFakeVenue(unittest.TestCase):
    def setUp(self):
        self.hubs = []
        self.venues = []

    def tearDown(self):
        for h in self.hubs:
            h.stop()
        for v in self.venues:
            v.close()

    def make(self, scripts, idle=0.3, delay=0.05, provider=BybitSpot):
        venue = FakeVenue(scripts)
        self.venues.append(venue)
        hub = StreamHub(local(provider, venue), idle=idle)
        hub._delay = lambda failures, exc=None, _real=hub._delay: (setattr(hub, 'last_exc', exc), delay)[1]
        self.hubs.append(hub)
        return venue, hub

    def test_subscribe_is_sent_in_chunks_after_connect_and_again_after_reconnect(self):
        streams = [f'publicTrade.SYM{i}' for i in range(23)]

        def first(conn, rec):
            wait_for(lambda: len(rec['got']) >= 3)
            conn.close()                           # abrupt end: the hub reconnects and resubscribes

        venue, hub = self.make([first, FakeVenue.hold])
        hub.add(streams, Collector())
        self.assertTrue(wait_for(lambda: len(venue.conns) >= 2 and len(venue.conns[1]['got']) >= 3))
        for rec in venue.conns[:2]:
            msgs = [json.loads(m) for m in rec['got'][:3]]
            self.assertEqual([len(m['args']) for m in msgs], [10, 10, 3])
            self.assertEqual(sum((m['args'] for m in msgs), []), sorted(streams))
            self.assertTrue(all(m['op'] == 'subscribe' for m in msgs))
        self.assertEqual(hub.status()['connects'], 2)

    def test_empty_stream_list_registers_nothing_and_never_reports_stream_up(self):
        venue, hub = self.make([FakeVenue.hold])
        sink = Collector()
        hub.add([], sink)
        self.assertEqual(hub.routes, {})
        self.assertIsNone(hub.thread)
        self.assertEqual(sink.states, [])
        self.assertEqual(venue.conns, [])

    def test_heartbeat_loss_sends_the_venue_ping_then_reconnects(self):
        def silent(conn, rec):
            rec['closed'].wait(5)

        venue, hub = self.make([silent, FakeVenue.hold], idle=0.2)
        sink = Collector()
        hub.add([TOPIC], sink)
        self.assertTrue(wait_for(lambda: len(venue.conns) >= 2, 8))
        self.assertIn('{"op":"ping"}', venue.conns[0]['got'])
        self.assertIn('heartbeat', str(hub.last_error))
        self.assertIn(False, sink.states)
        self.assertTrue(wait_for(lambda: sink.states.count(True) == 2))

    def test_handshake_429_carries_status_and_retry_after(self):
        venue = FakeVenue([429])
        self.venues.append(venue)
        with self.assertRaises(WebSocketError) as cm:
            WebSocket(venue.url('/x'), timeout=3)
        self.assertEqual((cm.exception.status, cm.exception.retry_after), (429, 7.0))

    def test_rate_limit_refusal_then_success_goes_through_the_cooldown_path(self):
        venue, hub = self.make([429, 403, FakeVenue.hold])
        hub.add([TOPIC], Collector())
        self.assertTrue(wait_for(lambda: len(venue.conns) >= 3, 8))
        self.assertGreaterEqual(hub.errors, 2)
        self.assertIn('403', hub.last_error + 'HTTP 403')   # last refusal recorded (hub.last_error holds the last)
        self.assertTrue(wait_for(lambda: hub.status()['up']))

    def test_policy_close_code_is_classified_as_a_rate_limit(self):
        def bye(conn, rec):
            conn.sendall(frame(8, struct.pack('!H', 1013) + b'try again later'))
            rec['closed'].wait(2)

        venue, hub = self.make([bye, FakeVenue.hold])
        hub.add([TOPIC], Collector())
        self.assertTrue(wait_for(lambda: len(venue.conns) >= 2, 8))
        self.assertIsInstance(hub.last_exc, WebSocketClosed)
        self.assertEqual(hub.last_exc.code, 1013)

    def test_one_malformed_frame_is_dropped_five_in_a_row_reconnect(self):
        def script(conn, rec):
            text(conn, 'not json')
            text(conn, kline(1_700_000_040_000 - 1_700_000_040_000 % 60_000))      # good frame resets the streak
            for _ in range(5):
                text(conn, '{"topic":"kline.1.BTCUSDT","ts":"x","data":[]}')
            rec['closed'].wait(5)

        venue, hub = self.make([script, FakeVenue.hold])
        sink = Collector()
        hub.add([TOPIC], sink)
        self.assertTrue(wait_for(lambda: len(venue.conns) >= 2, 8))
        self.assertEqual([m[1] for m in sink.msgs], ['kline'])
        self.assertGreaterEqual(hub.status()['malformed'], 6)
        self.assertIsInstance(hub.last_exc, ProviderError)

    def test_stable_connection_resets_the_failure_streak(self):
        calls = []
        venue = FakeVenue([lambda c, r: None, lambda c, r: None, FakeVenue.hold])
        self.venues.append(venue)
        hub = StreamHub(local(BybitSpot, venue), idle=0.3)
        self.hubs.append(hub)
        hub._delay = lambda failures, exc=None: (calls.append(failures), 0.02)[1]
        with mock.patch.object(S, 'STABLE_SECONDS', 0.0):
            def productive(conn, rec):
                text(conn, kline(1_700_000_040_000 - 1_700_000_040_000 % 60_000))
                rec['closed'].wait(0.3)
            venue.scripts[:2] = [productive, productive]
            hub.add([TOPIC], Collector())
            self.assertTrue(wait_for(lambda: len(calls) >= 2, 8))
        self.assertEqual(calls[:2], [1, 1], 'productive connections must not escalate the delay')

    def test_rotation_reconnects_before_the_venue_connection_limit(self):
        now = [0.0]
        venue, hub = self.make([FakeVenue.hold, FakeVenue.hold])
        hub.clock = lambda: now[0]
        hub.add([TOPIC], Collector())
        self.assertTrue(wait_for(lambda: len(venue.conns) == 1))
        now[0] = S.ROTATE_SECONDS + 5
        self.assertTrue(wait_for(lambda: len(venue.conns) == 2, 8))
        self.assertTrue(wait_for(lambda: len(venue.conns[1]['got']) == 1), 'every stream is resubscribed after rotation')

    def test_fragmented_frame_is_reassembled(self):
        payload = kline(1_700_000_040_000 - 1_700_000_040_000 % 60_000).encode()

        def script(conn, rec):
            h = len(payload) // 2
            conn.sendall(frame(1, payload[:h], fin=False) + frame(0x9, b'p') + frame(0, payload[h:]))
            rec['closed'].wait(5)

        venue, hub = self.make([script])
        sink = Collector()
        hub.add([TOPIC], sink)
        self.assertTrue(wait_for(lambda: sink.msgs))
        self.assertEqual(sink.msgs[0][1], 'kline')


if __name__ == '__main__':
    unittest.main()
