"""G2 durable SQLite store tests (stdlib, offline, synthetic observations only)."""
from __future__ import annotations

import json
import random
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))

from market_gateway.store import SeriesStore  # noqa: E402
from market_gateway.db import sqlite_store as S  # noqa: E402
import v7_migrate_csv_to_sqlite as MIG  # noqa: E402

M1 = 60_000
T0 = 1_795_000_000_000 - 1_795_000_000_000 % 86_400_000  # UTC midnight


def row(i, close=101., volume=None):
    return dict(open_ms=T0 + i * M1, open=100., high=102., low=99., close=close, volume=volume)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.path = self.tmp / 'msas.sqlite3'
        self.db = self.open()

    def open(self, **kw):
        db = S.open_db(self.path, **kw)
        self.addCleanup(db.close)
        return db

    def store(self, db=None):
        return S.SqliteSeriesStore(db or self.db, self.tmp / 'data', 'binance', 'BTCUSDT', 'M1')


class MigrationTests(Base):
    def test_pragmas_and_records(self):
        info = self.db.info()
        self.assertEqual(info['journal_mode'], 'wal')
        self.assertEqual(info['synchronous'], 2)  # FULL
        self.assertEqual(info['foreign_keys'], 1)
        self.assertEqual(info['migrations'], [1, 2])
        self.assertEqual(info['sqlite_version'], sqlite3.sqlite_version)
        self.assertEqual(self.open().applied, [])  # idempotent reopen
        tables = {r[0] for r in self.db.query("SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
        for t in ('providers', 'instruments', 'series', 'candle_revisions', 'candles_current', 'ingestion_offsets',
                  'gaps', 'event_log', 'engine_checkpoints', 'notification_outbox', 'notification_deliveries',
                  'users', 'devices', 'watchlists', 'user_settings', 'alert_rules', 'subscriptions'):
            self.assertIn(t, tables)
        cols = {r[1] for r in self.db.query('PRAGMA table_info(devices)')}
        self.assertFalse({'push_token', 'token', 'password', 'secret'} & cols)

    def test_hash_drift_and_unknown_version_refused(self):
        self.db.conn.execute("UPDATE schema_migrations SET sha256 = 'x' WHERE version = 1")
        with self.assertRaises(S.SchemaDriftError):
            S.open_db(self.path)
        self.db.conn.execute('UPDATE schema_migrations SET sha256 = ? WHERE version = 1',
                             (S._migration_files(S.MIGRATIONS_DIR)[0][2],))
        self.db.conn.execute("INSERT INTO schema_migrations VALUES (9999, '9999_future.sql', 'h', 'now')")
        with self.assertRaises(S.SchemaDriftError):
            S.open_db(self.path)

    def test_failing_migration_is_atomic_and_unrecorded(self):
        mig = self.tmp / 'mig'
        mig.mkdir()
        for f in sorted(S.MIGRATIONS_DIR.glob('0*.sql')):
            shutil.copy(f, mig)
        (mig / '0003_bad.sql').write_text('CREATE TABLE extra (x INTEGER);\nINSERT INTO nope VALUES (1);\n')
        with self.assertRaises(S.StorageError):
            S.open_db(self.path, migrations_dir=mig)
        self.assertEqual(self.db.info()['migrations'], [1, 2])
        self.assertFalse(self.db.query("SELECT name FROM sqlite_master WHERE name = 'extra'"))
        (mig / '0003_bad.sql').write_text('CREATE TABLE extra (x INTEGER);\n')
        self.assertEqual(self.open(migrations_dir=mig).applied, [3])


class DifferentialTests(Base):
    def test_random_appends_match_csv_bit_exact(self):
        rnd = random.Random(7)
        csv_store = SeriesStore(self.tmp / 'data', 'binance', 'BTCUSDT', 'M1')
        sql_store = self.store()
        rows = {}
        for _ in range(120):
            batch = []
            for _ in range(rnd.randint(0, 6)):
                i = rnd.randint(0, 3000)  # spans three UTC days
                if i in rows and rnd.random() < 0.5:
                    rec = dict(rows[i])  # identical duplicate (sometimes as ints)
                else:
                    lo = rnd.choice([1e-9, 0.1, 1.0, 3.7, 1e5, 123456.789, 1e12]) * rnd.random() + 1e-12
                    o, c = lo + rnd.random() * lo, lo + rnd.random() * lo
                    rec = dict(open_ms=T0 + i * M1, open=o, high=max(o, c) + rnd.random(), low=lo, close=c,
                               volume=rnd.choice([None, 0.0, rnd.random() * 1e6, 0.1 + 0.2, 5e-324]))
                    if rnd.random() < 0.1:
                        rec.update(open=100, high=110, low=90, close=105)
                rows[i] = rec
                batch.append(rec)
            a, b = csv_store.append(batch), sql_store.append(batch)
            self.assertEqual([S.exact(r) for r in a], [S.exact(r) for r in b])
        self.assertTrue(any(r['revision'] > 1 for r in csv_store.load()))
        fresh_csv = SeriesStore(self.tmp / 'data', 'binance', 'BTCUSDT', 'M1').load()
        fresh_sql = self.store(self.open()).load()
        self.assertEqual([S.exact(r) for r in fresh_csv], [S.exact(r) for r in fresh_sql])
        self.assertEqual(fresh_csv, fresh_sql)
        self.assertEqual(csv_store.load(5), sql_store.load(5))
        keys = [r['open_ms'] for r in fresh_csv[:3]]
        self.assertEqual(csv_store.committed(keys), sql_store.committed(keys))
        with self.assertRaises(ValueError):
            sql_store.append([dict(row(1), high=1.0)])
        self.assertEqual(sql_store.append([]), [])

    def test_offset_meta_and_forget(self):
        s = self.store()
        s.append([row(0), row(2)])
        s.append([row(1)])
        self.assertEqual(S.offsets(self.db, s.series_key)['through_open_ms'], T0 + 2 * M1)
        s.write_meta({'series_key': 'binance|x|spot|BTCUSDT|last|M1|24x7', 'lineage_id': 'L#1'})
        self.assertEqual(self.db.query('SELECT lineage_id FROM series')[0][0], 'L#1')
        s.forget(T0 + M1)
        self.assertEqual([r['open_ms'] for r in self.store(self.open()).load()], [T0 + M1, T0 + 2 * M1])
        reopened = self.store(self.open())
        reopened.load()
        self.assertTrue(reopened.truncated)
        self.assertEqual(reopened.append([row(0)])[0]['revision'], 1)


class ShadowTests(Base):
    def make(self):
        return S.ShadowSeriesStore(SeriesStore(self.tmp / 'data', 'binance', 'BTCUSDT', 'M1'), self.store(),
                                   compare_loads=True)

    def test_match_then_mismatch_and_error_never_raise(self):
        sh = self.make()
        self.assertEqual(sh.append([row(0), row(1)])[1]['revision'], 1)
        sh.load()
        self.assertTrue(sh.verify())
        self.assertEqual((sh.mismatches, sh.errors), (0, 0))
        # SQLite diverges behind the shadow's back: CSV values are still returned.
        sh.sql.append([row(2, close=100.5)])
        out = sh.append([row(2)])
        self.assertEqual(out, [dict(row(2), revision=1)])
        self.assertGreaterEqual(sh.mismatches, 2)  # append and committed both differ
        self.assertIn(sh.last_mismatch['op'], ('append', 'committed'))
        self.assertFalse(sh.verify())
        with patch.object(sh.sql, 'append', side_effect=sqlite3.OperationalError('disk I/O error')):
            self.assertEqual(sh.append([row(3)]), [dict(row(3), revision=1)])
        self.assertEqual(sh.errors, 1)
        self.assertIn('disk I/O error', sh.last_error)
        self.assertEqual(sh.load(), sh.csv.load())
        sh._latest = None
        self.assertIsNone(sh.sql._latest)


class LogOutboxTests(Base):
    def test_event_log_idempotent_monotonic(self):
        log = S.EventLog(self.db)
        ev = [{'event_id': f'k|{i}|r1', 'series_key': 'k', 'type': 'candle.closed', 'payload': {'i': i}}
              for i in range(5)]
        c1 = log.append(ev)
        self.assertEqual(c1, sorted(c1))
        self.assertEqual(log.append(ev[2:4]), c1[2:4])
        c2 = log.append([{'event_id': 'j|1', 'series_key': 'j', 'type': 'x', 'payload': {}}])
        self.assertGreater(c2[0], c1[-1])
        self.assertEqual(log.high_watermark(), c2[0])
        self.assertEqual([e['payload']['i'] for e in log.read_after(c1[1], 'k')], [2, 3, 4])
        self.assertEqual(len(log.read_after(0, limit=2)), 2)
        self.assertEqual(self.db.query('SELECT COUNT(*) FROM event_log')[0][0], 6)

    def test_checkpoints(self):
        cp = S.Checkpoints(self.db)
        self.assertIsNone(cp.get_latest('k', 'v1'))
        cp.put('k', 'v1', 10, 'h10', {'a': 1})
        cp.put('k', 'v1', 20, 'h20', {'a': 2})
        cp.put('k', 'v2', 30, 'h30', {})
        got = cp.get_latest('k', 'v1')
        self.assertEqual((got['through_open_ms'], got['prefix_hash'], got['state']), (20, 'h20', {'a': 2}))

    def test_outbox_unique_claim_transitions(self):
        ob = S.Outbox(self.db)
        a = ob.enqueue('telegram:1', 'e1', 1, {'t': 'x'}, next_attempt_ms=100)
        self.assertEqual(ob.enqueue('telegram:1', 'e1', 1, {'t': 'other'}), a)
        b = ob.enqueue('telegram:1', 'e1', 2, {}, next_attempt_ms=100)
        c = ob.enqueue('telegram:1', 'e2', 1, {}, next_attempt_ms=10_000)
        self.assertEqual(len({a, b, c}), 3)
        claimed = ob.claim_due(1000, 10)
        self.assertEqual([x['id'] for x in claimed], [a, b])
        self.assertTrue(all(x['state'] == 'sending' and x['attempts'] == 1 for x in claimed))
        self.assertEqual(ob.claim_due(1000, 10), [])  # never claimed twice
        ob.mark_sent(a, 'msg-9')
        with self.assertRaises(ValueError):
            ob.mark_sent(a)
        ob.mark_retry(b, 2000, 'HTTP 429')
        self.assertEqual(ob.get(b)['state'], 'pending')
        self.assertEqual([x['id'] for x in ob.claim_due(2000, 10)], [b])
        ob.mark_uncertain(b, 'timeout after send')
        ob.mark_dead(b, 'operator')
        self.assertEqual((ob.get(a)['message_ref'], ob.get(b)['state'], ob.get(b)['attempts']), ('msg-9', 'dead', 2))
        outcomes = [r[0] for r in self.db.query('SELECT outcome FROM notification_deliveries ORDER BY id')]
        self.assertEqual(outcomes, ['sent', 'retry', 'uncertain', 'dead'])
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.conn.execute("UPDATE notification_outbox SET state = 'bogus' WHERE id = ?", (c,))

    def test_commit_derived_atomic(self):
        s = self.store()
        s.append([row(0)])
        ev = [{'event_id': 'e1', 'series_key': 'k', 'type': 'structure.swing', 'payload': {}}]
        items = [{'destination': 'd', 'event_id': 'e1', 'revision': 1, 'payload': {}},
                 {'destination': 'd', 'event_id': 'e1', 'revision': 1, 'payload': {}}]
        boom = RuntimeError('crash')

        def hook(p):
            if p == 'derived.before_commit':
                raise boom
        S.set_fault_hook(hook)
        try:
            with self.assertRaises(RuntimeError):
                S.commit_derived(self.db, s.series_key, ev, items, 1)
        finally:
            S.set_fault_hook(None)
        self.assertEqual(self.db.query('SELECT COUNT(*) FROM event_log')[0][0], 0)
        self.assertEqual(self.db.query('SELECT COUNT(*) FROM notification_outbox')[0][0], 0)
        self.assertIsNone(S.offsets(self.db, s.series_key)['processed_cursor'])
        bad = items + [{'destination': 'd', 'event_id': 'e2', 'revision': 1, 'payload': float('nan')}]
        with self.assertRaises(ValueError):
            S.commit_derived(self.db, s.series_key, ev, bad, 1)
        self.assertEqual(self.db.query('SELECT COUNT(*) FROM event_log')[0][0], 0)
        cur = self.db.commit_derived(s.series_key, ev, items, 1)
        self.assertEqual(S.commit_derived(self.db, s.series_key, ev, items, 1), cur)
        self.assertEqual(self.db.query('SELECT COUNT(*) FROM notification_outbox')[0][0], 1)
        with self.assertRaises(ValueError):
            S.commit_derived(self.db, s.series_key, [], [], 0)
        self.assertEqual(S.offsets(self.db, s.series_key)['processed_cursor'], 1)


CHILD = r"""
import json, os, sys
sys.path.insert(0, sys.argv[1])
from market_gateway.db import sqlite_store as S
db_path, data, point = sys.argv[2], sys.argv[3], sys.argv[4]
S.set_fault_hook(lambda p: os._exit(1) if p == point else None)
db = S.open_db(db_path)
store = S.SqliteSeriesStore(db, data, 'binance', 'BTCUSDT', 'M1')
recs = json.loads(sys.argv[5])
store.append(recs)
if point == 'between':
    os._exit(1)
ev = [{'event_id': f"{store.series_key}|{r['open_ms']}|r1", 'series_key': store.series_key,
       'type': 'candle.closed', 'payload': r} for r in recs]
out = [{'destination': 'd', 'event_id': e['event_id'], 'revision': 1, 'payload': {}} for e in ev]
S.commit_derived(db, store.series_key, ev, out, max(r['open_ms'] for r in recs))
os._exit(0)
"""


class CrashTests(Base):
    def child(self, point, recs):
        return subprocess.run([sys.executable, '-c', CHILD, str(ROOT), str(self.path), str(self.tmp / 'data'), point,
                               json.dumps(recs)], timeout=30).returncode

    def state(self):
        db = self.open()
        self.assertEqual(db.integrity_check(), 'ok')
        key = S.storage_key('binance', 'BTCUSDT', 'M1')
        revs = db.query('SELECT open_ms, revision FROM candle_revisions ORDER BY 1, 2')
        return (revs, S.offsets(db, key), db.query('SELECT COUNT(*) FROM event_log')[0][0],
                db.query('SELECT COUNT(*) FROM notification_outbox')[0][0])

    def test_process_death_at_each_point(self):
        base = [row(0)]
        self.store().append(base)
        recs = [row(1), row(1440)]
        new = [(T0, 1), (T0 + M1, 1), (T0 + 1440 * M1, 1)]
        cases = [('candles.before_commit', [(T0, 1)], T0, 0),
                 ('candles.after_commit', new, T0 + 1440 * M1, 0),
                 ('between', new, T0 + 1440 * M1, 0),
                 ('derived.before_commit', new, T0 + 1440 * M1, 0),
                 ('derived.after_commit', new, T0 + 1440 * M1, 2)]
        for point, revs, through, events in cases:
            with self.subTest(point=point):
                self.assertEqual(self.child(point, recs), 1)
                got_revs, off, n_ev, n_out = self.state()
                self.assertEqual(got_revs, revs)
                self.assertEqual(off['through_open_ms'], through)
                self.assertEqual((n_ev, n_out), (events, events))
                self.assertEqual(off['processed_cursor'], T0 + 1440 * M1 if events else None)
                # recovery: replay the same input with no fault -> complete, no duplicates
                self.assertEqual(self.child('none', recs), 0)
                got_revs, off, n_ev, n_out = self.state()
                self.assertEqual((got_revs, n_ev, n_out, off['processed_cursor']), (new, 2, 2, T0 + 1440 * M1))
                # reset to the pre-crash base for the next point
                self.reset(base)

    def reset(self, base):
        db = self.open()
        with db.transaction() as c:
            for t in ('notification_outbox', 'event_log', 'candle_revisions', 'ingestion_offsets'):
                c.execute(f'DELETE FROM {t}')
        self.store(db).append(base)


class FailureTests(Base):
    def test_locked_db_busy_timeout_then_clear_error(self):
        s = self.store(self.open(busy_timeout_ms=200))
        s.append([row(0)])
        other = sqlite3.connect(self.path, isolation_level=None)
        other.execute('BEGIN IMMEDIATE')
        t = time.perf_counter()
        with self.assertRaises(S.DatabaseBusy) as cm:
            s.append([row(1)])
        self.assertGreaterEqual(time.perf_counter() - t, 0.15)
        self.assertIn('locked', str(cm.exception))
        self.assertIsInstance(cm.exception, OSError)
        other.execute('ROLLBACK')
        other.close()
        self.assertEqual(s.append([row(1)])[0]['revision'], 1)
        self.assertEqual(self.db.integrity_check(), 'ok')
        self.assertEqual(len(self.store(self.open()).load()), 2)

    def test_injected_io_error_and_real_disk_full(self):
        s = self.store()
        s.append([row(0)])

        def hook(p):
            if p == 'candles.before_commit':
                raise sqlite3.OperationalError('disk I/O error')
        S.set_fault_hook(hook)
        try:
            with self.assertRaises(S.StorageError):
                s.append([row(1)])
        finally:
            S.set_fault_hook(None)
        self.assertEqual(len(s.load()), 1)
        # real SQLITE_FULL through a page quota on this connection
        pages = self.db.query('PRAGMA page_count')[0][0]
        self.db.conn.execute(f'PRAGMA max_page_count = {pages + 2}')
        with self.assertRaises(S.StorageError) as cm:
            s.append([row(i) for i in range(2, 5000)])
        self.assertIn('full', str(cm.exception))
        self.db.conn.execute('PRAGMA max_page_count = 1073741823')
        reopened = self.open()
        self.assertEqual(reopened.integrity_check(), 'ok')
        self.assertEqual(len(self.store(reopened).load()), 1)
        self.assertEqual(len(s.append([row(1)])), 1)


class MigrationToolTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.data = self.tmp / 'market_data'
        a = SeriesStore(self.data, 'binance', 'BTCUSDT', 'M1')
        a.append([row(0), row(1, volume=3.25), row(1440)])
        a.append([row(1, close=101.5, volume=3.25)])  # corrected revision 2
        a.write_meta({'series_key': 'k', 'lineage_id': 'L'})
        b = SeriesStore(self.data, 'bybit', 'ETHUSDT', 'H1')
        b.append([dict(row(0), open_ms=T0, open=0.1 + 0.2, high=1e5, low=5e-324, close=3.3, volume=0.0)])
        self.db = self.tmp / 'msas.sqlite3'

    def run_tool(self, *extra):
        report = self.tmp / 'report.json'
        code = MIG.main(['--data-dir', str(self.data), '--db', str(self.db), '--report', str(report), *extra])
        return code, json.loads(report.read_text())

    def test_dry_run_apply_verify_and_altered_csv_fails(self):
        before = {p: p.read_bytes() for p in self.data.rglob('*') if p.is_file()}
        code, rep = self.run_tool()
        self.assertEqual((code, rep['verdict']), (0, 'DRY_RUN_OK'))
        self.assertFalse(self.db.exists())
        code, rep = self.run_tool('--apply')
        self.assertEqual((code, rep['verdict']), (0, 'PASS'), rep)
        self.assertEqual(len(rep['series']), 2)
        self.assertTrue(all(s['status'] == 'PASS' and s['copied'] for s in rep['series']))
        self.assertEqual(rep['series'][0]['db_rows'], 4)
        after = {p: p.read_bytes() for p in self.data.rglob('*') if p.is_file()}
        self.assertEqual(before, after)  # CSV tree untouched (copy only)
        code, rep = self.run_tool('--apply')
        self.assertEqual((code, rep['verdict']), (2, 'REFUSED'))
        code, rep = self.run_tool('--apply', '--resume')
        self.assertEqual((code, rep['verdict']), (0, 'PASS'))
        code, rep = self.run_tool()  # read-only verification of the existing DB
        self.assertEqual((code, rep['verdict']), (0, 'PASS'))
        db = S.open_db(self.db)
        self.addCleanup(db.close)
        st = S.SqliteSeriesStore(db, self.data, 'binance', 'BTCUSDT', 'M1')
        self.assertEqual(st.load(), SeriesStore(self.data, 'binance', 'BTCUSDT', 'M1').load())
        db.close()
        days = sorted((self.data / 'live' / 'binance' / 'BTCUSDT' / 'M1').glob('2*.csv'))
        targets = [p for p in days if ',101.5,' in p.read_text(encoding='utf-8')]
        self.assertEqual(len(targets), 1, 'fixture must contain the corrected candle')
        day = targets[0]
        original = day.read_bytes()
        self.assertEqual(original.count(b',101.5,'), 1)
        altered = original.replace(b',101.5,', b',101.25,', 1)
        self.assertNotEqual(original, altered)
        day.write_bytes(altered)
        code, rep = self.run_tool()
        self.assertEqual((code, rep['verdict']), (1, 'FAIL'))
        bad = [s for s in rep['series'] if s['status'] == 'FAIL']
        self.assertEqual(len(bad), 1)
        self.assertFalse(bad[0]['checks']['exact_ohlcv'])
        self.assertTrue(bad[0]['checks']['revision_set'])

    def _verified_db(self):
        self.assertEqual(self.run_tool('--apply')[0], 0)

    def test_whole_series_missing_from_db_fails(self):
        self._verified_db()
        key = S.storage_key('bybit', 'ETHUSDT', 'H1')
        con = sqlite3.connect(self.db)
        with con:
            con.execute('DELETE FROM candle_revisions WHERE series_key = ?', (key,))
        con.close()
        code, rep = self.run_tool()
        self.assertEqual((code, rep['verdict']), (1, 'FAIL'))
        bad = [s for s in rep['series'] if s['status'] == 'FAIL']
        self.assertEqual([s['series_key'] for s in bad], [key])

    def test_whole_series_extra_in_db_fails(self):
        self._verified_db()
        shutil.rmtree(self.data / 'live' / 'bybit')  # CSV side loses a whole series the DB still holds
        code, rep = self.run_tool()
        self.assertEqual((code, rep['verdict']), (1, 'FAIL'))
        bad = [s for s in rep['series'] if s['status'] == 'FAIL']
        self.assertEqual([s['series_key'] for s in bad], [S.storage_key('bybit', 'ETHUSDT', 'H1')])
        self.assertIn('absent from CSV', bad[0]['error'])


if __name__ == '__main__':
    unittest.main()
