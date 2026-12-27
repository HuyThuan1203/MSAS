"""V7.1 G7 / I23: Bybit spot + linear public WebSocket adapter (offline).

Frame shapes: https://bybit-exchange.github.io/docs/v5/ws/connect, .../websocket/public/kline and .../public/trade
(read 2026-12-16 local). The frames below are built from the documented fields. From the QA host the venue reset
the first two upgrade attempts (WinError 10054); later attempts with the gateway client were accepted (101) and
scripts/perf/v71_provider_reach.py parsed a live kline and a live trade frame with this adapter, so the shapes are
confirmed (docs/v7/PROVIDER_MATRIX.md). Finality: REST-final (a new adapter has no parity evidence).
"""
from __future__ import annotations

import json
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from market_gateway import adapters as A  # noqa: E402
from market_gateway.adapters import PROVIDERS, BybitLinear, BybitSpot, ProviderError  # noqa: E402
from market_gateway.streaming import StreamHub  # noqa: E402
from test_live_gateway import M1, T0, FakeExchange  # noqa: E402
from test_v7_stream import StreamCase  # noqa: E402
from v71_provider_ws_harness import Collector, FakeVenue, local, text, wait_for  # noqa: E402

START = 1_672_324_800_000       # the documented example candle (kline.5), aligned to 5 minutes


def kframe(start=START, interval='5', confirm=False, **over):
    row = {'start': start, 'end': start + 299_999, 'interval': interval, 'open': '16649.5', 'close': '16677',
           'high': '16677', 'low': '16608', 'volume': '2.081', 'turnover': '34666.4005', 'confirm': confirm,
           'timestamp': start + 188_882}
    row.update(over)
    return json.dumps({'topic': f'kline.{interval}.BTCUSDT', 'type': 'snapshot', 'ts': start + 188_882, 'data': [row]})


TRADES = json.dumps({'topic': 'publicTrade.BTCUSDT', 'type': 'snapshot', 'ts': 1_672_324_988_900, 'data': [
    {'T': 1_672_324_988_800, 'p': '16670.5', 'v': '0.01', 'S': 'Buy', 'i': '1', 'BT': False, 's': 'BTCUSDT'},
    {'T': 1_672_324_988_882, 'p': '16677', 'v': '0.02', 'S': 'Sell', 'i': '2', 'BT': False, 's': 'BTCUSDT'}]})
ACK_SPOT = '{"success":true,"ret_msg":"subscribe","conn_id":"x","req_id":"1.0","op":"subscribe"}'
ACK_LINEAR = '{"success":true,"ret_msg":"","conn_id":"x","req_id":"","op":"subscribe"}'
PONG_SPOT = '{"success":true,"ret_msg":"pong","conn_id":"x","op":"ping"}'
PONG_LINEAR = '{"success":true,"ret_msg":"pong","conn_id":"x","req_id":"","op":"ping"}'


