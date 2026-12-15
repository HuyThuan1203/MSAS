"""G4 (I11, I12): durable derived-event replay from explicit committed offsets, crash-injected at every
commit boundary. Stdlib only, offline, synthetic candles, deterministic."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from market_gateway.db import Derived, signal_event  # noqa: E402
from market_gateway.db import sqlite_store as S  # noqa: E402

M1 = 60_000
T0 = 1_795_000_000_000 - 1_795_000_000_000 % 86_400_000
PROVIDER, SYMBOL, TF = 'binance', 'BTCUSDT', 'M1'
KEY = S.storage_key(PROVIDER, SYMBOL, TF)


def row(i, close=101., volume=None):
    return dict(open_ms=T0 + i * M1, open=100., high=102., low=99., close=close, volume=volume)


def handler(rev):
    """Deterministic derived output of one revision: its candle event, plus a retraction of the previous
    revision's signal for a correction. Ids depend only on the revision (replay-idempotent)."""
    base = f"{KEY}|{rev['open_ms']}|r{rev['revision']}"
    ev = [{'event_id': base, 'series_key': KEY, 'type': 'candle.closed' if rev['revision'] == 1 else 'candle.corrected',
           'payload': {'candle': {k: rev[k] for k in ('open_ms', 'revision', 'close')}}}]
    if rev['prior']:
        ev.append({'event_id': f'retract|{base}', 'series_key': KEY, 'type': 'derived.signal',
                   'payload': {'status': 'retract', 'supersedes': f"{KEY}|{rev['open_ms']}|r{rev['revision'] - 1}"}})
    return ev, []


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.path = self.tmp / 'msas.sqlite3'
        self.db = self.open()

    def open(self):
        db = S.open_db(self.path)
        self.addCleanup(db.close)
        return db

    def store(self, db=None):
        return S.SqliteSeriesStore(db or self.db, self.tmp / 'data', PROVIDER, SYMBOL, TF)

    def events(self, db=None):
        return [(e['event_id'], e['type']) for e in S.EventLog(db or self.db).read_after(0, limit=100000)]


