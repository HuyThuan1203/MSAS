"""Failing-first V6 preflight on the production gateway, without live credentials.

Run from the repository root after placing this file in tests/:
    python -m unittest discover -s tests -p test_v6_live_preflight.py -v

These tests describe desired invariants, not evidence of the reported live UI bug.
"""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_live_gateway import FakeExchange, M1, T0, manager
from market_gateway.store import SeriesStore


class TestV6LivePreflight(unittest.TestCase):
    def test_missing_closed_bar_is_recovered_beyond_poll_overlap(self):
        with tempfile.TemporaryDirectory() as root:
            fx = FakeExchange()
            for i in range(12):
                fx.add(i, 100 + i, 101 + i, 99 + i, 100.5 + i)
            missing = T0 + 2 * M1
            saved = fx.candles.pop(missing)
            fx.now = T0 + 12 * M1 + 1
            m = manager(root, fx)
            s = m.subscribe('binance', 'BTCUSDT', 'M1')
            s.step()
            self.assertTrue(s.bootstrapped)
            self.assertEqual(s.gaps, 1)
            self.assertNotIn(missing, [r['open_ms'] for r in s.candles])
            # The provider now has the missing bar, well before the last 3 bars.
            fx.candles[missing] = saved
            for _ in range(5):
                s.step()
            self.assertEqual(s.gaps, 0, 'old gap must be explicitly repaired')
            self.assertEqual([r['open_ms'] for r in s.candles],
                             [T0 + i * M1 for i in range(12)])

    def test_failed_persistence_does_not_poison_deduplication(self):
        with tempfile.TemporaryDirectory() as root:
            s = SeriesStore(Path(root), 'binance', 'BTCUSDT', 'M1')
            rec = dict(open_ms=T0, open=100.0, high=102.0, low=99.0,
                       close=101.0, volume=None)
            self.assertEqual(s.load(10), [])
            real_open = Path.open

            def fail_append(path, *args, **kwargs):
                mode = args[0] if args else kwargs.get('mode', 'r')
                if path.suffix == '.csv' and 'a' in mode:
                    raise OSError('injected disk failure before write')
                return real_open(path, *args, **kwargs)

            with patch.object(Path, 'open', fail_append):
                with self.assertRaises(OSError):
                    s.append([rec])
            # A healthy retry must persist exactly one row; restart is the oracle.
            s.append([rec])
            s.append([rec])
            fresh = SeriesStore(Path(root), 'binance', 'BTCUSDT', 'M1')
            rows = fresh.load(10)
            self.assertEqual(len(rows), 1, 'retry was incorrectly deduplicated')
            self.assertEqual(rows[0]['open_ms'], T0)
            self.assertEqual(rows[0]['revision'], 1)
            self.assertIsNone(rows[0]['volume'])


if __name__ == '__main__':
    unittest.main()