class TestBybitParse(unittest.TestCase):
    def test_documented_kline_forming_and_closed(self):
        for cls in (BybitSpot, BybitLinear):
            p = cls()
            stream, kind, (bar, ts) = p.ws_parse(kframe())
            self.assertEqual((stream, kind), ('kline.5.BTCUSDT', 'kline'))
            self.assertEqual((bar.open_ms, bar.open, bar.high, bar.low, bar.close, bar.volume, bar.closed),
                             (START, 16649.5, 16677.0, 16608.0, 16677.0, 2.081, False))
            self.assertEqual(ts, START + 188_882)
            _, _, (closed, _) = p.ws_parse(kframe(confirm=True))
            self.assertTrue(closed.closed)

    def test_trade_frame_gives_the_newest_trade(self):
        self.assertEqual(BybitSpot().ws_parse(TRADES), ('publicTrade.BTCUSDT', 'trade',
                                                       (1_672_324_988_882, 16677.0, 1_672_324_988_900)))
        self.assertIsNone(BybitSpot().ws_parse(TRADES.replace(TRADES[TRADES.index('"data"'):], '"data":[]}')))

    def test_acks_pongs_and_failures_are_not_data(self):
        p = BybitSpot()
        for frame in (ACK_SPOT, ACK_LINEAR, PONG_SPOT, PONG_LINEAR):
            self.assertIsNone(p.ws_parse(frame))
        self.assertEqual(p.ws_stats, {})
        self.assertIsNone(p.ws_parse('{"success":false,"ret_msg":"error:handler not found","op":"subscribe"}'))
        self.assertEqual(p.ws_stats, {'rejected': 1})

    def test_malformed_frames_raise_and_never_echo_the_payload(self):
        p = BybitSpot()
        bad = ['not json', '[]', '{"topic":"kline.5.BTCUSDT","ts":"x","data":[]}',
               kframe(confirm='yes'), kframe(open='abc'), kframe(interval='5').replace('"interval": "5"', '"interval": "1"'),
               '{"topic":"kline.5.BTCUSDT","ts":1}']
        for frame in bad:
            with self.assertRaises(ProviderError) as cm:
                p.ws_parse(frame)
            self.assertNotIn('abc', str(cm.exception))

    def test_misaligned_start_is_rejected_not_silently_fixed(self):
        with self.assertRaises(ProviderError):
            BybitSpot().ws_parse(kframe(start=START + 60_000))

    def test_invalid_ohlc_is_dropped_and_counted(self):
        p = BybitSpot()
        for over in ({'high': '16000'}, {'low': '17000'}, {'open': 'NaN'}, {'close': 'Infinity'}, {'volume': '-1'},
                     {'open': '0'}):
            self.assertIsNone(p.ws_parse(kframe(**over)), over)
        self.assertEqual(p.ws_stats['invalid_ohlc'], 6)

    def test_price_text_precision_equals_rest_float(self):
        a = BybitSpot().ws_parse(kframe(close='16677.00000000'))[2][0]
        b = BybitSpot().ws_parse(kframe(close='16677'))[2][0]
        self.assertEqual(a, b)

    def test_stream_names_endpoints_and_messages(self):
        s, l = BybitSpot(), BybitLinear()
        self.assertEqual(s.ws_url, 'wss://stream.bybit.com/v5/public/spot')
        self.assertEqual(l.ws_url, 'wss://stream.bybit.com/v5/public/linear')
        self.assertNotEqual(s.ws_url, l.ws_url, 'spot and linear never share a hub')
        self.assertEqual(s.ws_streams('btcusdt', 'M1'), ['kline.1.BTCUSDT', 'publicTrade.BTCUSDT'])
        self.assertEqual(l.ws_streams('ETHUSDT', 'H1'), ['kline.60.ETHUSDT', 'publicTrade.ETHUSDT'])
        with self.assertRaises(ProviderError):
            l.ws_streams('BTCUSDT', 'M3')               # not offered by the linear adapter
        with self.assertRaises(ProviderError):
            s.ws_streams('BAD SYMBOL', 'M1')
        msg = json.loads(s.ws_initial(s.ws_streams('BTCUSDT', 'M1'), 7)[0])
        self.assertEqual((msg['op'], msg['args']), ('subscribe', ['kline.1.BTCUSDT', 'publicTrade.BTCUSDT']))
        self.assertEqual(json.loads(s.ws_unsubscribe(['kline.1.BTCUSDT'], 8)[0])['op'], 'unsubscribe')
        self.assertEqual(s.ws_open_url([]), s.ws_url)
        self.assertFalse(hasattr(A.BinanceSpot, "ws_open_url"), "Binance keeps its streams-in-URL form")

    def test_registered_without_native_final_or_evidence(self):
        for pid in ('bybit', 'bybit_linear'):
            cls = PROVIDERS[pid]
            self.assertFalse(cls.ws_native_final)
            self.assertFalse(A.native_final_allowed(cls()))
            self.assertEqual(cls().capabilities()['stream'], 'WS')
            self.assertEqual(A.native_final_status(pid)['evidence'], None)
        self.assertEqual(BybitSpot.ws_ping_text, '{"op":"ping"}')