class LedgerTests(Base):
    def test_upgrade_from_schema_0001_baselines_existing_series_and_keeps_every_revision(self):
        old = self.tmp / 'old'
        old.mkdir()
        (old / '0001_init.sql').write_bytes((S.MIGRATIONS_DIR / '0001_init.sql').read_bytes())
        path = self.tmp / 'v1.sqlite3'
        db1 = S.open_db(path, migrations_dir=old)
        st = S.SqliteSeriesStore(db1, self.tmp / 'data', PROVIDER, SYMBOL, TF)
        st.append([row(0), row(1)])
        st.append([row(1, close=101.5)])           # revision 2
        st.write_meta({'series_key': 'k', 'lineage_id': 'L'})
        db1.conn.execute('INSERT INTO engine_checkpoints VALUES (?,?,?,?,?,?)', (KEY, 'v6.0', T0, 'h', '{}', 1))
        before = db1.query('SELECT * FROM candle_revisions ORDER BY 1,2,3')
        db1.close()
        db2 = S.open_db(path)                      # full migration set: applies 0002 only
        self.addCleanup(db2.close)
        self.assertEqual(db2.applied, [2])
        self.assertEqual(db2.query('SELECT * FROM candle_revisions ORDER BY 1,2,3'), before)
        d = Derived(db2)
        self.assertEqual((d.processed_seq(KEY), d.head_seq(KEY), d.pending(KEY)), (3, 3, []))
        self.assertEqual(db2.query('SELECT attach_mode FROM derived_offsets')[0][0], 'legacy_baseline')
        legacy = S.Checkpoints(db2).restore(KEY, 'v6.0', '')       # a 0001 checkpoint is never trusted
        self.assertEqual((legacy['mode'], legacy['reason']), ('cold', 'unvalidated_format'))
        S.SqliteSeriesStore(db2, self.tmp / 'data', PROVIDER, SYMBOL, TF).append([row(2)])
        self.assertEqual([p['revision'] for p in d.pending(KEY)], [1])
        self.assertEqual(db2.integrity_check(), 'ok')

    def test_ledger_numbers_every_revision_in_commit_order_and_follows_deletes(self):
        s = self.store()
        s.append([row(0), row(1)])
        s.append([row(0, close=101.25)])
        s.append([row(0, close=101.5), row(2)])
        d = Derived(self.db)
        self.assertEqual(d.attach(KEY, 'replay_all'), 0)
        got = [(p['seq'], p['open_ms'] - T0, p['revision']) for p in d.pending(KEY)]
        self.assertEqual(got, [(1, 0, 1), (2, M1, 1), (3, 0, 2), (4, 0, 3), (5, 2 * M1, 1)])
        self.assertEqual(d.seq_of(KEY, T0, 3), 4)
        self.assertIsNone(d.seq_of(KEY, T0, 9))
        self.assertEqual([p['prior']['close'] for p in d.pending(KEY) if p['prior']], [101., 101.25])
        self.assertEqual([c['revision'] for c in d.state_at(KEY, 3)], [2, 1])     # as of seq 3: candle 0 at r2
        self.assertEqual([c['revision'] for c in d.state_at(KEY, 2)], [1, 1])
        self.assertEqual(self.db.query('SELECT COUNT(*) FROM revision_ledger')[0][0], 5)

    def test_unattached_series_is_an_explicit_error_never_silent(self):
        self.store().append([row(0)])
        d = Derived(self.db)
        with self.assertRaises(LookupError):
            d.pending(KEY)
        with self.assertRaises(LookupError):
            S.commit_derived(self.db, KEY, [], [], None, handled_seqs=[1])
        d.attach(KEY, 'baseline')
        self.assertEqual(d.pending(KEY), [])
        with self.assertRaises(ValueError):
            d.attach(KEY, 'nope')

    def test_attach_registers_a_new_series_and_is_idempotent(self):
        d = Derived(self.db)
        self.assertEqual(d.attach(KEY, 'replay_all'), 0)
        s = self.store()
        s.append([row(0)])
        self.assertEqual(d.attach(KEY, 'baseline'), 0)        # existing attachment untouched
        self.assertEqual(len(d.pending(KEY)), 1)

    def test_commit_advances_only_the_contiguous_handled_prefix(self):
        s = self.store()
        s.append([row(i) for i in range(5)])
        d = Derived(self.db)
        d.attach(KEY, 'replay_all')
        d.commit(KEY, [], [], [1, 2, 4, 5])                      # 3 not handled: 4 and 5 stay pending
        self.assertEqual((d.processed_seq(KEY), [p['seq'] for p in d.pending(KEY)]), (2, [3, 4, 5]))
        d.commit(KEY, [], [], [4])
        self.assertEqual(d.processed_seq(KEY), 2)
        d.commit(KEY, [], [], [3, 99])                           # stale/unknown seq ignored; 4 handled earlier is not remembered
        self.assertEqual(d.processed_seq(KEY), 3)
        d.commit(KEY, [], [], [4, 5])
        self.assertEqual((d.processed_seq(KEY), d.lag(KEY)['pending']), (5, 0))

    def test_retention_never_deletes_pending_revisions_or_the_newest_candle(self):
        s = self.store()
        s.append([row(i) for i in range(6)])
        d = Derived(self.db)
        d.attach(KEY, 'baseline')
        s.append([row(2, close=101.5)])                          # candle 2 has a pending revision 2
        self.assertEqual(s.forget(T0 + 4 * M1), 3)               # candles 0,1,3 go (r1 each); 2 kept with BOTH revisions
        self.assertEqual([c['open_ms'] - T0 for c in s.load()], [2 * M1, 4 * M1, 5 * M1])
        self.assertEqual(self.db.query('SELECT revision FROM candle_revisions WHERE open_ms = ? ORDER BY 1', (T0 + 2 * M1,)),
                         [(1,), (2,)])
        d.replay(KEY, handler)
        self.assertEqual(s.forget(T0 + 4 * M1), 2)               # now processed: candle 2 (r1, r2) goes
        self.assertEqual(s.forget(T0 + 99 * M1), 1)              # clamped to the newest candle, which stays
        self.assertEqual([c['open_ms'] - T0 for c in s.load()], [5 * M1])
        self.assertTrue(s.truncated)
        self.assertEqual(self.db.query('SELECT COUNT(*) FROM revision_ledger')[0][0], 1)


