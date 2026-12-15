"""V7.1 G7 / I23: Kraken Spot WebSocket v2 `ohlc` adapter (offline).

Docs (read 2026-12-16): https://docs.kraken.com/api/docs/websocket-v2/ohlc, .../websocket-v2/ping,
https://docs.kraken.com/api/docs/guides/spot-ws-intro. Frames were captured from wss://ws.kraken.com/v2 with the
gateway's own client on 2026-12-16 (public market data, trimmed). The venue answered from this host.
Finality: forming-only. `ohlc` has no closed flag, so REST remains the only final source.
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
from market_gateway.adapters import KrakenSpot, ProviderError  # noqa: E402
from market_gateway.streaming import StreamHub  # noqa: E402
from v71_provider_ws_harness import Collector, FakeVenue, local, series_with_real_hub, text, wait_for  # noqa: E402

BEGIN = '2026-12-15T18:17:00.000000000Z'          # 1_797_358_620_000 ms, on a minute boundary
BEGIN_MS = 1_797_358_620_000


def row(begin=BEGIN, interval=1, symbol='BTC/USD', **over):
    r = {'symbol': symbol, 'open': 45558.8, 'high': 45578.7, 'low': 45540.9, 'close': 45569.6, 'trades': 125,
         'volume': 1.55799133, 'vwap': 45558.4, 'interval_begin': begin, 'interval': interval,
         'timestamp': '2026-12-15T18:18:00.000000Z'}
    r.update(over)
    return r


def oframe(*rows, typ='update', ts='2026-12-15T18:17:37.364766768Z'):
    return json.dumps({'channel': 'ohlc', 'type': typ, 'timestamp': ts, 'data': list(rows)})


ACK = '{"method":"subscribe","result":{"channel":"ohlc","interval":1,"snapshot":true,"symbol":"BTC/USD","warnings":["timestamp is deprecated, use interval_begin"]},"success":true,"time_in":"2026-12-15T18:17:36.916935Z","time_out":"2026-12-15T18:17:36.916967Z"}'
NACK = '{"method":"subscribe","error":"Currency pair not supported XBT/USD","success":false,"time_in":"2026-12-15T18:17:36.9Z","time_out":"2026-12-15T18:17:36.9Z"}'
PONG = '{"method":"pong","req_id":101,"time_in":"2023-09-24T14:10:23.799685Z","time_out":"2023-09-24T14:10:23.799703Z"}'


class TestKrakenParse(unittest.TestCase):
    def test_captured_update_is_forming_only_and_uses_interval_begin(self):
        (stream, kind, (bar, ev)), = KrakenSpot().ws_parse(oframe(row()))
        self.assertEqual((stream, kind), ('ohlc:BTC/USD:1', 'kline'))
        self.assertEqual((bar.open_ms, bar.open, bar.high, bar.low, bar.close, bar.volume, bar.closed),
                         (BEGIN_MS, 45558.8, 45578.7, 45540.9, 45569.6, 1.55799133, False))
        self.assertEqual(ev, 1_797_358_657_364)

    def test_the_deprecated_timestamp_end_is_never_used_as_the_open(self):
        (_, _, (bar, _)), = KrakenSpot().ws_parse(oframe(row()))
        self.assertNotEqual(bar.open_ms, 1_797_358_680_000)

    def test_snapshot_forwards_only_the_newest_candle_per_symbol_and_interval(self):
        rows = [row(begin=f'2026-12-15T18:{m:02d}:00.000000000Z') for m in (9, 17, 12, 16)]
        rows.append(row(symbol='ETH/USD', begin='2026-12-15T18:05:00.000000000Z'))
        out = KrakenSpot().ws_parse(oframe(*rows, typ='snapshot'))
        self.assertEqual({(s, b.open_ms) for s, _, (b, _) in out},
                         {('ohlc:BTC/USD:1', BEGIN_MS), ('ohlc:ETH/USD:1', BEGIN_MS - 12 * 60_000)})

    def test_non_data_frames(self):
        p = KrakenSpot()
        for f in ('{"channel":"heartbeat"}', ACK, PONG, '{"channel":"status","type":"update","data":[{"system":"online"}]}'):
            self.assertIsNone(p.ws_parse(f))
        self.assertEqual(p.ws_stats, {})
        self.assertIsNone(p.ws_parse(NACK))
        self.assertEqual(p.ws_stats, {'rejected': 1})

    def test_malformed_misaligned_and_invalid(self):
        p = KrakenSpot()
        for bad in ('nope', '[]', oframe(row(open='abc')), oframe(row(begin='yesterday')),
                    json.dumps({'channel': 'ohlc', 'type': 'update', 'timestamp': 'x'}),
                    oframe(row(interval='x'))):
            with self.assertRaises(ProviderError):
                p.ws_parse(bad)
        with self.assertRaises(ProviderError):
            p.ws_parse(oframe(row(begin='2026-12-15T18:17:30.000000000Z')))      # not on the minute
        with self.assertRaises(ProviderError):
            p.ws_parse(oframe(row(interval=7)))                                   # an interval the adapter does not serve
        self.assertIsNone(p.ws_parse(oframe(row(high=1.0))))                       # high < low
        self.assertIsNone(p.ws_parse(oframe(row(volume=-1))))
        self.assertIsNone(p.ws_parse(oframe(row(close=float('nan')))))             # NaN is not JSON; python emits it
        self.assertEqual(p.ws_stats['invalid_ohlc'], 3)

    def test_precision(self):
        a = KrakenSpot().ws_parse(oframe(row(close=45569.60000000)))[0][2][0]
        b = KrakenSpot().ws_parse('{"channel":"ohlc","type":"update","data":[{"symbol":"BTC/USD","open":45558.8,"high":45578.7,"low":45540.9,"close":45569.6,"volume":1.55799133,"interval_begin":"%s","interval":1}]}' % BEGIN)[0][2][0]
        self.assertEqual(a, b)

    def test_subscribe_messages_group_by_interval_and_use_v2_symbols(self):
        p = KrakenSpot()
        self.assertEqual(p.ws_streams('BTCUSD', 'M1'), ['ohlc:BTC/USD:1'])
        self.assertEqual(p.ws_streams('ETHUSD', 'H1'), ['ohlc:ETH/USD:60'])
        with self.assertRaises(ProviderError):
            p.ws_streams('BTCUSD', 'M3')
        msgs = [json.loads(m) for m in p.ws_initial(['ohlc:BTC/USD:1', 'ohlc:ETH/USD:1', 'ohlc:BTC/USD:5'], 4)]
        self.assertEqual([m['params'] for m in msgs],
                         [{'channel': 'ohlc', 'symbol': ['BTC/USD', 'ETH/USD'], 'interval': 1},
                          {'channel': 'ohlc', 'symbol': ['BTC/USD'], 'interval': 5}])
        self.assertTrue(all(m['method'] == 'subscribe' for m in msgs))
        self.assertEqual(json.loads(p.ws_unsubscribe(['ohlc:BTC/USD:1'], 5)[0])['method'], 'unsubscribe')
        self.assertEqual(p.ws_open_url([]), 'wss://ws.kraken.com/v2')

    def test_registered_forming_only_with_the_documented_limits(self):
        cls = A.PROVIDERS['kraken']
        self.assertTrue(cls.ws_forming_only)
        self.assertFalse(cls.ws_native_final)
        self.assertFalse(A.native_final_allowed(cls()))
        self.assertEqual((cls.ws_ping_text, cls.ws_min_reconnect_s), ('{"method":"ping"}', 5.0))
        self.assertLessEqual(cls.ws_max_connects_per_10min, 150)


class TestKrakenHub(unittest.TestCase):
    def setUp(self):
        self.venue = self.hub = None

    def tearDown(self):
        if self.hub:
            self.hub.stop()
        if self.venue:
            self.venue.close()

    def start(self, scripts, idle=0.3):
        self.venue = FakeVenue(list(scripts) + [FakeVenue.hold])
        self.hub = StreamHub(local(KrakenSpot, self.venue), idle=idle)
        self.hub._delay = lambda f, e=None: 0.05
        sink = Collector()
        self.hub.add(['ohlc:BTC/USD:1'], sink)
        return sink

    def test_subscribe_forming_updates_duplicates_and_reorder(self):
        def script(conn, rec):
            wait_for(lambda: rec['got'])
            for f in ('{"channel":"status","type":"update","data":[{"system":"online"}]}', ACK, '{"channel":"heartbeat"}',
                      oframe(row(), typ='snapshot'), oframe(row(close=45570.0)), oframe(row(close=45570.0)),
                      oframe(row(begin='2026-12-15T18:16:00.000000000Z'))):
                text(conn, f)
            rec['closed'].wait(5)

        sink = self.start([script])
        self.assertTrue(wait_for(lambda: len(sink.msgs) >= 4))
        self.assertEqual([m[2][0].open_ms for m in sink.msgs], [BEGIN_MS] * 3 + [BEGIN_MS - 60_000])
        sub = json.loads(self.venue.conns[0]['got'][0])
        self.assertEqual((sub['method'], sub['params']['symbol'], sub['params']['interval']), ('subscribe', ['BTC/USD'], 1))
        self.assertFalse(any(m[2][0].closed for m in sink.msgs))

    def test_idle_connection_gets_the_app_level_ping_and_pong_keeps_it(self):
        def script(conn, rec):
            wait_for(lambda: '{"method":"ping"}' in rec['got'], 3)
            text(conn, PONG)
            rec['closed'].wait(5)

        self.start([script], idle=0.25)
        self.assertTrue(wait_for(lambda: self.venue.conns and '{"method":"ping"}' in self.venue.conns[0]['got'], 5))

    def test_maintenance_drop_reconnect_resubscribes(self):
        import time

        def first(conn, rec):
            wait_for(lambda: rec['got'])
            text(conn, oframe(row()))
            time.sleep(0.3)
            conn.close()

        def second(conn, rec):
            wait_for(lambda: rec['got'])
            text(conn, oframe(row(begin='2026-12-15T18:18:00.000000000Z')))
            rec['closed'].wait(5)

        sink = self.start([first, second])
        self.assertTrue(wait_for(lambda: len(sink.msgs) >= 2, 8))
        self.assertTrue(wait_for(lambda: len(self.venue.conns[1]['got']) == 1))


class TestKrakenSeries(unittest.TestCase):
    def test_every_adapter_timeframe_attaches_one_stream(self):
        for tf, name in (('M1', 'ohlc:BTC/USD:1'), ('M5', 'ohlc:BTC/USD:5'), ('M15', 'ohlc:BTC/USD:15'),
                         ('H1', 'ohlc:BTC/USD:60')):
            with tempfile.TemporaryDirectory() as tmp:
                _, s, hub = series_with_real_hub('kraken', 'BTCUSD', tf, tmp)
                self.assertEqual(list(hub.routes), [name], tf)


if __name__ == '__main__':
    unittest.main()