class TestBybitHub(unittest.TestCase):
    """Real adapter + real StreamHub + real ws_client against the fake Bybit venue."""

    def setUp(self):
        self.venue, self.hub = None, None

    def tearDown(self):
        if self.hub:
            self.hub.stop()
        if self.venue:
            self.venue.close()

    def run_script(self, script_a, cls=BybitSpot, idle=0.3, topics=('kline.5.BTCUSDT', 'publicTrade.BTCUSDT')):
        self.venue = FakeVenue([script_a, FakeVenue.hold])
        self.hub = StreamHub(local(cls, self.venue, '/v5/public/spot'), idle=idle)
        self.hub._delay = lambda failures, exc=None: 0.05
        sink = Collector()
        self.hub.add(list(topics), sink)
        return sink

    def test_duplicate_reorder_and_forming_frames_reach_the_sink_untouched_and_in_order(self):
        def script(conn, rec):
            wait_for(lambda: rec['got'])
            text(conn, ACK_SPOT)
            for f in (kframe(), kframe(), kframe(close='16670'), kframe(start=START - 300_000, confirm=True), TRADES):
                text(conn, f)
            rec['closed'].wait(5)

        sink = self.run_script(script)
        self.assertTrue(wait_for(lambda: len(sink.msgs) >= 5))
        kinds = [(m[1], m[2][0].open_ms if m[1] == 'kline' else m[2][0]) for m in sink.msgs]
        self.assertEqual(kinds, [('kline', START)] * 3 + [('kline', START - 300_000), ('trade', 1_672_324_988_882)])
        self.assertEqual(json.loads(self.venue.conns[0]['got'][0])['args'], ['kline.5.BTCUSDT', 'publicTrade.BTCUSDT'])
        self.assertTrue(self.venue.conns[0]['path'].endswith('/v5/public/spot'))
        self.assertNotIn('?', self.venue.conns[0]['path'], 'subscriptions go by message, not in the URL')

    def test_reconnect_after_drop_resubscribes_and_a_frame_gap_is_left_to_rest(self):
        def first(conn, rec):
            wait_for(lambda: rec['got'])
            text(conn, kframe(start=START))
            time.sleep(0.3)                                # let the client read it before the reset
            conn.close()                                   # drop; the next candle is never delivered

        def second(conn, rec):
            wait_for(lambda: rec['got'])
            text(conn, kframe(start=START + 900_000))      # two candles later: a hole the hub never fills
            rec['closed'].wait(5)

        self.venue = FakeVenue([first, second])
        self.hub = StreamHub(local(BybitSpot, self.venue), idle=0.3)
        self.hub._delay = lambda f, e=None: 0.05
        sink = Collector()
        self.hub.add(['kline.5.BTCUSDT'], sink)
        self.assertTrue(wait_for(lambda: len(sink.msgs) >= 2, 8))
        self.assertEqual([m[2][0].open_ms for m in sink.msgs], [START, START + 900_000])
        self.assertTrue(wait_for(lambda: len(self.venue.conns[1]['got']) == 1))
        self.assertTrue(wait_for(lambda: sink.states.count(True) == 2))
        self.assertIn(False, sink.states)

    def test_pong_resets_the_idle_clock_and_silence_forces_a_reconnect(self):
        def script(conn, rec):
            wait_for(lambda: '{"op":"ping"}' in rec['got'], 3)
            text(conn, PONG_SPOT)                          # alive: the first ping is answered ...
            time.sleep(0.05)
            rec['closed'].wait(5)                          # ... then the venue goes silent for good

        sink = self.run_script(script, idle=0.25)
        self.assertTrue(wait_for(lambda: len(self.venue.conns) >= 2, 8))
        self.assertGreaterEqual(self.venue.conns[0]['got'].count('{"op":"ping"}'), 2)

    def test_a_venue_rejection_is_counted_and_malformed_frames_do_not_kill_the_stream(self):
        def script(conn, rec):
            wait_for(lambda: rec['got'])
            text(conn, '{"success":false,"ret_msg":"error:handler not found","op":"subscribe"}')
            text(conn, 'garbage')
            text(conn, kframe(open='abc'))
            text(conn, kframe())
            rec['closed'].wait(5)

        sink = self.run_script(script)
        self.assertTrue(wait_for(lambda: sink.msgs))
        st = self.hub.status()
        self.assertEqual((st['malformed'], st['venue'].get('rejected'), st['connects']), (2, 1, 1))

    def test_region_block_or_reset_leaves_the_series_on_rest(self):
        """Seen on the QA host: the venue resets the connection. The hub backs off; nothing is fabricated."""
        self.venue = FakeVenue([403, 451, FakeVenue.hold])
        self.hub = StreamHub(local(BybitSpot, self.venue), idle=0.3)
        self.hub._delay = lambda f, e=None: 0.05
        sink = Collector()
        self.hub.add(['kline.1.BTCUSDT'], sink)
        self.assertTrue(wait_for(lambda: len(self.venue.conns) >= 3, 8))
        self.assertEqual(sink.msgs, [])
        self.assertGreaterEqual(self.hub.status()['errors'], 2)


