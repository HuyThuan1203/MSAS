"""V7.1 G3 / I10: native final promotion is a rule enforced in code, not a comment.

A venue's own closed flag publishes `final_native` only with >= NATIVE_FINAL_MIN_EQUAL consecutive equal finals against
the settled REST kline and zero corrections, per venue and market. OKX stays REST-final. REST reconcile stays on and the
live comparison (compared / equal / corrected / missing reference) is reported. No network: real long-run parity is G7.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from market_gateway import adapters as A  # noqa: E402
from market_gateway.adapters import NATIVE_FINAL_EVIDENCE, NATIVE_FINAL_MIN_EQUAL, PROVIDERS  # noqa: E402
from test_live_gateway import M1, T0  # noqa: E402
from test_v7_stream import StreamCase  # noqa: E402


class TestPromotionRule(unittest.TestCase):
    def test_threshold_and_current_decisions(self):
        self.assertEqual(NATIVE_FINAL_MIN_EQUAL, 30)
        st = {p: A.native_final_status(p) for p in ('binance', 'binance_usdm', 'okx')}
        self.assertEqual({p: (v['eligible'], v['waived']) for p, v in st.items()},
                         {'binance': (False, True), 'binance_usdm': (True, False), 'okx': (False, False)})
        self.assertFalse(PROVIDERS['okx'].ws_native_final, 'OKX stays REST-final')

    def test_every_promoted_provider_has_evidence_or_an_explicit_waiver(self):
        for pid, cls in sorted(PROVIDERS.items()):
            if cls.ws_native_final:
                st = A.native_final_status(pid)
                self.assertTrue(st['eligible'] or st['waived'], f'{pid}: native final without evidence')
                self.assertEqual(st['evidence']['corrections'], 0, pid)

    def test_flag_alone_is_not_enough(self):
        for pid in ('okx', 'bybit', 'kraken'):
            with mock.patch.object(PROVIDERS[pid], 'ws_native_final', True):
                self.assertFalse(A.native_final_allowed(PROVIDERS[pid]()), pid)
        unknown = type('P', (), {'id': 'brand_new', 'ws_native_final': True})()
        self.assertFalse(A.native_final_allowed(unknown))

    def test_one_correction_or_29_samples_blocks(self):
        for field, value in (('consecutive_equal', 29), ('corrections', 1)):
            with mock.patch.dict(NATIVE_FINAL_EVIDENCE['binance_usdm'], {field: value}):
                self.assertFalse(A.native_final_allowed(PROVIDERS['binance_usdm']()), field)

    def test_strict_mode_ignores_waivers(self):
        self.assertTrue(A.native_final_allowed(PROVIDERS['binance']()))
        self.assertFalse(A.native_final_allowed(PROVIDERS['binance'](), strict=True))
        self.assertTrue(A.native_final_allowed(PROVIDERS['binance_usdm'](), strict=True))


class TestEnforcedAtRuntime(StreamCase):
    def test_final_of_a_venue_without_evidence_comes_from_rest_only(self):
        with mock.patch.dict(NATIVE_FINAL_EVIDENCE['binance'], {'consecutive_equal': 5, 'waiver': None}):
            self.take()
            self.final(5, 105, 106, 104, 105.5)
            self.s.pump()
            self.assertEqual([e for e in self.take() if e['type'] == 'candle.closed'], [])
            self.fake.add(5, 105, 106, 104, 105.5)
            self.fake.now = T0 + 6 * M1
            self.s.step()
            closed = [e for e in self.take() if e['type'] == 'candle.closed']
            self.assertEqual([(e['finality'], e['transport']) for e in closed], [('final_settled', 'rest')])

    def test_strict_config_turns_the_waived_provider_into_rest_final(self):
        self.mgr.rt['strict_native_final'] = True
        self.take()
        self.final(5, 105, 106, 104, 105.5)
        self.s.pump()
        self.assertEqual([e for e in self.take() if e['type'] == 'candle.closed'], [])
        self.assertFalse(self.s.status_view()['native_final']['active'])

    def test_default_keeps_the_shipped_behaviour_and_reports_the_gap_to_the_rule(self):
        self.take()
        self.final(5, 105, 106, 104, 105.5)
        self.s.pump()
        self.assertEqual([e['finality'] for e in self.take() if e['type'] == 'candle.closed'], ['final_native'])
        nf = self.s.status_view()['native_final']
        self.assertTrue(nf['active'])
        self.assertEqual((nf['promotion']['eligible'], nf['promotion']['waived'], nf['promotion']['minimum_equal']),
                         (False, True, 30))


class TestLiveParityReport(StreamCase):
    def parity(self):
        return self.s.status_view()['native_final']['live_parity']

    def test_equal_final_is_counted_after_the_rest_check(self):
        self.final(5, 105, 106, 104, 105.5)
        self.s.pump()
        self.assertEqual(self.s.status_view()['native_final']['unverified'], 1)
        self.fake.add(5, 105, 106, 104, 105.5)
        self.fake.add(6, 106, 107, 105, 106.5)
        self.fake.now = T0 + 7 * M1
        self.s.step()
        self.assertEqual(self.parity(), {'compared': 1, 'equal': 1, 'corrected': 0, 'missing_reference': 0, 'streak': 1})
        self.assertEqual(self.s.status_view()['native_final']['unverified'], 0)

    def test_difference_is_a_correction_and_resets_the_streak(self):
        self.final(5, 105, 106, 104, 105.5)
        self.final(6, 106, 107, 105, 106.5)
        self.s.pump()
        self.fake.add(5, 105, 106, 104, 105.5)
        self.fake.add(6, 106, 107, 105, 106.9)                  # venue settled 6 differently
        self.fake.now = T0 + 7 * M1
        self.s.step()
        self.assertEqual(self.parity(), {'compared': 2, 'equal': 1, 'corrected': 1, 'missing_reference': 0, 'streak': 0})
        self.assertEqual([e['revision'] for e in self.take() if e['type'] == 'candle.corrected'], [2])

    def test_final_the_rest_never_returns_is_a_missing_reference_not_a_pass(self):
        self.final(5, 105, 106, 104, 105.5)
        self.s.pump()
        self.fake.add(6, 106, 107, 105, 106.5)                  # REST has 6 but never had 5
        self.fake.add(7, 107, 108, 106, 107.5)
        self.fake.now = T0 + 8 * M1
        self.s.step()
        p = self.parity()
        self.assertEqual((p['compared'], p['equal'], p['missing_reference']), (0, 0, 1))


if __name__ == '__main__':
    unittest.main()
