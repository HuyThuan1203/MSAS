"""V7.1 G3 / I08: transport freshness is not structural continuity.

A hole the venue never fills stays a hole: no bar is made up, the series keeps running (`live`), the closed history
reports `structure.continuity == 'uncertain'`, the candle after the hole is marked `gap_before`, and a NEW swing alert
whose 3-candle confirming window spans the hole is held (not pushed as definitive). The core engine rules are untouched
(static/engine.js, static/advanced_engine.js): only markers and delivery are decided here. Owner sign-off:
docs/v7/STREAM_CONTINUITY.md.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from test_live_gateway import M1, T0, FakeExchange, drain, manager  # noqa: E402


class GapCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root, self.fx = tmp.name, FakeExchange()

    def extend(self, start, stop, skip=()):
        for i in range(start, stop):
            if i not in skip:
                self.fx.add(i, 10 + i, 11 + i, 9 + i, 10.5 + i)
        self.fx.now = T0 + stop * M1

    def gappy(self, **rt):
        """300 candles of which 100 and 101 never exist at the venue (the app was off, the venue has no data)."""
        self.extend(0, 60)
        manager(self.root, self.fx, **rt).subscribe('binance', 'BTCUSDT', 'M1').step()
        self.extend(60, 300, skip=(100, 101))
        self.mgr = manager(self.root, self.fx, **rt)
        s = self.mgr.subscribe('binance', 'BTCUSDT', 'M1')
        q = s.listen(None).queue
        s.step()
        for _ in range(4):
            s._repair_due = 0
            s.step()
        return s, q


class TestFreshnessIsNotContinuity(GapCase):
    def test_unfillable_gap_is_reported_not_bridged(self):
        s, q = self.gappy()
        view = s.status_view()
        self.assertEqual((view['status'], view['gaps'], view['gaps_pending']), ('live', 1, 0), 'transport is current')
        st = view['structure']
        self.assertEqual((st['continuity'], st['unresolved_gaps']), ('uncertain', 1), 'structure is not')
        self.assertEqual(st['gap_spans'][0]['missing_from'], '2026-11-21 01:40:00+00:00')
        opens = [r['open_ms'] for r in s.candles]
        self.assertNotIn(T0 + 100 * M1, opens)
        self.assertNotIn(T0 + 101 * M1, opens)
        self.assertEqual(len(opens), 288)   # candles 10..299 minus the two holes                      # nothing fabricated
        snap = s.snapshot()
        flagged = [c['open_ms'] for c in snap['candles'] if c.get('gap_before')]
        self.assertEqual(flagged, [T0 + 102 * M1])
        self.assertTrue(snap['live']['structure']['continuity'] == 'uncertain')

    def test_continuous_history_has_no_marker_and_a_stale_feed_does_not_make_it_uncertain(self):
        self.extend(0, 60)
        s = manager(self.root, self.fx).subscribe('binance', 'BTCUSDT', 'M1')
        s.step()
        self.fx.now = T0 + 90 * M1                              # venue stopped publishing: transport goes stale
        s.next_due = 0
        s.step()
        view = s.status_view()
        self.assertEqual(view['status'], 'stale')
        self.assertEqual(view['structure']['continuity'], 'continuous')
        self.assertFalse(any(c.get('gap_before') for c in s.snapshot()['candles']))

    def test_a_gap_that_opens_while_running_marks_the_next_closed_candle(self):
        self.extend(0, 60)
        s = manager(self.root, self.fx).subscribe('binance', 'BTCUSDT', 'M1')
        q = s.listen(None).queue
        s.step()
        drain(q)
        self.extend(60, 66, skip=(61, 62))
        s._repair_due = 0
        s.step()
        closed = [e for e in drain(q) if e['type'] == 'candle.closed']
        self.assertEqual([(e['candle']['open_ms'] - T0) // M1 for e in closed if e['candle'].get('gap_before')], [63])

    def test_gap_filled_late_restores_continuity(self):
        s, q = self.gappy()
        self.fx.add(100, 10, 11, 9, 10.5)
        self.fx.add(101, 10, 11, 9, 10.5)
        for _ in range(3):
            s._repair_due = 0
            s.step()
        self.assertEqual((s.gaps, s.status_view()['structure']['continuity']), (0, 'continuous'))


class TestUncertainAlertsAreHeld(GapCase):
    def rec(self, s, index, status='new', key=None):
        return {'status': status, 'dedupe_key': key or f'k{index}', 'candle': {'index': index}}

    def setUp(self):
        super().setUp()
        self.s, _ = self.gappy()
        self.sent = []
        self.mgr.signal_listeners.append(self.sent.append)
        self.b = self.s._gap_idx[0]                             # first candle after the hole
        self.key = self.s.id

    def deliver(self, *recs):
        self.mgr._on_records(self.key, list(recs), {'op': 'appended'})
        return [e['record']['dedupe_key'] for e in self.sent]

    def test_window_that_spans_the_hole_is_uncertain_others_are_not(self):
        c = self.s.continuity_at
        self.assertEqual([c(self.b - 2), c(self.b - 1), c(self.b), c(self.b + 1), c(self.b + 2)],
                         ['continuous', 'continuous', 'uncertain', 'uncertain', 'continuous'])

    def test_new_alert_across_the_hole_is_held_and_visible_in_the_api(self):
        sent = self.deliver(self.rec(self.s, self.b - 1), self.rec(self.s, self.b), self.rec(self.s, self.b + 1),
                            self.rec(self.s, self.b + 5))
        self.assertEqual(sent, [f'k{self.b - 1}', f'k{self.b + 5}'])
        self.assertEqual([e['record']['dedupe_key'] for e in self.mgr.held_signals], [f'k{self.b}', f'k{self.b + 1}'])
        api = {e['record']['dedupe_key']: e['continuity'] for e in self.mgr.recent_signals(self.key)}
        self.assertEqual(api[f'k{self.b}'], 'uncertain')
        self.assertEqual(api[f'k{self.b + 5}'], 'continuous')

    def test_corrections_pass_but_a_held_alert_is_never_updated_or_retracted_on_the_wire(self):
        self.deliver(self.rec(self.s, self.b))
        self.assertEqual(self.deliver(self.rec(self.s, self.b, 'update')), [])
        self.assertEqual(self.deliver(self.rec(self.s, self.b, 'retract')), [])
        # an alert that WAS announced is retracted normally, even if the history now has a hole near it
        self.assertEqual(self.deliver(self.rec(self.s, self.b + 3), self.rec(self.s, self.b, 'update', key='other')),
                         [f'k{self.b + 3}', 'other'])

    def test_hold_can_be_switched_off(self):
        self.mgr.rt['hold_uncertain_signals'] = False
        self.assertEqual(self.deliver(self.rec(self.s, self.b)), [f'k{self.b}'])
        self.assertEqual(self.sent[0]['continuity'], 'uncertain', 'still flagged')


if __name__ == '__main__':
    unittest.main()