class ReplayTests(Base):
    def test_retraction_survives_a_crash_between_candle_commit_and_derived_commit(self):          # I11
        s = self.store()
        d = Derived(self.db)
        d.attach(KEY, 'replay_all')
        s.append([row(0), row(1)])
        d.replay(KEY, handler)
        s.append([row(0, close=101.5)])                          # correction durable ... process dies here
        self.db.close()
        db2 = self.open()
        d2 = Derived(db2)
        plan = d2.replay_plan(KEY)
        self.assertEqual([c['close'] for c in plan['base']], [101., 101.])      # the state the consumer had committed
        self.assertEqual([(p['revision'], p['prior']['close']) for p in plan['pending']], [(2, 101.)])
        d2.replay(KEY, handler)
        self.assertIn((f'retract|{KEY}|{T0}|r2', 'derived.signal'), self.events(db2))
        self.assertEqual(d2.lag(KEY)['pending'], 0)

    def test_empty_event_log_replays_everything_from_the_offset_not_the_first_logged_row(self):    # I12
        s = self.store()
        d = Derived(self.db)
        d.attach(KEY, 'replay_all')
        s.append([row(i) for i in range(4)])
        s.append([row(1, close=101.25)])
        s.append([row(1, close=101.5)])                          # candle 1 superseded twice
        self.assertEqual(S.EventLog(self.db).high_watermark(), 0)
        self.assertIsNone(S.EventLog(self.db).first_open_ms(KEY))          # the old recovery anchor does not exist
        self.assertEqual(len(d.pending(KEY)), 6)
        first = d.replay(KEY, handler, chunk=4)
        self.assertEqual(first, {'revisions': 6, 'events': 8, 'processed_seq': 6})
        ev = self.events()
        self.assertEqual((len(ev), len(set(ev))), (8, 8))
        self.assertEqual([e[0].rsplit('|', 1)[1] for e in ev if e[0].startswith(KEY) and f'|{T0 + M1}|' in e[0]], ['r1', 'r2', 'r3'])
        db2 = self.open()                                        # repeated restarts: exact idempotency
        for _ in range(3):
            self.assertEqual(Derived(db2).replay(KEY, handler), {'revisions': 0, 'events': 0, 'processed_seq': 6})
            self.assertEqual(self.events(db2), ev)
        cur = [e['cursor'] for e in S.EventLog(db2).read_after(0)]
        self.assertEqual(cur, sorted(set(cur)))

    def test_failed_event_log_writes_leave_the_revisions_pending_then_converge(self):            # I12 first-write failure
        s = self.store()
        d = Derived(self.db)
        d.attach(KEY, 'replay_all')
        s.append([row(0), row(1), row(2)])

        def boom(p):
            if p == 'derived.before_commit':
                raise sqlite3.OperationalError('disk I/O error')
        S.set_fault_hook(boom)
        try:
            with self.assertRaises(S.StorageError):
                d.replay(KEY, handler)
        finally:
            S.set_fault_hook(None)
        self.assertEqual((d.processed_seq(KEY), self.events()), (0, []))
        self.assertEqual(d.lag(KEY)['pending'], 3)
        self.assertEqual(d.replay(KEY, handler)['revisions'], 3)

    def test_real_disk_full_during_derived_commit_loses_nothing(self):
        s = self.store()
        d = Derived(self.db)
        d.attach(KEY, 'replay_all')
        s.append([row(i) for i in range(50)])
        pages = self.db.query('PRAGMA page_count')[0][0]
        self.db.conn.execute(f'PRAGMA max_page_count = {pages}')                 # no growth possible
        big = lambda rev: ([{'event_id': f"{KEY}|{rev['open_ms']}|r1", 'series_key': KEY, 'type': 'candle.closed',
                             'payload': {'pad': 'x' * 4000}}], [])
        with self.assertRaises(S.StorageError) as cm:
            d.replay(KEY, big, chunk=50)
        self.assertIn('full', str(cm.exception))
        self.db.conn.execute('PRAGMA max_page_count = 1073741823')
        self.assertEqual((d.processed_seq(KEY), self.db.query('SELECT COUNT(*) FROM event_log')[0][0]), (0, 0))
        self.assertEqual(self.db.integrity_check(), 'ok')
        self.assertEqual(d.replay(KEY, big, chunk=50)['revisions'], 50)

    def test_handler_error_keeps_earlier_chunks_and_resumes_after_them(self):
        s = self.store()
        d = Derived(self.db)
        d.attach(KEY, 'replay_all')
        s.append([row(i) for i in range(7)])
        calls = []

        def flaky(rev):
            calls.append(rev['seq'])
            if rev['seq'] == 5:
                raise RuntimeError('engine down')
            return handler(rev)
        with self.assertRaises(RuntimeError):
            d.replay(KEY, flaky, chunk=3)
        self.assertEqual(d.processed_seq(KEY), 3)                 # chunk 1 durable, chunk 2 rolled back as a whole
        self.assertEqual(len(self.events()), 3)
        calls.clear()
        d.replay(KEY, handler, chunk=3)
        self.assertEqual((d.processed_seq(KEY), len(self.events())), (7, 7))

    def test_signal_event_ids_are_the_record_ids_so_replays_add_nothing(self):
        s = self.store()
        s.append([row(0)])
        d = Derived(self.db)
        d.attach(KEY, 'replay_all')
        rec = {'id': 'n_abc', 'status': 'retract', 'supersedes': 'n_old'}
        for _ in range(2):
            d.commit(KEY, [signal_event(KEY, rec, 1)], [], [1])
        self.assertEqual(self.events(), [('sig|n_abc', 'derived.signal')])
        self.assertEqual(S.EventLog(self.db).read_after(0)[0]['payload']['record'], rec)

    def test_lag_reports_backlog_and_age(self):
        s = self.store()
        d = Derived(self.db)
        d.attach(KEY, 'replay_all')
        s.append([row(0), row(1)])
        lag = d.lag(KEY)
        self.assertEqual((lag['pending'], lag['processed_seq'], lag['head_seq']), (2, 0, 2))
        self.assertGreaterEqual(lag['oldest_pending_age_ms'], 0)
        d.replay(KEY, handler)
        self.assertEqual((d.lag(KEY)['pending'], d.lag(KEY)['oldest_pending_age_ms']), (0, None))


