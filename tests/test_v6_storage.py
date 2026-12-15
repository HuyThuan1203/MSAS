"""Offline failure-model tests for the live gateway. Uses synthetic observations."""
import concurrent.futures
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_live_gateway import FakeExchange, M1, T0, drain, manager
from market_gateway.store import SeriesStore


def row(i):
    return dict(open_ms=T0 + i * M1, open=100., high=102., low=99., close=101., volume=None)


class TransactionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = self.reopen()

    def reopen(self):
        return SeriesStore(self.root, 'binance', 'BTCUSDT', 'M1')

    def test_multi_day_rollback(self):
        self.store.append([row(0)])
        original = Path.open

        def fail_second(path, *args, **kwargs):
            if path.name == '2026-11-22.csv' and args == ('a',):
                raise OSError('second day unavailable')
            return original(path, *args, **kwargs)

        with patch.object(Path, 'open', fail_second), self.assertRaises(OSError):
            self.store.append([row(1), row(1440)])
        self.assertEqual(self.reopen().load(), [dict(row(0), revision=1)])
        self.assertEqual(self.store.load(), self.reopen().load())
        self.assertEqual(len(self.store.append([row(1), row(1440)])), 2)

    def test_process_death_either_side_of_commit(self):
        self.store.append([row(0)])
        script = """
import os, sys
from pathlib import Path
from market_gateway.store import SeriesStore
store = SeriesStore(Path(sys.argv[1]), 'binance', 'BTCUSDT', 'M1')
unlink = Path.unlink
def interrupt(path, *a, **kw):
    if path == store.undo and sys.argv[2] == 'before':
        os._exit(17)
    return unlink(path, *a, **kw)
Path.unlink = interrupt
store.append(%r)
os._exit(18)
""" % [row(1), row(1440)]
        for stage, code, expected in [('before', 17, [0]), ('after', 18, [0, 1, 1440])]:
            result = subprocess.run([sys.executable, '-c', script, str(self.root), stage],
                                    cwd=Path(__file__).resolve().parents[1], timeout=15)
            self.assertEqual(result.returncode, code)
            self.assertEqual(self.reopen().load(), [dict(row(i), revision=1) for i in expected])

    def test_concurrent_load_and_overlapping_writes(self):
        def work(i):
            if i % 2:
                self.store.append([row(i % 3), row(4)])
            return self.store.load()

        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            for rows in pool.map(work, range(30)):
                if rows:
                    self.assertEqual(rows[-1], dict(row(4), revision=1))
                    self.assertGreaterEqual(len(rows), 2)
        self.assertEqual(self.reopen().load(), [dict(row(i), revision=1) for i in [0, 1, 2, 4]])

    def test_legacy_preserved_idempotent_and_malformed_fails_closed(self):
        self.store.append([row(1), row(0), dict(row(1), high=105.)])
        folder = self.store.dir
        manifest = folder / 'legacy.json'
        manifest.unlink()  # present the original daily CSV schema without V6 metadata
        src = next(folder.glob('*.csv'))
        self.assertEqual(self.reopen().load(), self.store.load())
        self.assertEqual(self.reopen().load(), self.store.load())
        self.assertEqual(json.loads(manifest.read_bytes())['days'][src.name]['rows'], 3)
        self.assertEqual((folder / 'legacy' / src.name).read_bytes(), src.read_bytes())
        with src.open('a') as f:
            f.write('corrupt')
        with self.assertRaises(OSError):
            self.reopen().load()


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.fx = FakeExchange()
        self.extend(0, 90)
        self.mgr = manager(self.root, self.fx, history_limit=100, fallback_after_failures=1)
        self.series = self.mgr.subscribe('binance', 'BTCUSDT', 'M1')

    def extend(self, start, stop):
        for i in range(start, stop):
            self.fx.add(i, 10, 11, 9, 10)
        self.fx.now = T0 + stop * M1

    def test_gap_outside_revision_horizon_and_overlapping_revision(self):
        missing = T0 + M1
        hidden = self.fx.candles.pop(missing)
        s = self.series
        s.step()
        # An old hole the venue answered without its candle is reported, not blocking (V7), and still repaired.
        self.assertEqual((s.gaps, s.status_view()['gaps_pending']), (1, 0))
        q = s.listen(None).queue
        self.fx.candles[missing] = hidden
        self.fx.add(65, 10, 14, 9, 10)
        self.extend(90, 92)
        s.step()
        self.assertEqual(s.status, 'live')
        self.assertEqual(s.candles[65]['revision'], 2)
        self.assertEqual(len(s.candles), 92)
        self.assertEqual(s.candles, s.store.load())
        self.assertEqual([e['type'] for e in drain(q)], ['history.reset', 'feed.status'])

    def test_disk_failure_does_not_emit_or_switch(self):
        s = self.series
        s.step()
        q = s.listen(None).queue
        self.extend(90, 93)
        with patch.object(s.store, 'append', side_effect=OSError('private path')):
            s.step()
        self.assertEqual(s.provider.id, 'binance')
        self.assertEqual(len(s.candles), 90)
        self.assertNotIn('private path', s.detail)
        self.assertEqual([e['type'] for e in drain(q)], ['feed.status'])
        s.step()
        self.assertEqual([e['candle']['index'] for e in drain(q) if e['type'] == 'candle.closed'], [90, 91, 92])

    def test_replay_beyond_old_trim_and_restart(self):
        s = self.series
        s.step()
        self.extend(90, 450)
        s.step()
        self.assertEqual(len(s.candles), 450)
        other = manager(self.root, self.fx).subscribe('binance', 'BTCUSDT', 'M1')
        other.step()
        self.assertEqual(s.candles, other.candles)
        self.assertEqual(s.series_key, other.series_key)
        self.assertNotEqual(s.lineage_id, other.lineage_id)

    def test_too_many_replay_events_require_reset(self):
        s = self.series
        limit = s.listen(None).queue.maxsize
        for _ in range(limit + 1):
            s._emit('feed.status', status='live')
        self.assertTrue(s.listen(0).overflow)

    def test_overdue_tail_is_stale(self):
        s = self.series
        s.step()
        self.fx.now += 2 * M1
        s.step()
        self.assertEqual(s.status, 'stale')

    def test_fallback_disabled_and_permanent_failure_cycle(self):
        self.fx.down = {'api.bybit.com': 451, 'api.binance.com': 451}
        s = self.mgr.subscribe('bybit', 'BTCUSDT', 'M1')
        self.mgr.rt['fallback_providers'] = []
        s.step()
        self.assertEqual(s.provider.id, 'bybit')
        self.mgr.rt['fallback_providers'] = ['bybit']
        s.step()
        self.assertEqual(s.provider.id, 'binance')
        s.step()
        self.assertEqual(s.provider.id, 'binance')
        self.assertEqual(s.status, 'error')

    def test_partial_cannot_replace_closed_head(self):
        from market_gateway.adapters import Bar
        s = self.series
        s.step()
        with s.lock:
            s._apply([Bar(T0 + 89 * M1, 10, 11, 9, 10, None, False)])
        self.assertIsNone(s.partial)
