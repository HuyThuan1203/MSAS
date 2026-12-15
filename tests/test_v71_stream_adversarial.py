"""V7.1 G3 adversarial streaming tests (offline, deterministic, no network).

I07  chart blank/stale after an offline gap or a source switch
I09  duplicates, reorder, late old data, corrections, invalid OHLC, precision, cross-source races,
     atomic snapshot + cursor hand-off
Fixtures are the FakeExchange REST double and the FakeHub of the V7 stream tests; nothing here talks to a venue.
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from market_gateway.adapters import PROVIDERS, BinanceSpot, Bar  # noqa: E402
from market_gateway.manager import LiveManager  # noqa: E402
from test_live_gateway import M1, T0, FakeExchange, drain, manager  # noqa: E402
from test_v7_stream import StreamCase, kbar  # noqa: E402


def kinds(evs, prefix='candle.c'):
    return [e for e in evs if e['type'].startswith(prefix)]


class RestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root, self.fx = tmp.name, FakeExchange()

    def put(self, start, stop, skip=(), base=100.0):
        for i in range(start, stop):
            if i not in skip:
                self.fx.add(i, base + i, base + i + 1, base + i - 1, base + i + .5, 2.0)
        self.fx.now = T0 + stop * M1

    def series(self, **rt):
        return manager(self.root, self.fx, **rt).subscribe('binance', 'BTCUSDT', 'M1')


# ===================================================================== I07
class TestOfflineAndSourceSwitch(RestCase):
    def test_offline_restart_shows_the_stored_history_flagged_as_cached(self):
        self.put(0, 60)
        self.series().step()                                   # first run writes the store
        self.fx.down = {'api.binance.com': 0}                  # app restarted while the venue is unreachable
        s = self.series()
        q = s.listen(None).queue
        s.step()
        snap = s.snapshot()
        self.assertFalse(s.bootstrapped)
        self.assertGreaterEqual(len(snap['candles']), 50, 'blank chart: the stored closed history is known')
        self.assertTrue(snap['live']['cached'], 'the view must say it is cached, not live')
        self.assertNotIn(snap['live']['status'], ('live', 'backfilling'))
        self.assertEqual([e['type'] for e in drain(q) if e['type'] in ('candle.closed', 'history.reset')], [])
        self.assertTrue(all(c['lineage_id'] == s.lineage_id for c in snap['candles']))
        # the venue is back, three candles later: history is rebuilt, cached flag drops, nothing fabricated
        self.fx.down = {}
        self.put(60, 63)
        s.next_due = 0
        s.step()
        snap = s.snapshot()
        self.assertTrue(s.bootstrapped)
        self.assertFalse(snap['live']['cached'])
        opens = [c['open_ms'] for c in snap['candles']]
        self.assertEqual(opens, [T0 + i * M1 for i in range(10, 63)])
        self.assertIn('history.reset', [e['type'] for e in drain(q)])

    def test_cached_view_never_feeds_the_engine_or_the_log(self):
        self.put(0, 60)
        self.series().step()
        self.fx.down = {'api.binance.com': 0}
        m = manager(self.root, self.fx)
        fed = []
        m.engine = type('E', (), {'submit_append': lambda *a: fed.append(a), 'submit_correct': lambda *a: fed.append(a),
                                  'submit_open': lambda *a: fed.append(a), 'submit_rebase': lambda *a: fed.append(a),
                                  'submit_close': lambda *a: None, 'stop': lambda *a: None})()
        s = m.subscribe('binance', 'BTCUSDT', 'M1')
        s.step()
        s.snapshot()
        self.assertEqual(fed, [])

    def test_failed_fallback_never_shows_or_mixes_the_old_venue(self):
        self.put(0, 60)
        s = self.series()
        s.step()
        old = s.lineage_id
        self.assertEqual(len(s.candles), 50)
        self.fx.down = {'api.binance.com': 451, 'api.bybit.com': 0}   # region block, and the fallback is down too
        self.put(60, 61, base=5000.0)
        s.step()                                               # permanent error -> fallback to a new lineage
        self.assertNotEqual(s.lineage_id, old)
        s.next_due = 0
        s.step()                                               # fallback bootstrap fails
        snap = s.snapshot()
        self.assertFalse(snap['live']['bootstrapped'])
        for c in snap['candles']:
            self.assertEqual(c['lineage_id'], s.lineage_id)
        self.assertEqual(snap['meta']['provider'], 'bybit')
        # fallback recovers: only its own candles, no binance row (binance rows are < 1000, bybit rows are > 5000)
        self.fx.down = {'api.binance.com': 451}
        self.fx.candles = {k: (v if k >= T0 + 60 * M1 else tuple(x + 5000 for x in v[:4]) + v[4:])
                           for k, v in self.fx.candles.items()}
        s.next_due = 0
        s.step()
        snap = s.snapshot()
        self.assertTrue(snap['live']['bootstrapped'])
        self.assertTrue(all(c['low'] > 4000 for c in snap['candles']), 'a binance candle leaked into the new lineage')

    def test_outage_replay_gives_the_same_prefix_as_an_uninterrupted_run(self):
        self.put(0, 60)
        s = self.series(fallback_after_failures=99)     # an outage is not a venue switch here
        q = s.listen(None).queue
        s.step()
        drain(q)
        for stop in range(61, 66):                             # five candles close while every request fails
            self.fx.down = {'api.binance.com': 0}
            self.put(0, stop)
            s.next_due = 0
            s.step()
        self.assertIn(s.status, ('reconnecting', 'error'))
        self.assertEqual(len(s.snapshot()['candles']), 50, 'chart must stay visible during the outage')
        self.fx.down = {}
        s.next_due = 0
        s.step()
        got = [(c['open_ms'], c['open'], c['high'], c['low'], c['close']) for c in s.snapshot()['candles']]
        ref = manager(tempfile.mkdtemp(), self.fx).subscribe('binance', 'BTCUSDT', 'M1')
        ref.step()
        want = [(c['open_ms'], c['open'], c['high'], c['low'], c['close']) for c in ref.snapshot()['candles']]
        self.assertEqual(got[-len(want):], want)
        self.assertEqual([g[0] for g in got], [T0 + i * M1 for i in range(10, 65)], 'contiguous, nothing fabricated')
        closed = [e['candle']['open_ms'] for e in drain(q) if e['type'] == 'candle.closed']
        self.assertEqual(closed, [T0 + i * M1 for i in range(60, 65)])


class TestOldLineageRace(StreamCase):
    def switch(self):
        old_sink, old_lineage = self.s._sink, self.s.lineage_id
        self.assertTrue(self.s._fallback('test: region block'))
        return old_sink, old_lineage

    def test_everything_the_old_hub_delivers_after_a_switch_is_dropped(self):
        self.take()
        late_bar = kbar(5, 105, 106, 104, 105.5, 3.0, closed=True)
        old_sink, old_lineage = self.switch()
        n = len(self.s.candles)
        # queued before the switch, delivered after it
        for call in (lambda: old_sink.on_stream('x', 'kline', (late_bar, T0 + 6 * M1), 1),
                     lambda: old_sink.on_stream('x', 'kline', (kbar(5, 105, 106, 104, 105.0, 3.0), T0 + 6 * M1), 1),
                     lambda: old_sink.on_stream('x', 'trade', (T0 + 5 * M1 + 5, 106.0, T0 + 5 * M1 + 6), 1),
                     lambda: old_sink.on_stream_state(True, 'stream connected')):
            call()
        self.s.pump()
        self.assertEqual(len(self.s.candles), n)
        self.assertFalse(self.s.ws_up)
        self.assertIsNone(self.s._form)
        self.assertEqual(self.s._pending_finals, {})
        self.assertEqual(kinds(self.take(), 'candle.'), [])
        # a direct inbox item with the old lineage is refused as well
        self.s._inbox.append(('final', late_bar, 1, 1, old_lineage))
        self.s.pump()
        self.assertEqual(self.s.candles, [])

    def test_final_held_for_a_gap_does_not_survive_the_switch(self):
        self.final(7, 107, 108, 106, 107.5)                   # index 5, 6 missing -> held
        self.s.pump()
        self.assertEqual(len(self.s._pending_finals), 1)
        self.switch()
        self.assertEqual(self.s._pending_finals, {})
        self.s._retry_pending()
        self.assertEqual(self.s.candles, [])


# ===================================================================== I09
class TestAdversarialSequences(StreamCase):
    def closed_events(self):
        return [e for e in self.take() if e['type'] in ('candle.closed', 'candle.corrected')]

    def test_duplicate_and_identical_replays_of_a_final_are_dropped_not_re_emitted(self):
        self.take()
        self.final(5, 105, 106, 104, 105.5)
        for _ in range(5):
            self.final(5, 105, 106, 104, 105.5)
        self.s.pump()
        self.assertEqual(len(self.closed_events()), 1)
        self.assertEqual(len(self.s.candles), 6)

    def test_replayed_old_finals_and_late_data_outside_the_window_change_nothing(self):
        self.take()
        before = [dict(c) for c in self.s.candles]
        self.s.next_due = time.monotonic() + 100
        for i in (0, 2, 4):                                    # identical re-delivery of old closed candles
            self.final(i, 100 + i, 101 + i, 99 + i, 100.5 + i, 2.0)
        self.stream('kline', (Bar(T0 - 50 * M1, 1, 2, 0.5, 1.5, 1.0, True), 1))   # older than the retained window
        self.s.pump()
        self.assertEqual(self.closed_events(), [])
        self.assertEqual(self.s.candles, before)
        self.assertLessEqual(self.s.next_due, time.monotonic(), 'an unknown old final asks REST, never stores it')

    def test_out_of_order_burst_is_applied_in_order_after_repair(self):
        self.take()
        for i in (9, 7, 8, 6, 5):                              # 5..9 reversed
            self.final(i, 100 + i, 101 + i, 99 + i, 100.5 + i, 2.0)
        self.s.pump()
        self.assertEqual([e['candle']['index'] for e in self.closed_events()], [5, 6, 7, 8, 9])
        opens = [r['open_ms'] for r in self.s.candles]
        self.assertEqual(opens, [T0 + i * M1 for i in range(10)])

    def test_corrections_are_revisions_with_deterministic_ids(self):
        self.final(5, 105, 106, 104, 105.5)
        self.s.pump()
        self.take()
        for rev, close in ((2, 105.6), (3, 105.7)):
            self.fake.add(5, 105, 106, 104, close)
            self.fake.add(6, 106, 107, 105, 106.5)
            self.fake.now = T0 + 6 * M1 + 1
            self.s.step()
            corr = [e for e in self.take() if e['type'] == 'candle.corrected']
            self.assertEqual([(e['revision'], e['event_id'].rsplit('|', 1)[1]) for e in corr], [(rev, f'r{rev}')])
            self.s.step()                                      # same observation again: no new revision
            self.assertEqual([e for e in self.take() if e['type'] == 'candle.corrected'], [])
        self.assertEqual(self.s.candles[5]['revision'], 3)
        self.assertEqual([r['revision'] for r in self.s.store.load() if r['open_ms'] == T0 + 5 * M1], [3])

    def test_invalid_native_final_is_dropped_and_rest_decides(self):
        self.take()
        self.final(5, 105, 100, 110, 105)                      # high < low
        self.stream('kline', (kbar(5, float('nan'), 1, 1, 1, closed=True), 1))
        self.s.pump()
        self.assertEqual(self.closed_events(), [])
        self.assertEqual(len(self.s.candles), 5)
        self.fake.add(5, 105, 106, 104, 105.5)
        self.fake.now = T0 + 6 * M1
        self.s.step()
        self.assertEqual([e['candle']['close'] for e in self.closed_events()], [105.5])

    def test_bad_row_in_the_reread_window_does_not_stop_new_candles(self):
        self.take()
        self.fake.candles[T0 + 3 * M1] = (103, 90, 110, 103, 1.0)       # venue now returns high < low for a closed bar
        self.fake.add(5, 105, 106, 104, 105.5)
        self.fake.now = T0 + 6 * M1
        for _ in range(3):
            self.s.next_due = 0
            self.s.step()
        self.assertEqual(self.s.status, 'live', self.s.detail)
        self.assertEqual([r['open_ms'] for r in self.s.candles], [T0 + i * M1 for i in range(6)])
        self.assertEqual(self.s.candles[3]['high'], 104, 'the last good revision stays')
        self.assertEqual(self.s.provider.id, 'binance', 'one bad candle must not trigger a venue fallback')

    def test_invalid_new_candle_becomes_a_reported_hole_never_a_bar(self):
        self.take()
        self.fake.candles[T0 + 5 * M1] = (105, 90, 110, 105, 1.0)       # invalid
        self.fake.add(6, 106, 107, 105, 106.5)
        self.fake.add(7, 107, 108, 106, 107.5)
        self.fake.now = T0 + 8 * M1
        self.s.next_due = 0
        self.s.step()
        opens = [r['open_ms'] for r in self.s.candles]
        self.assertNotIn(T0 + 5 * M1, opens)
        self.assertEqual(opens[-2:], [T0 + 6 * M1, T0 + 7 * M1])
        self.assertEqual(self.s.gaps, 1)
        self.fake.add(5, 105, 106, 104, 105.5)                         # venue repairs it
        for _ in range(3):
            self.s._repair_due = 0
            self.s.step()
        self.assertEqual((self.s.gaps, [r['open_ms'] for r in self.s.candles]), (0, [T0 + i * M1 for i in range(8)]))

    def test_precision_text_differences_do_not_create_corrections(self):
        self.take()
        msg = json.dumps({'stream': 'btcusdt@kline_1m', 'data': {'e': 'kline', 'E': T0 + 6 * M1, 'k': {
            't': T0 + 5 * M1, 'o': '105.00000000', 'h': '106.10000000', 'l': '104.00000000', 'c': '105.50000000',
            'v': '3.00000000', 'x': True}}})
        stream, kind, payload = BinanceSpot().ws_parse(msg)
        self.s.on_stream(stream, kind, payload, 1)
        self.s.pump()
        self.assertEqual(len(self.closed_events()), 1)
        self.fake.add(5, '105', '106.1', '104', '105.5', '3')
        self.fake.now = T0 + 6 * M1
        self.s.step()
        self.assertEqual(self.closed_events(), [])

    def test_pending_final_buffer_is_bounded_while_rest_is_down(self):
        self.take()
        self.fake.down = {'api.binance.com': 0}
        for i in range(6, 6 + 3000):
            self.s.on_stream('x', 'kline', (Bar(T0 + i * M1, 1, 2, 0.5, 1.5, 1.0, True), 1), 1)
        self.s.pump()
        self.assertEqual(len(self.s.candles), 5)
        self.assertLessEqual(len(self.s._pending_finals), 1000)


class TestSnapshotCursorHandoff(RestCase):
    def test_events_between_snapshot_and_listen_are_neither_lost_nor_duplicated(self):
        self.put(0, 60)
        s = self.series()
        s.step()
        snap = s.snapshot()
        mark = snap['live']['last_event_id']
        for stop in range(61, 66):                             # events after the snapshot, before the listener
            self.put(0, stop)
            s.step()
        lst = s.listen(mark)
        evs = drain(lst.queue)
        self.assertFalse(lst.overflow)
        self.assertEqual([e['id'] for e in evs], list(range(mark + 1, mark + 1 + len(evs))))
        rebuilt = [c['open_ms'] for c in snap['candles']] + [e['candle']['open_ms'] for e in evs if e['type'] == 'candle.closed']
        self.assertEqual(rebuilt, sorted(set(rebuilt)))
        self.assertEqual(rebuilt[-5:], [T0 + i * M1 for i in range(60, 65)])

    def test_concurrent_snapshot_and_resume_always_reconstruct_the_same_prefix(self):
        self.put(0, 60)
        s = self.series()
        s.step()
        stop = threading.Event()
        failures = []

        def producer():
            for n in range(61, 160):
                self.put(0, n)
                s.step()
            stop.set()

        def consumer():
            while not stop.is_set():
                snap = s.snapshot()
                lst = s.listen(snap['live']['last_event_id'])
                time.sleep(0.001)
                got = {c['open_ms']: c['close'] for c in snap['candles']}
                for e in drain(lst.queue):
                    if e['type'] in ('candle.closed', 'candle.corrected'):
                        got[e['candle']['open_ms']] = e['candle']['close']
                    if e['type'] in ('history.reset', 'resync'):
                        break
                else:
                    if lst.overflow:
                        s.unlisten(lst)
                        continue
                    opens = sorted(got)
                    if opens != [opens[0] + i * M1 for i in range(len(opens))]:
                        failures.append(opens)
                s.unlisten(lst)

        threads = [threading.Thread(target=producer), threading.Thread(target=consumer)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        self.assertEqual(failures, [])
        self.assertEqual([c['open_ms'] for c in s.candles], sorted({c['open_ms'] for c in s.candles}))


if __name__ == '__main__':
    unittest.main()
