"""V7.1 G7 / I25: soak harness accounting (offline, deterministic). The multi-hour runs themselves are NOT executed here."""
from __future__ import annotations

import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests'), str(ROOT / 'scripts' / 'perf')]
import v71_soak_plan as P  # noqa: E402
from market_gateway import adapters as A  # noqa: E402
from market_gateway import streaming as S  # noqa: E402
from market_gateway import timeframes as T  # noqa: E402

M1 = 60_000
T0 = 1_700_000_040_000 - 1_700_000_040_000 % M1


class TestLedger(unittest.TestCase):
    def ledger(self, n=50):
        return P.Ledger('M1', T0), T0 + (n - 1) * M1

    def test_every_universe_member_is_in_exactly_one_bucket_randomised(self):
        rng = random.Random(7)
        for _ in range(200):
            led, last = self.ledger(rng.randint(1, 60))
            expect = {}
            for o in led.universe(last):
                pub = rng.random() < 0.8
                ref = rng.choice(['same', 'diff', 'missing', 'error', None])
                row = [1.0, 2.0, 0.5, 1.5, 3.0]
                if pub:
                    led.on_final(o, row, o + M1 + 100, rng.choice(['final_native', 'final_settled']), 'ws')
                if ref == 'same':
                    led.on_reference(o, list(row))
                elif ref == 'diff':
                    led.on_reference(o, [1.0, 2.0, 0.5, 1.6, 3.0])
                elif ref in ('missing', 'error'):
                    led.on_reference(o, ref)
                corrected = pub and rng.random() < 0.1
                if corrected:
                    led.on_corrected(o, [1.0, 2.0, 0.5, 1.7, 3.0])
                if not pub:
                    want = 'not_published_reference_has' if ref in ('same', 'diff') else 'not_published_no_reference'
                elif corrected:
                    want = 'corrected'
                elif ref == 'error':
                    want = 'reference_error'
                elif ref in ('missing', None):
                    want = 'missing_reference'
                else:
                    want = 'compared_equal' if ref == 'same' else 'compared_mismatch'
                expect[o] = want
            s = led.summary(last)
            self.assertTrue(s['exact'])
            self.assertEqual(s['sum_of_buckets'], s['universe'])
            for b in P.BUCKETS:
                self.assertEqual(s['buckets'][b], sum(1 for w in expect.values() if w == b), b)

    def test_bootstrap_history_and_duplicates_are_counted_not_compared(self):
        led, last = self.ledger(5)
        led.on_final(T0 - M1, [1, 1, 1, 1, 1], 1, 'final_settled', 'rest')
        led.on_final(T0, [1, 2, 0.5, 1.5, 1], 1, 'final_settled', 'rest')
        led.on_final(T0, [1, 2, 0.5, 1.5, 1], 2, 'final_settled', 'rest')
        led.on_corrected(T0 - M1, [9, 9, 9, 9, 9])
        s = led.summary(last)
        self.assertEqual((s['ignored_bootstrap_finals'], s['duplicates'], s['published_in_universe']), (1, 1, 1))
        self.assertEqual(s['universe'], 5)

    def test_a_missing_reference_is_never_counted_as_equal(self):
        led, last = self.ledger(3)
        for o in led.universe(last):
            led.on_final(o, [1, 2, 0.5, 1.5, None], 1, 'final_native', 'ws')
        s = led.summary(last)
        self.assertEqual(s['buckets']['compared_equal'], 0)
        self.assertEqual(s['buckets']['missing_reference'], 3)
        self.assertEqual(s['coverage_compared'], 0.0)

    def test_consecutive_equal_streak_resets_on_any_other_bucket(self):
        led, last = self.ledger(10)
        for i, o in enumerate(led.universe(last)):
            row = [1.0, 2.0, 0.5, 1.5, 1.0]
            led.on_final(o, row, 1, 'final_native', 'ws')
            led.on_reference(o, row if i != 4 else 'missing')
        self.assertEqual(led.summary(last)['max_consecutive_equal'], 5)

    def test_equality_tolerance_and_null_volume(self):
        self.assertTrue(P.same([1, 2, 0.5, 1.5, 3.0], [1, 2, 0.5, 1.5 + 1e-12, 3.0]))
        self.assertFalse(P.same([1, 2, 0.5, 1.5, 3.0], [1, 2, 0.5, 1.5001, 3.0]))
        self.assertTrue(P.same([1, 2, 0.5, 1.5, None], [1, 2, 0.5, 1.5, None]))
        self.assertFalse(P.same([1, 2, 0.5, 1.5, None], [1, 2, 0.5, 1.5, 0.0]), 'missing volume is null, never 0')