SCENARIO = r"""
import json, os, sys
sys.path.insert(0, sys.argv[1])
from market_gateway.db import Derived, Checkpoints, LocalState, EventLog
from market_gateway.db import sqlite_store as S
db_path, data, kill_at, out = sys.argv[2], sys.argv[3], int(sys.argv[4]), sys.argv[5]
M1 = 60000
T0 = 1795000000000 - 1795000000000 % 86400000
n = [0]
def hook(point):
    if point.endswith('_commit'):
        n[0] += 1
        if n[0] == kill_at:
            os._exit(1)
S.set_fault_hook(hook)
def row(i, close=101.0):
    return dict(open_ms=T0 + i * M1, open=100.0, high=102.0, low=99.0, close=close, volume=None)
db = S.open_db(db_path)
store = S.SqliteSeriesStore(db, data, 'binance', 'BTCUSDT', 'M1')
key = store.series_key
d = Derived(db)
d.attach(key, 'replay_all')
def handler(rev):
    base = f"{key}|{rev['open_ms']}|r{rev['revision']}"
    ev = [{'event_id': base, 'series_key': key, 'type': 'candle.closed' if rev['revision'] == 1 else 'candle.corrected',
           'payload': {'candle': {k: rev[k] for k in ('open_ms', 'revision', 'close')}}}]
    if rev['prior']:
        ev.append({'event_id': 'retract|' + base, 'series_key': key, 'type': 'derived.signal',
                   'payload': {'status': 'retract', 'supersedes': f"{key}|{rev['open_ms']}|r{rev['revision'] - 1}"}})
    return ev, []
steps = [[row(0), row(1), row(2)], [row(1, 101.25)], [row(3)], [row(1, 101.5), row(4)]]
cp = Checkpoints(db)
# Retention is the last phase: once it committed (series truncated) the data phases are over and must not re-feed
# expired candles, exactly like a real restart that does not re-download what retention removed.
if not db.query('SELECT truncated FROM series WHERE series_key = ?', (key,))[0][0]:
    for batch in steps:
        # a restarted feed delivers the CURRENT venue state: a batch whose values were already stored is not re-sent
        if not all(db.query('SELECT 1 FROM candle_revisions WHERE series_key = ? AND open_ms = ? AND close = ?',
                            (key, r['open_ms'], r['close'])) for r in batch):
            store.append(batch)
        d.replay(key, handler, chunk=2)
    EventLog(db).append([{'event_id': 'live|probe', 'series_key': key, 'type': 'feed.note', 'payload': {'k': 1}}])
    cp.save(key, 'vX', 'L1', {'n': 5})
    store.write_meta({'series_key': 'k', 'lineage_id': 'L1'})
    LocalState(db).set_setting('prefs.v1', {'v': 1, 'layers': {'fvg': True}})
store.forget(T0 + 2 * M1)
n_total = n[0]
state = {
    'revisions': db.query('SELECT open_ms, revision, close FROM candle_revisions ORDER BY 1,2'),
    'events': sorted(r[0] for r in db.query('SELECT event_id FROM event_log')),
    'processed': d.processed_seq(key), 'head': d.head_seq(key), 'pending': d.lag(key)['pending'],
    'checkpoints': db.query('SELECT COUNT(*) FROM engine_checkpoints')[0][0], 'truncated': store.truncated,
    'settings': LocalState(db).settings(), 'integrity': db.integrity_check(), 'boundaries': n_total,
}
open(out, 'w').write(json.dumps(state))
os._exit(0)
"""


