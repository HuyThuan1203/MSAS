"""V7.1 G7 / I23: OKX WebSocket cadence (candle + trades-all on the business endpoint, port 443) (offline).

Docs (read 2026-12-16): https://www.okx.com/docs-v5/en/ (WebSocket overview), https://www.okx.com/docs-v5/log_en
(port 8443 retired for the public internet from 2026-10-31), https://www.okx.com/help/changes-to-v5-api-websocket-
subscription-parameter-and-url. Frames captured from wss://ws.okx.com/ws/v5/business on 2026-12-16 with the gateway's
own client (public market data, trimmed). `trades-all` is live-verified but its docs section could not be fetched.
Finality: unchanged. 8/8 parity is below the 30 rule, so OKX stays REST-final.
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from market_gateway import adapters as A  # noqa: E402
from market_gateway.adapters import OKXSpot, ProviderError  # noqa: E402
from market_gateway.streaming import StreamHub  # noqa: E402
from v71_provider_ws_harness import Collector, FakeVenue, local, series_with_real_hub, text, wait_for  # noqa: E402

OPEN = 1_797_358_620_000
ARG = {'channel': 'candle1m', 'instId': 'BTC-USDT'}


def cframe(open_ms=OPEN, confirm='0', close='45601.0', channel='candle1m', **cols):
    r = [str(open_ms), '45610.9', '45630.5', '45593.4', close, '4.47098305', '203918.497193738', '203918.497193738', confirm]
    for i, v in cols.items():
        r[int(i[1:])] = v
    return json.dumps({'arg': {'channel': channel, 'instId': 'BTC-USDT'}, 'data': [r]})


def tframe(ts, px='45593.7'):
    return json.dumps({'arg': {'channel': 'trades-all', 'instId': 'BTC-USDT'}, 'data': [
        {'instId': 'BTC-USDT', 'tradeId': str(ts), 'px': px, 'sz': '0.0025', 'side': 'sell', 'ts': str(ts), 'source': '0'}]})


ACK = '{"event":"subscribe","arg":{"channel":"candle1m","instId":"BTC-USDT"},"connId":"1f82d056"}'
PORT_NOTICE = '{"event":"notice","msg":"WebSocket port 8443 will be retired soon. Please migrate to port 443.","code":"64010","connId":"bdae403c"}'
UPGRADE = '{"event":"notice","msg":"Connection will close for a service upgrade","code":"64008","connId":"x"}'


class TestOkxParse(unittest.TestCase):
    def test_uses_port_443_not_the_retired_8443(self):
        self.assertEqual(OKXSpot.ws_url, 'wss://ws.okx.com/ws/v5/business')
        self.assertNotIn(':8443', OKXSpot.ws_url)

    def test_captured_candle_forming_and_confirmed(self):
        p = OKXSpot()
        stream, kind, (bar, src) = p.ws_parse(cframe())
        self.assertEqual((stream, kind, src), ('candle1m:BTC-USDT', 'kline', None))
        self.assertEqual((bar.open_ms, bar.open, bar.high, bar.low, bar.close, bar.volume, bar.closed),
                         (OPEN, 45610.9, 45630.5, 45593.4, 45601.0, 4.47098305, False))
        self.assertTrue(p.ws_parse(cframe(confirm='1'))[2][0].closed)

    def test_trades_all_frame_gives_the_newest_trade(self):
        p = OKXSpot()
        self.assertEqual(p.ws_parse(tframe(1_797_358_664_651)),
                         ('trades-all:BTC-USDT', 'trade', (1_797_358_664_651, 45593.7, 1_797_358_664_651)))

    def test_a_forming_push_is_stamped_with_the_newest_trade_seen_never_invented(self):
        p = OKXSpot()
        self.assertIsNone(p.ws_parse(cframe())[2][1], 'no trade seen yet: no event time is made up')
        p.ws_parse(tframe(1_797_358_664_651))
        self.assertEqual(p.ws_parse(cframe())[2][1], 1_797_358_664_651)
        self.assertIsNone(p.ws_parse(cframe(confirm='1'))[2][1], 'a final keeps no source time')

    def test_acks_pong_and_notices_are_not_data(self):
        p = OKXSpot()
        for f in ('pong', ACK, '{"event":"unsubscribe","arg":{"channel":"candle1m","instId":"BTC-USDT"}}', PORT_NOTICE):
            self.assertIsNone(p.ws_parse(f))
        self.assertEqual(p.ws_stats, {'notice_64010': 1})
        self.assertIsNone(p.ws_parse('{"event":"error","code":"60018","msg":"wrong URL or channel"}'))
        self.assertEqual(p.ws_stats['rejected'], 1)

    def test_service_upgrade_notice_forces_a_reconnect(self):
        with self.assertRaises(ProviderError):
            OKXSpot().ws_parse(UPGRADE)

    def test_malformed_invalid_and_misaligned(self):
        p = OKXSpot()
        for bad in ('nope', '[]', cframe(confirm='2'), cframe(c1='abc'), '{"arg":{"channel":"candle1m","instId":"BTC-USDT"},"data":[["1"]]}',
                    json.dumps({'arg': {'channel': 'trades-all', 'instId': 'BTC-USDT'}, 'data': [{'px': 'x', 'ts': '1'}]})):
            with self.assertRaises(ProviderError):
                p.ws_parse(bad)
        with self.assertRaises(ProviderError):
            p.ws_parse(cframe(open_ms=OPEN + 1000))
        self.assertIsNone(p.ws_parse(cframe(c2='1')), 'high below the open: dropped, counted')
        self.assertIsNone(p.ws_parse(cframe(c5='-1')))
        self.assertEqual(p.ws_stats['invalid_ohlc'], 2)

    def test_precision(self):
        self.assertEqual(OKXSpot().ws_parse(cframe(close='45601.00000000'))[2][0],
                         OKXSpot().ws_parse(cframe(close='45601'))[2][0])

    def test_streams_and_messages(self):
        p = OKXSpot()
        self.assertEqual(p.ws_streams('BTCUSDT', 'H1'), ['candle1H:BTC-USDT', 'trades-all:BTC-USDT'])
        self.assertEqual(json.loads(p.ws_subscribe(p.ws_streams('ETHUSDT', 'M5'), 1))['args'],
                         [{'channel': 'candle5m', 'instId': 'ETH-USDT'}, {'channel': 'trades-all', 'instId': 'ETH-USDT'}])
        self.assertEqual(json.loads(p.ws_unsubscribe(['candle1m:BTC-USDT'], 2))['op'], 'unsubscribe')

    def test_still_rest_final(self):
        cls = A.PROVIDERS['okx']
        self.assertFalse(cls.ws_native_final)
        self.assertFalse(A.native_final_allowed(cls()))
        self.assertEqual(A.native_final_status('okx')['evidence']['consecutive_equal'], 8)


class TestOkxHub(unittest.TestCase):
    def setUp(self):
        self.venue = self.hub = None

    def tearDown(self):
        if self.hub:
            self.hub.stop()
        if self.venue:
            self.venue.close()

    def start(self, scripts, idle=0.3):
        self.venue = FakeVenue(list(scripts) + [FakeVenue.hold])
        self.hub = StreamHub(local(OKXSpot, self.venue), idle=idle)
        self.hub._delay = lambda f, e=None: 0.05
        sink = Collector()
        self.hub.add(['candle1m:BTC-USDT', 'trades-all:BTC-USDT'], sink)
        return sink

    def test_candle_and_trades_interleave_in_order_with_text_ping(self):
        def script(conn, rec):
            wait_for(lambda: rec['got'])
            for f in (ACK, tframe(1_797_358_664_000), cframe(), tframe(1_797_358_664_500, '45594.5'), cframe(close='45594.5')):
                text(conn, f)
            wait_for(lambda: 'ping' in rec['got'], 3)
            text(conn, 'pong')
            rec['closed'].wait(5)

        sink = self.start([script], idle=0.25)
        self.assertTrue(wait_for(lambda: len(sink.msgs) >= 4))
        self.assertEqual([m[1] for m in sink.msgs], ['trade', 'kline', 'trade', 'kline'])
        self.assertEqual([m[2][1] for m in sink.msgs if m[1] == 'kline'] and
                         [m[2][1] for m in sink.msgs if m[1] == 'kline'], [1_797_358_664_000, 1_797_358_664_500])
        self.assertTrue(wait_for(lambda: 'ping' in self.venue.conns[0]['got'], 3))
        sub = json.loads(self.venue.conns[0]['got'][0])
        self.assertEqual((sub['op'], len(sub['args'])), ('subscribe', 2))

    def test_upgrade_notice_reconnects_and_resubscribes(self):
        def first(conn, rec):
            wait_for(lambda: rec['got'])
            text(conn, UPGRADE)
            rec['closed'].wait(3)

        sink = self.start([first])
        self.assertTrue(wait_for(lambda: len(self.venue.conns) >= 2, 8))
        self.assertTrue(wait_for(lambda: len(self.venue.conns[1]['got']) == 1))
        self.assertGreaterEqual(self.hub.errors, 1)

    def test_error_event_after_subscribe_is_counted_and_the_stream_survives(self):
        def script(conn, rec):
            wait_for(lambda: rec['got'])
            text(conn, '{"event":"error","code":"60018","msg":"x"}')
            text(conn, cframe())
            rec['closed'].wait(5)

        sink = self.start([script])
        self.assertTrue(wait_for(lambda: sink.msgs))
        self.assertEqual(self.hub.status()['venue'], {'rejected': 1})


class TestOkxSeries(unittest.TestCase):
    def test_series_subscribes_candle_and_trades(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, s, hub = series_with_real_hub('okx', 'BTCUSDT', 'M1', tmp)
            self.assertEqual(sorted(hub.routes), ['candle1m:BTC-USDT', 'trades-all:BTC-USDT'])

    def test_trade_after_candle_never_moves_the_forming_close_backwards(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, s, hub = series_with_real_hub('okx', 'BTCUSDT', 'M1', tmp)
            p = OKXSpot()
            from test_live_gateway import T0
            open_ms = T0 + 5 * 60_000
            with s._alock:
                s._form = None
            def feed(parsed):
                s.on_stream(parsed[0], parsed[1], parsed[2], time.time_ns() // 1_000_000, s.lineage_id)
            feed(p.ws_parse(cframe(open_ms=open_ms, close='45601.0')))              # snapshot, close 45601.0
            feed(p.ws_parse(tframe(open_ms + 5_000, '45602.5')))                    # newer trade moves close
            feed(p.ws_parse(cframe(open_ms=open_ms, close='45602.5')))              # push that already contains it
            self.assertEqual(s._form['close'], 45602.5)
            older = OKXSpot()                                                       # a push stamped BEFORE that trade
            older.ws_parse(tframe(open_ms + 1_000, '45601.5'))
            feed(older.ws_parse(cframe(open_ms=open_ms, close='45600.0')))
            self.assertEqual(s._form['close'], 45602.5, 'an older stamped push must not overwrite a newer trade')


if __name__ == '__main__':
    unittest.main()
