"""G4 (I13): versioned, validated engine checkpoints; bounded replay with a reference (cold) fallback."""
from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts' / 'perf'))

from market_gateway.db import Checkpoints, prefix_hash  # noqa: E402
from market_gateway.db import sqlite_store as S  # noqa: E402
import v7_db_bench as B  # noqa: E402

M1 = 60_000
T0 = 1_795_000_000_000 - 1_795_000_000_000 % 86_400_000
EV, LIN = 'v6.0', 'L#1'


def row(i, close=101.):
    return dict(open_ms=T0 + i * M1, open=100., high=102., low=99., close=close, volume=None)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.db = S.open_db(self.tmp / 'm.sqlite3')
        self.addCleanup(self.db.close)
        self.store = S.SqliteSeriesStore(self.db, self.tmp / 'data', 'binance', 'BTCUSDT', 'M1')
        self.key = self.store.series_key
        self.cp = Checkpoints(self.db)


class CheckpointValidation(Base):
    def test_save_restore_and_bounded_tail(self):
        self.store.append([row(i) for i in range(10)])
        saved = self.cp.save(self.key, EV, LIN, {'n': 10, 'x': [1, 2]}, through_open_ms=T0 + 6 * M1)
        self.assertEqual((saved['candles'], saved['through_open_ms']), (7, T0 + 6 * M1))
        got = self.cp.restore(self.key, EV, LIN)
        self.assertEqual((got['mode'], got['reason'], got['rejected']), ('resume', 'ok', []))
        self.assertEqual(got['checkpoint']['state'], {'n': 10, 'x': [1, 2]})
        tail = self.cp.tail(self.key, got['tail_after_ms'])
        self.assertEqual([r['open_ms'] - T0 for r in tail], [7 * M1, 8 * M1, 9 * M1])      # replay bounded to the tail
        self.assertEqual(self.cp.restore(self.key, EV, LIN)['checkpoint']['prefix_hash'], saved['prefix_hash'])
        self.assertEqual(saved['prefix_hash'], prefix_hash(self.store.load()[:7]))

    def test_no_checkpoint_is_a_cold_start(self):
        self.store.append([row(0)])
        got = self.cp.restore(self.key, EV, LIN)
        self.assertEqual((got['mode'], got['reason'], got['checkpoint']), ('cold', 'no_checkpoint', None))
        self.assertEqual(len(self.cp.tail(self.key, None)), 1)

    def test_corrupt_state_is_rejected_and_never_returned(self):
        self.store.append([row(i) for i in range(5)])
        self.cp.save(self.key, EV, LIN, {'n': 1})
        self.db.conn.execute("UPDATE engine_checkpoints SET state = '{\"n\":2}'")        # valid JSON, other content
        got = self.cp.restore(self.key, EV, LIN)
        self.assertEqual((got['mode'], got['reason']), ('cold', 'state_corrupt'))
        self.assertIsNone(got['checkpoint'])

    def test_stale_checkpoint_after_a_correction_falls_back_to_an_older_valid_one(self):
        self.store.append([row(i) for i in range(10)])
        self.cp.save(self.key, EV, LIN, {'at': 3}, through_open_ms=T0 + 3 * M1)
        self.cp.save(self.key, EV, LIN, {'at': 8}, through_open_ms=T0 + 8 * M1)
        self.store.append([row(5, close=101.5)])                  # revision 2 inside the newer prefix only
        got = self.cp.restore(self.key, EV, LIN)
        self.assertEqual((got['mode'], got['checkpoint']['state']), ('resume', {'at': 3}))
        self.assertEqual(got['rejected'], [{'through_open_ms': T0 + 8 * M1, 'reason': 'prefix_mismatch'}])
        self.assertEqual(len(self.cp.tail(self.key, got['tail_after_ms'])), 6)         # the corrected candle is replayed
        self.store.append([row(2, close=101.5)])                  # now the older one is stale too
        got = self.cp.restore(self.key, EV, LIN)
        self.assertEqual((got['mode'], got['reason']), ('cold', 'prefix_mismatch'))

    def test_engine_version_lineage_format_and_missing_candle(self):
        self.store.append([row(i) for i in range(6)])
        self.cp.save(self.key, EV, LIN, {'a': 1})
        self.assertEqual(self.cp.restore(self.key, 'v7.0', LIN)['reason'], 'engine_version_changed')
        self.assertEqual(self.cp.restore(self.key, EV, 'other#2')['reason'], 'lineage_mismatch')
        self.cp.put(self.key, 'old', T0, 'whatever', {'a': 1}, lineage_id=LIN)           # unvalidated legacy insert
        self.assertEqual(self.cp.restore(self.key, 'old', LIN)['reason'], 'unvalidated_format')
        with self.assertRaises(ValueError):                                              # must end at a stored candle
            self.cp.save(self.key, EV, LIN, {'a': 1}, through_open_ms=T0 + 99 * M1)
        self.db.conn.execute('DELETE FROM candle_revisions WHERE open_ms = ?', (T0 + 5 * M1,))
        self.assertEqual(self.cp.restore(self.key, EV, LIN)['reason'], 'through_missing')

    def test_state_with_nan_is_refused_and_retention_drops_checkpoints(self):
        self.store.append([row(i) for i in range(6)])
        with self.assertRaises(ValueError):
            self.cp.save(self.key, EV, LIN, {'x': float('nan')})
        self.cp.save(self.key, EV, LIN, {'a': 1})
        self.assertEqual(self.store.forget(T0 + 2 * M1), 2)
        self.assertEqual(self.cp.restore(self.key, EV, LIN)['reason'], 'no_checkpoint')

    def test_keep_limit_and_prune(self):
        self.store.append([row(i) for i in range(8)])
        for i in range(2, 8):
            self.cp.save(self.key, EV, LIN, {'i': i}, through_open_ms=T0 + i * M1, keep=3)
        self.assertEqual([r[0] - T0 for r in self.db.query('SELECT through_open_ms FROM engine_checkpoints ORDER BY 1')],
                         [5 * M1, 6 * M1, 7 * M1])
        self.assertEqual(self.cp.prune(self.key, EV), 3)

    def test_restore_never_mutates_and_is_repeatable(self):
        self.store.append([row(i) for i in range(4)])
        self.cp.save(self.key, EV, LIN, {'a': 1})
        before = self.db.query('SELECT * FROM engine_checkpoints')
        first = [self.cp.restore(self.key, EV, LIN) for _ in range(3)]
        self.assertTrue(all(x == first[0] for x in first))
        self.assertEqual(self.db.query('SELECT * FROM engine_checkpoints'), before)


