"""V7.1 G7 / I23: Coinbase Advanced Trade public WebSocket adapter (offline).

Docs (read 2026-12-16): https://docs.cdp.coinbase.com/coinbase-app/advanced-trade-apis/websocket/websocket-overview,
.../websocket-channels, .../websocket-rate-limits, .../api-reference/advanced-trade-api/websocket/candles.
Frames below were captured from wss://advanced-trade-ws.coinbase.com with the gateway's own client on 2026-12-16
(public market data, trimmed to the fields the adapter reads). The venue answered from this host.
Finality: forming-only. The candles channel is 5-minute buckets with NO closed flag; REST is the only final.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from market_gateway import adapters as A  # noqa: E402
from market_gateway.adapters import CoinbaseSpot, ProviderError  # noqa: E402
from market_gateway.streaming import StreamHub  # noqa: E402
from v71_provider_ws_harness import Collector, FakeVenue, local, series_with_real_hub, text, wait_for  # noqa: E402

START = 1_797_358_800          # 5-minute aligned (seconds)


def cframe(seq, start=START, product='BTC-USD', typ='update', ts='2026-12-15T18:21:18.842197537Z', **over):
    c = {'start': str(start), 'high': '45698.1', 'low': '45513.01', 'open': '45547.21', 'close': '45549.24',
         'volume': '213.37730668', 'product_id': product}
    c.update(over)
    return json.dumps({'channel': 'candles', 'timestamp': ts, 'sequence_num': seq,
                       'events': [{'type': typ, 'candles': [c]}]})


SUBS = '{"channel":"subscriptions","timestamp":"2026-12-15T18:17:22.077698547Z","sequence_num":1,"events":[{"subscriptions":{"candles":["BTC-USD"]}}]}'
BEAT = '{"channel":"heartbeats","timestamp":"2026-12-15T18:17:34.670872226Z","sequence_num":3,"events":[{"current_time":"2026-12-15 18:17:34.670439746 +0000 UTC m=+133444.267961546","heartbeat_counter":133444}]}'


class TestCoinbaseParse(unittest.TestCase):
    def test_captured_update_and_snapshot_are_forming_only(self):
        p = CoinbaseSpot()
        (stream, kind, (bar, ev)), = p.ws_parse(cframe(0, typ='snapshot'))
        self.assertEqual((stream, kind), ('candles:BTC-USD', 'kline'))
        self.assertEqual((bar.open_ms, bar.open, bar.high, bar.low, bar.close, bar.volume, bar.closed),
                         (START * 1000, 45547.21, 45698.1, 45513.01, 45549.24, 213.37730668, False))
        self.assertEqual(ev, 1_797_358_878_842)           # RFC 3339 text -> epoch ms, fraction truncated to ms

    def test_snapshot_with_many_candles_forwards_only_the_newest(self):
        rows = [{'start': str(START - 300 * k), 'high': '2', 'low': '1', 'open': '1', 'close': '2', 'volume': '1',
                 'product_id': 'BTC-USD'} for k in (3, 0, 2, 1)]                   # unordered, as the venue sent it
        frame = json.dumps({'channel': 'candles', 'timestamp': '2026-12-15T18:17:22Z', 'sequence_num': 0,
                            'events': [{'type': 'snapshot', 'candles': rows}]})
        out = CoinbaseSpot().ws_parse(frame)
        self.assertEqual([x[2][0].open_ms for x in out], [START * 1000])

    def test_two_products_in_one_frame_are_both_routed(self):
        a = json.loads(cframe(0))
        b = json.loads(cframe(0, product='ETH-USD'))
        a['events'] += b['events']
        out = CoinbaseSpot().ws_parse(json.dumps(a))
        self.assertEqual(sorted(x[0] for x in out), ['candles:BTC-USD', 'candles:ETH-USD'])

    def test_subscriptions_heartbeats_and_errors_are_not_data(self):
        p = CoinbaseSpot()
        self.assertIsNone(p.ws_parse(SUBS))
        self.assertIsNone(p.ws_parse(BEAT.replace('"sequence_num":3', '"sequence_num":2')))
        self.assertIsNone(p.ws_parse('{"type":"error","message":"subscribe error"}'))
        self.assertEqual(p.ws_stats, {'rejected': 1})

    def test_sequence_reorder_is_dropped_duplicate_too_gap_is_counted_not_fatal(self):
        p = CoinbaseSpot()
        self.assertTrue(p.ws_parse(cframe(0)))
        self.assertTrue(p.ws_parse(cframe(1)))
        self.assertIsNone(p.ws_parse(cframe(1)), 'duplicate')
        self.assertIsNone(p.ws_parse(cframe(0)), 'reordered')
        self.assertTrue(p.ws_parse(cframe(5)), 'a gap means a dropped message; REST repairs the closed history')
        self.assertEqual(p.ws_stats, {'seq_reorder': 2, 'seq_gap': 1})
        p.ws_initial(['candles:BTC-USD'], 1)                    # a new connection restarts the numbering
        self.assertTrue(p.ws_parse(cframe(0)))

    def test_malformed_misaligned_and_invalid_ohlc(self):
        p = CoinbaseSpot()
        for n, bad in enumerate(('nope', '[]', cframe(10, close='x'), cframe(11).replace('"events"', '"evts"'),
                                 cframe(12, start='abc'))):
            with self.assertRaises(ProviderError):
                p.ws_parse(bad)
        with self.assertRaises(ProviderError):
            p.ws_parse(cframe(13, start=START + 60))            # not on a 5-minute boundary: never "fixed"
        self.assertIsNone(p.ws_parse(cframe(14, high='1')))     # high < low
        self.assertIsNone(p.ws_parse(cframe(15, volume='-3')))
        self.assertEqual(p.ws_stats['invalid_ohlc'], 2)

    def test_precision_text_does_not_change_the_float(self):
        a = CoinbaseSpot().ws_parse(cframe(0, close='45549.24000000'))[0][2][0]
        b = CoinbaseSpot().ws_parse(cframe(0, close='45549.24'))[0][2][0]
        self.assertEqual(a, b)

    def test_subscribe_messages_one_channel_each_and_only_m5_has_a_stream(self):
        p = CoinbaseSpot()
        self.assertEqual(p.ws_streams('BTCUSD', 'M5'), ['candles:BTC-USD'])
        for tf in ('M1', 'M15', 'H1'):
            self.assertEqual(p.ws_streams('BTCUSD', tf), [], tf)
        with self.assertRaises(ProviderError):
            p.ws_streams('BTCUSD', 'M3')
        first, second = [json.loads(m) for m in p.ws_initial(['candles:BTC-USD', 'candles:ETH-USD'], 1)]
        self.assertEqual(first, {'type': 'subscribe', 'channel': 'candles', 'product_ids': ['BTC-USD', 'ETH-USD']})
        self.assertEqual(second, {'type': 'subscribe', 'channel': 'heartbeats'})
        self.assertNotIn('jwt', json.dumps([first, second]))
        self.assertEqual(json.loads(p.ws_unsubscribe(['candles:BTC-USD'], 2)[0])['type'], 'unsubscribe')

    def test_registered_forming_only_without_native_final(self):
        cls = A.PROVIDERS['coinbase']
        self.assertTrue(cls.ws_forming_only)
        self.assertFalse(cls.ws_native_final)
        self.assertFalse(A.native_final_allowed(cls()))
        self.assertEqual(cls().capabilities()['stream'], 'WS')
        self.assertEqual(cls.ws_url, 'wss://advanced-trade-ws.coinbase.com')


class TestCoinbaseHub(unittest.TestCase):
    def setUp(self):
        self.venue = self.hub = None

    def tearDown(self):
        if self.hub:
            self.hub.stop()
        if self.venue:
            self.venue.close()

    def start(self, *scripts):
        self.venue = FakeVenue(list(scripts) + [FakeVenue.hold])
        self.hub = StreamHub(local(CoinbaseSpot, self.venue), idle=0.3)
        self.hub._delay = lambda f, e=None: 0.05
        sink = Collector()
        self.hub.add(['candles:BTC-USD'], sink)
        return sink

    def test_connect_subscribes_candles_then_heartbeats_and_streams_forming_frames(self):
        def script(conn, rec):
            wait_for(lambda: len(rec['got']) >= 2)
            for f in (SUBS.replace('"sequence_num":1', '"sequence_num":0'), cframe(1, typ='snapshot'), BEAT.replace('"sequence_num":3', '"sequence_num":2'), cframe(3)):
                text(conn, f)
            rec['closed'].wait(5)

        sink = self.start(script)
        self.assertTrue(wait_for(lambda: len(sink.msgs) >= 2))
        got = [json.loads(m) for m in self.venue.conns[0]['got'][:2]]
        self.assertEqual([m['channel'] for m in got], ['candles', 'heartbeats'])
        self.assertEqual(self.venue.conns[0]['path'], '/')
        self.assertEqual({m[1] for m in sink.msgs}, {'kline'})
        self.assertFalse(any(m[2][0].closed for m in sink.msgs))

    def test_reconnect_restarts_sequence_numbers_without_false_reorder(self):
        def first(conn, rec):
            wait_for(lambda: rec['got'])
            text(conn, cframe(0))
            text(conn, cframe(1))
            import time
            time.sleep(0.3)
            conn.close()

        def second(conn, rec):
            wait_for(lambda: rec['got'])
            text(conn, cframe(0))                          # numbering restarted: must NOT be seen as a duplicate
            rec['closed'].wait(5)

        sink = self.start(first, second)
        self.assertTrue(wait_for(lambda: len(sink.msgs) >= 3, 8))
        self.assertEqual(self.hub.provider.ws_stats.get('seq_reorder'), None)

    def test_rate_limit_refusal_and_heartbeat_loss(self):
        def silent(conn, rec):
            rec['closed'].wait(3)

        self.venue = FakeVenue([429, silent, FakeVenue.hold])
        self.hub = StreamHub(local(CoinbaseSpot, self.venue), idle=0.2)
        self.hub._delay = lambda f, e=None: 0.05
        self.hub.add(['candles:BTC-USD'], Collector())
        self.assertTrue(wait_for(lambda: len(self.venue.conns) >= 3, 8))
        self.assertIn('heartbeat', self.hub.last_error)


class TestCoinbaseSeries(unittest.TestCase):
    def test_m5_attaches_the_stream_other_timeframes_stay_on_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, s5, hub5 = series_with_real_hub('coinbase', 'BTCUSD', 'M5', tmp)
            self.assertEqual(list(hub5.routes), ['candles:BTC-USD'])
        for tf in ('M1', 'M15', 'H1'):
            with tempfile.TemporaryDirectory() as tmp:
                _, s, hub = series_with_real_hub('coinbase', 'BTCUSD', tf, tmp)
                self.assertEqual(hub.routes, {}, tf)
                self.assertIsNone(hub.thread, 'no connection is opened for a series without a channel')
                self.assertFalse(s.ws_up)
                self.assertEqual(s.status_view()['transport'], 'rest')


if __name__ == '__main__':
    unittest.main()