class BybitCase(StreamCase):
    """Real Series + FakeHub + FakeExchange REST (documented Bybit payloads): the stream is forming-only.
    Linear is the provider the shared StreamCase can enable as an additional provider; spot differs only by URL."""
    provider = 'bybit_linear'

    def frame_to_series(self, frame, stream='kline.1.BTCUSDT'):
        parsed = A.BybitLinear().ws_parse(frame)
        self.assertIsNotNone(parsed)
        self.s.on_stream(parsed[0], parsed[1], parsed[2], time.time_ns() // 1_000_000)

    def m1_frame(self, i, confirm=False, close='105.5'):
        return json.dumps({'topic': 'kline.1.BTCUSDT', 'type': 'snapshot', 'ts': T0 + (i + 1) * M1 + 5, 'data': [
            {'start': T0 + i * M1, 'end': T0 + (i + 1) * M1 - 1, 'interval': '1', 'open': '105', 'close': close,
             'high': '106', 'low': '104', 'volume': '1', 'turnover': '1', 'confirm': confirm, 'timestamp': T0}]})


class TestBybitSeries(BybitCase):
    def test_stream_closed_flag_never_publishes_a_final_rest_settles_it(self):
        self.take()
        for _ in range(2):                                  # duplicate delivery of the same closed frame
            self.frame_to_series(self.m1_frame(5, confirm=True))
        self.s.pump()
        self.assertEqual([e for e in self.take() if e['type'] == 'candle.closed'], [])
        self.fake.add(5, 105, 106, 104, 105.5)
        self.fake.now = T0 + 6 * M1
        self.s.step()
        closed = [e for e in self.take() if e['type'] == 'candle.closed']
        self.assertEqual([(e['finality'], e['transport']) for e in closed], [('final_settled', 'rest')])

    def test_reorder_and_gap_in_stream_finals_change_nothing_rest_keeps_the_chain_continuous(self):
        self.take()
        for i in (7, 6, 5):                                 # reversed burst with candle 5..6 not yet on REST
            self.frame_to_series(self.m1_frame(i, confirm=True))
        self.s.pump()
        self.assertEqual([e for e in self.take() if e['type'] in ('candle.closed', 'candle.corrected')], [])
        for i in (5, 6, 7):
            self.fake.add(i, 105, 106, 104, 105.5)
        self.fake.now = T0 + 8 * M1
        self.s.step()
        opens = [e['candle']['open_ms'] for e in self.take() if e['type'] == 'candle.closed']
        self.assertEqual(opens, [T0 + i * M1 for i in (5, 6, 7)])
        self.assertFalse(self.s.gaps)

    def test_forming_from_stream_is_presentation_only(self):
        self.take()
        self.frame_to_series(self.m1_frame(5, confirm=False))
        self.s.pump()
        evs = self.take()
        self.assertEqual([e['type'] for e in evs if e['type'] == 'candle.closed'], [])
        self.assertEqual(len(self.s.candles), 5, 'a forming candle never enters the closed history')
        for e in evs:
            if e['type'] == 'candle.partial' and e.get('candle'):
                self.assertFalse(e['closed'])

    def test_stale_lineage_frames_are_dropped(self):
        self.take()
        parsed = A.BybitLinear().ws_parse(self.m1_frame(5, confirm=False))
        self.s.on_stream(parsed[0], parsed[1], parsed[2], 1, 'some-other-lineage#1')
        self.assertIsNone(self.s._form)

    def test_lineage_and_hub_are_per_provider_endpoint(self):
        spot_hub = self.mgr.hub_for(A.BybitSpot())
        linear_hub = self.mgr.hub_for(A.BybitLinear())
        self.assertIsNot(spot_hub, linear_hub)
        self.assertIsNot(self.mgr.hub_for(A.BinanceSpot()), spot_hub)
        self.assertEqual(self.s.series_key.split('|')[:3], ['bybit_linear', 'BYBIT', 'linear_perpetual'])


if __name__ == '__main__':
    unittest.main()