class CrashInjectionTests(Base):
    """Kill the process (os._exit) at EVERY commit boundary (each before_commit and after_commit hook of every
    transaction: migrations, attach, candles, derived, checkpoint, meta, settings, retention), restart the same
    workload with no fault, and require the converged state of an uninterrupted run."""

    def run_child(self, db, kill_at, out):
        return subprocess.run([sys.executable, '-c', SCENARIO, str(ROOT), str(db), str(self.tmp / 'data'), str(kill_at),
                               str(out)], timeout=60).returncode

    def test_every_commit_boundary_converges_to_the_uninterrupted_state(self):
        ref_out = self.tmp / 'ref.json'
        self.assertEqual(self.run_child(self.tmp / 'ref.sqlite3', 0, ref_out), 0)
        ref = json.loads(ref_out.read_text())
        boundaries = ref.pop('boundaries')
        self.assertGreaterEqual(boundaries, 30)
        self.assertEqual((ref['pending'], ref['processed'], ref['head'], ref['integrity']), (0, ref['head'], ref['head'], 'ok'))
        self.assertTrue(any(e.startswith('retract|') for e in ref['events']))
        self.assertEqual([r[1] for r in ref['revisions'] if r[0] == T0 + M1], [])   # candle 1 expired by retention
        def drill(k):
            db, out = self.tmp / f'c{k}.sqlite3', self.tmp / f'c{k}.json'
            died = self.run_child(db, k, out)
            existed = out.exists()
            check = sqlite3.connect(db)
            integrity = check.execute('PRAGMA integrity_check').fetchone()[0]
            check.close()
            resumed = self.run_child(db, 0, out)
            got = json.loads(out.read_text()) if resumed == 0 else None
            return k, died, existed, integrity, resumed, got

        with ThreadPoolExecutor(max_workers=6) as pool:        # independent databases: run the drills in parallel
            results = list(pool.map(drill, range(1, boundaries + 1)))
        for k, died, existed, integrity, resumed, got in results:
            with self.subTest(boundary=k):
                self.assertEqual((died, existed, integrity, resumed), (1, False, 'ok', 0))
                got.pop('boundaries')
                self.assertEqual(got, ref)
        self.assertEqual(len(results), boundaries)


if __name__ == '__main__':
    unittest.main()