@unittest.skipUnless(shutil.which('node'), 'node not installed')
class ColdVersusResumed(unittest.TestCase):
    """Real engine (static/advanced_engine.js) state through the database: resumed == cold, byte for byte."""

    def parity(self, n, tail, tamper=None):
        candles = B.gen_candles(n, seed=11)
        split = n - tail
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            work = Path(tmp)
            db = S.open_db(work / 'e.sqlite3')
            try:
                store = S.SqliteSeriesStore(db, work / 'd', 'bench', 'BENCH', 'M15')
                store.append(candles)
                snap = work / 'snap.json'
                cold = B.node_run('cold', candles, split, work, snap)
                cp = Checkpoints(db)
                cp.save(store.series_key, 'v6.0', 'bench#1', json.loads(snap.read_text(encoding='utf-8')),
                        through_open_ms=candles[split - 1]['open_ms'])
                if tamper:
                    tamper(db, store)
                got = cp.restore(store.series_key, 'v6.0', 'bench#1')
                current = store.load()                                   # what the database holds now (corrections included)
                if got['mode'] == 'resume':
                    snap.write_text(json.dumps(got['checkpoint']['state']), encoding='utf-8')
                    again = B.node_run('resume', current, split, work, snap)
                else:
                    again = B.node_run('cold', current, split, work, work / 'ignored.json')
                return got, cold, again
            finally:
                db.close()

    def test_resumed_equals_cold_for_several_split_points(self):
        for n, tail in ((300, 1), (300, 37), (700, 150)):
            with self.subTest(n=n, tail=tail):
                got, cold, resumed = self.parity(n, tail)
                self.assertEqual(got['mode'], 'resume')
                self.assertEqual(resumed['restore_ms'] > 0, True)
                self.assertEqual((resumed['final_sha'], resumed['tail_sha']), (cold['final_sha'], cold['tail_sha']))
                self.assertEqual(resumed['tail_n'], tail)

    def test_corrupt_or_stale_checkpoint_replays_cold_with_the_same_result(self):
        def corrupt(db, store):
            db.conn.execute("UPDATE engine_checkpoints SET state = replace(state, '\"count\"', '\"cnt\"')")

        def stale(db, store):
            r = store.load()[100]
            store.append([dict(r, close=r['close'] + 0.01, high=r['high'] + 0.01)])      # correction inside the prefix
        for name, tamper, reason in (('corrupt', corrupt, 'state_corrupt'), ('stale', stale, 'prefix_mismatch')):
            with self.subTest(name):
                got, cold, replay = self.parity(300, 40, tamper)
                self.assertEqual((got['mode'], got['reason']), ('cold', reason))
                if name == 'corrupt':
                    self.assertEqual(replay['final_sha'], cold['final_sha'])      # reference path == original run
                else:                                                             # replays the corrected history
                    self.assertNotEqual(replay['final_sha'], cold['final_sha'])


if __name__ == '__main__':
    unittest.main()