class TestSelfTest(unittest.TestCase):
    def test_dry_run_proves_exact_accounting_with_every_scripted_fault_in_its_bucket(self):
        res = P.self_test(verbose=False)
        self.assertEqual(res['self_test'], 'PASS', res['summary'])
        s = res['summary']
        self.assertTrue(s['exact'])
        self.assertEqual({k: v for k, v in s['buckets'].items() if k != 'compared_equal'},
                         {'compared_mismatch': 2, 'corrected': 1, 'missing_reference': 1, 'reference_error': 1,
                          'not_published_reference_has': 1, 'not_published_no_reference': 1})
        self.assertEqual(s['sum_of_buckets'], s['universe'])
        self.assertEqual(s['corrected_then_equal_to_reference'], 1)


class TestPlan(unittest.TestCase):
    def test_eighteen_distinct_series_each_supported_by_its_adapter(self):
        self.assertEqual(len(P.PLAN), 18)
        self.assertEqual(len(set(P.PLAN)), 18)
        for pid, tf in P.PLAN:
            self.assertIn(tf, A.PROVIDERS[pid].intervals, (pid, tf))
            self.assertNotEqual(pid, 'simulated')

    def test_three_hours_gives_enough_finals_only_for_m1_and_m5(self):
        rows = P.plan_rows(3.0)
        self.assertEqual({r['tf']: r['expected_finals'] for r in rows}, {'M1': 180, 'M5': 36, 'M15': 12})
        self.assertTrue(all(r['can_support_30_equal_rule'] == (r['tf'] != 'M15') for r in rows))

    def test_stream_flag_reflects_the_adapter(self):
        rows = {(r['provider'], r['tf']): r['stream'] for r in P.plan_rows()}
        self.assertTrue(rows[('coinbase', 'M5')])
        self.assertFalse(rows[('coinbase', 'M1')])
        self.assertTrue(rows[('kraken', 'M1')])

    def test_rotation_marker_matches_the_hub_rotation(self):
        self.assertEqual(P.ROTATION_MARK_S, S.ROTATE_SECONDS)
        self.assertEqual(P.ROTATION_MARK_S, 23 * 3600)

    def test_series_parsing(self):
        self.assertEqual(P.parse_series('binance:BTCUSDT:M1,coinbase:M5'),
                         [('binance', 'BTCUSDT', 'M1'), ('coinbase', 'BTCUSD', 'M5')])
        for bad in ('nope:BTCUSDT:M1', 'binance:BTCUSDT:X1', 'simulated:BTCUSDT:M1'):
            with self.assertRaises(SystemExit):
                P.parse_series(bad)

    def test_long_runs_need_an_explicit_flag(self):
        with self.assertRaises(SystemExit):
            P.run_live([('binance', 'BTCUSDT', 'M1')], 3.0, 'unused', 'ws')


class TestRotationTracker(unittest.TestCase):
    class Hub:
        def __init__(self):
            self.provider = type('P', (), {'id': 'x'})()
            self.st = {'connects': 0, 'errors': 0}

        def status(self):
            return dict(self.st)

    def test_initial_planned_rotation_and_error_reconnect_are_told_apart(self):
        hub = self.Hub()
        run = type('R', (), {'series': type('S', (), {'provider': type('P', (), {'ws_url': 'u'})()})()})()
        mgr = type('M', (), {'hubs': {'u': hub}})()
        state, log = {}, []
        for st, t in (({'connects': 1, 'errors': 0}, 1), ({'connects': 1, 'errors': 0}, 2),
                      ({'connects': 2, 'errors': 0}, 83_000), ({'connects': 3, 'errors': 1}, 83_100)):
            hub.st = st
            P.rotation_tracker(mgr, [run], state, t, log.append)
        self.assertEqual([x['kind'] for x in state['log']], ['initial', 'planned_rotation', 'reconnect_after_error'])


if __name__ == '__main__':
    unittest.main()
