"""G4 (I14): CSV stays authoritative; copy-only migration, shadow soak, retention, backup/restore drill,
reverse export (reversible cutover). All on temp copies of synthetic data; no network."""
from __future__ import annotations

import hashlib
import json
import random
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))

from market_gateway import config as C  # noqa: E402
from market_gateway.db import ShadowSeriesStore, SqliteSeriesStore, runtime_advisory  # noqa: E402
from market_gateway.db import sqlite_store as S  # noqa: E402
from market_gateway.store import SeriesStore, cleanup  # noqa: E402
import v7_migrate_csv_to_sqlite as MIG  # noqa: E402

BACKUP = ROOT / 'ops' / 'sqlite_backup.py'
M1 = 60_000
DAY = 86_400_000
T0 = 1_795_000_000_000 - 1_795_000_000_000 % DAY


def candle(i, d=0.5, volume='auto'):
    """Valid synthetic M1 candle; ``d`` (-1.25..1.5) is where it closes relative to its open."""
    p = 100.0 + (i % 97) * 0.125
    return {'open_ms': T0 + i * M1, 'open': p, 'high': p + 1.5, 'low': p - 1.25, 'close': p + d,
            'volume': (None if i % 11 == 0 else 12.5 + i) if volume == 'auto' else volume}


def tree_bytes(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob('*')) if p.is_file()}


def make_tree(root: Path, days=3) -> None:
    """A V6 tree built by the real CSV store: several UTC days, corrections (revisions 2 and 3), null volume."""
    a = SeriesStore(root, 'binance', 'BTCUSDT', 'M1')
    a.append([candle(i) for i in range(days * 1440 // 2)])
    a.append([candle(5, d=0.75), candle(1500, d=1.0)])
    a.append([candle(5, d=1.25)])
    a.write_meta({'series_key': 'binance|x|spot|BTCUSDT|last|M1|24x7', 'lineage_id': 'L1'})
    b = SeriesStore(root, 'bybit', 'ETHUSDT', 'H1')
    b.append([dict(candle(0), open=0.1 + 0.2, high=1e5, low=5e-324, close=3.3, volume=0.0), candle(1, volume=None)])
    c = SeriesStore(root, 'binance', 'ETHUSDT', 'M5')
    c.append([candle(0)])
    c.write_meta({'lineage_id': 'L3'})


class Tmp(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)


class MigrationEvidence(Tmp):
    def setUp(self):
        super().setUp()
        self.data = self.tmp / 'market_data'
        make_tree(self.data)
        self.db = self.tmp / 'msas.sqlite3'

    def run_tool(self, *extra, db=None):
        report = self.tmp / 'report.json'
        code = MIG.main(['--data-dir', str(self.data), '--db', str(db or self.db), '--report', str(report), *extra])
        return code, json.loads(report.read_text())

    def test_source_bytes_unchanged_through_apply_resume_verify_and_shadow_reads(self):
        before = tree_bytes(self.data)
        self.assertGreater(len(before), 5)
        self.assertEqual(self.run_tool('--apply')[0], 0)
        self.assertEqual(self.run_tool('--apply', '--resume')[0], 0)
        self.assertEqual(self.run_tool()[0], 0)
        self.assertEqual(self.run_tool(db=self.tmp / 'dry.sqlite3')[1]['verdict'], 'DRY_RUN_OK')
        self.assertEqual(tree_bytes(self.data), before)               # same files, same bytes (no legacy/ or .tmp added)

    def test_complete_series_revision_and_hash_parity_with_superseded_revisions_and_null_volume(self):
        code, rep = self.run_tool('--apply')
        self.assertEqual((code, rep['verdict']), (0, 'PASS'), rep)
        self.assertEqual(rep['integrity_check'], 'ok')
        self.assertEqual({s['series'] for s in rep['series']}, {'binance/BTCUSDT/M1', 'bybit/ETHUSDT/H1', 'binance/ETHUSDT/M5'})
        by = {s['series']: s for s in rep['series']}
        self.assertTrue(all(s['status'] == 'PASS' and all(s['checks'].values()) and s['csv_sha256'] == s['db_sha256']
                            for s in rep['series']))
        db = S.open_db(self.db)
        self.addCleanup(db.close)
        key = S.storage_key('binance', 'BTCUSDT', 'M1')
        self.assertEqual(db.query('SELECT revision FROM candle_revisions WHERE series_key = ? AND open_ms = ? ORDER BY 1',
                                  (key, T0 + 5 * M1)), [(1,), (2,), (3,)])              # superseded revisions kept
        self.assertEqual(by['binance/BTCUSDT/M1']['db_rows'], 1440 * 3 // 2 + 3)
        self.assertEqual(db.query('SELECT volume FROM candle_revisions WHERE series_key = ? AND open_ms = ?',
                                  (key, T0)), [(None,)])                                # null volume stays null, never 0
        self.assertEqual(db.query('SELECT volume FROM candle_revisions WHERE series_key LIKE ? AND open_ms = ?',
                                  ('bybit%', T0)), [(0.0,)])
        self.assertEqual(db.query('SELECT COUNT(*) FROM derived_offsets')[0][0], 3)      # migrated series are attached
        self.assertEqual(db.query('SELECT COUNT(*) FROM revision_ledger')[0][0],
                         db.query('SELECT COUNT(*) FROM candle_revisions')[0][0])
        for prov, sym, tf in (('binance', 'BTCUSDT', 'M1'), ('bybit', 'ETHUSDT', 'H1'), ('binance', 'ETHUSDT', 'M5')):
            self.assertEqual(SqliteSeriesStore(db, self.data, prov, sym, tf).load(), SeriesStore(self.data, prov, sym, tf).load())

    def test_interrupted_migration_resumes_to_a_verified_copy(self):
        child = ("import os, sys\nsys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[1] + '/scripts')\n"
                 "from market_gateway.db import sqlite_store as S\nimport v7_migrate_csv_to_sqlite as M\n"
                 "n = [0]\ndef hook(p):\n    if p == sys.argv[5]:\n        n[0] += 1\n        if n[0] == 2:\n            os._exit(3)\n"
                 "S.set_fault_hook(hook)\nsys.exit(M.main(['--data-dir', sys.argv[2], '--db', sys.argv[3], '--report', sys.argv[4],"
                 " '--apply']))\n")
        before = tree_bytes(self.data)
        for point in ('migrate.before_commit', 'migrate.after_commit'):
            with self.subTest(point=point):
                db = self.tmp / f'{point}.sqlite3'
                r = subprocess.run([sys.executable, '-c', child, str(ROOT), str(self.data), str(db),
                                    str(self.tmp / 'r.json'), point], timeout=60)
                self.assertEqual(r.returncode, 3)
                con = sqlite3.connect(db)
                self.assertEqual(con.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
                copied = con.execute('SELECT COUNT(DISTINCT series_key) FROM candle_revisions').fetchone()[0]
                con.close()
                self.assertEqual(copied, 1 if point.endswith('before_commit') else 2)    # whole series or none
                code, rep = self.run_tool('--apply', '--resume', db=db)
                self.assertEqual((code, rep['verdict']), (0, 'PASS'), rep)
                self.assertEqual(self.run_tool(db=db)[1]['verdict'], 'PASS')
        self.assertEqual(tree_bytes(self.data), before)

    def test_disk_full_during_migration_fails_the_series_cleanly_and_resume_completes(self):
        real = S.open_db

        def limited(path, *a, **k):
            db = real(path, *a, **k)
            db.conn.execute(f"PRAGMA max_page_count = {db.query('PRAGMA page_count')[0][0] + 6}")
            return db
        before = tree_bytes(self.data)
        with patch.object(S, 'open_db', limited):
            code, rep = self.run_tool('--apply')
        self.assertEqual((code, rep['verdict']), (1, 'FAIL'))
        self.assertTrue(any('full' in s.get('error', '') for s in rep['series']), rep['series'])
        self.assertEqual(rep['integrity_check'], 'ok')
        self.assertEqual(tree_bytes(self.data), before)
        code, rep = self.run_tool('--apply', '--resume')
        self.assertEqual((code, rep['verdict']), (0, 'PASS'), rep)

    def test_default_backend_is_csv_and_nothing_cuts_over_automatically(self):
        cfg = C.load(self.tmp / 'none.json', {'storage': {'data_dir': str(self.data)}}, env={})
        self.assertEqual(cfg['storage']['backend'], 'csv')
        from market_gateway.manager import LiveManager
        mgr = LiveManager(cfg, start_threads=False)
        self.assertIsNone(mgr.db)                                    # no database is even opened
        self.assertFalse((self.data / 'msas.sqlite3').exists())
        self.run_tool('--apply')                                      # a migrated DB beside the CSV changes nothing
        self.assertEqual(LiveManager(cfg, start_threads=False).backend, 'csv')


class ShadowSoak(Tmp):
    def test_shadow_soak_zero_mismatches_zero_errors_across_restarts_and_corrections(self):
        rng = random.Random(20261216)
        data = self.tmp / 'd'
        db = S.open_db(self.tmp / 's.sqlite3')
        self.addCleanup(db.close)

        def shadow():
            return ShadowSeriesStore(SeriesStore(data, 'binance', 'BTCUSDT', 'M1'),
                                     SqliteSeriesStore(db, data, 'binance', 'BTCUSDT', 'M1'), compare_loads=True)
        st = shadow()
        nxt, checks = 0, 0
        for step in range(400):
            batch = []
            if nxt and rng.random() < 0.25:                         # correction of an older candle (new revision)
                i = rng.randrange(max(0, nxt - 300), nxt)
                batch.append(candle(i, d=-1.25 + rng.randrange(0, 44) * 0.0625))
            for _ in range(rng.choice((1, 1, 2, 8, 30))):
                batch.append(candle(nxt, volume=None if rng.random() < .1 else rng.randrange(0, 500) * 0.5))
                nxt += 1
            st.append(batch)
            if step % 97 == 96:                                      # process restart: fresh store objects
                self.assertTrue(st.verify())
                st = shadow()
                self.assertEqual(st.load(), st.sql.load())
            checks += 1
        self.assertTrue(st.verify())
        self.assertEqual((st.mismatches, st.errors), (0, 0), st.status())
        self.assertEqual(st.csv.load(), st.sql.load())
        self.assertGreater(nxt, 1500)
        # and the migration tool agrees on the final state (the soak's end-of-run verification)
        code = MIG.main(['--data-dir', str(data), '--db', str(self.tmp / 's.sqlite3'), '--report', str(self.tmp / 'r.json')])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads((self.tmp / 'r.json').read_text())['verdict'], 'PASS')


class Retention(Tmp):
    def test_retention_matches_csv_day_cleanup_keeps_all_revisions_of_kept_candles(self):
        data = self.tmp / 'd'
        db = S.open_db(self.tmp / 'r.sqlite3')
        self.addCleanup(db.close)
        csv_store = SeriesStore(data, 'binance', 'BTCUSDT', 'M1')
        lite = SqliteSeriesStore(db, data, 'binance', 'BTCUSDT', 'M1')
        rows = [candle(i) for i in range(4 * 1440)]                  # four UTC days
        for st in (csv_store, lite):
            st.append(rows)
            st.append([candle(10, d=-0.5), candle(1500, d=-0.5), candle(3 * 1440 + 5, d=-0.5)])
            st.append([candle(1500, d=-0.75)])
        now = (T0 + 3 * DAY + 3600_000) / 1000                        # 'today' is day 3: keep 1 day -> days 0 and 1 expire
        deleted = cleanup(data, 1, now=now)
        self.assertEqual(len(deleted), 2)
        cut = T0 + 2 * DAY
        removed = lite.forget(cut)
        self.assertEqual(removed, 2 * 1440 + 3)                       # every row of days 0-1, revisions included
        csv_after = SeriesStore(data, 'binance', 'BTCUSDT', 'M1')
        self.assertEqual(csv_after.load(), lite.load())
        for ms in (T0 + 3 * DAY + 5 * M1,):
            self.assertEqual(db.query('SELECT revision FROM candle_revisions WHERE open_ms = ? ORDER BY 1', (ms,)), [(1,), (2,)])
        self.assertEqual(db.query('SELECT COUNT(*) FROM candle_revisions WHERE open_ms < ?', (cut,))[0][0], 0)
        self.assertEqual(db.integrity_check(), 'ok')


class BackupRestoreDrill(Tmp):
    def setUp(self):
        super().setUp()
        self.data = self.tmp / 'data'
        make_tree(self.data)
        self.db = self.data / 'msas.sqlite3'
        self.assertEqual(MIG.main(['--data-dir', str(self.data), '--db', str(self.db), '--report', str(self.tmp / 'm.json'),
                                   '--apply']), 0)

    def run_backup(self, *args):
        return subprocess.run([sys.executable, str(BACKUP), *map(str, args)], capture_output=True, text=True, timeout=120)

    def make(self, stamp='B1'):
        r = self.run_backup('--data-dir', self.data, '--out-dir', self.tmp / 'bk', '--stamp', stamp)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return self.tmp / 'bk' / stamp

    def test_backup_manifest_then_restore_drill_on_a_copy(self):
        before = tree_bytes(self.data)
        bk = self.make()
        manifest = json.loads((bk / 'manifest.json').read_text())
        self.assertEqual(manifest['sqlite_version'], sqlite3.sqlite_version)
        self.assertEqual(manifest['databases']['msas.sqlite3']['integrity_check'], 'ok')
        self.assertEqual(manifest['databases']['msas.sqlite3']['schema_versions'], [1, 2])
        self.assertEqual(self.run_backup('--verify', bk).returncode, 0)
        self.assertEqual(sorted(p.name for p in bk.iterdir()), ['csv_tree.tar.gz', 'manifest.json', 'msas.sqlite3'])
        out = self.tmp / 'restored'
        r = self.run_backup('--restore', bk, '--target-dir', out, '--report', self.tmp / 'drill.json')
        self.assertEqual(r.returncode, 0, r.stdout)
        rep = json.loads((self.tmp / 'drill.json').read_text())
        d = rep['databases']['msas.sqlite3']
        self.assertEqual((rep['verdict'], d['status'], d['integrity_check'], d['rows_match_manifest']), ('PASS', 'PASS', 'ok', True))
        self.assertEqual((d['subset_of_csv']['status'], d['subset_of_csv']['db_rows_missing_in_csv']), ('PASS', 0))
        csv_only = {k: v for k, v in tree_bytes(out).items() if not k.endswith('.sqlite3')}
        self.assertEqual(csv_only, {k: v for k, v in before.items() if not k.endswith('.sqlite3')})     # restored CSV bytes
        restored = S.open_db(out / 'msas.sqlite3')
        self.addCleanup(restored.close)
        self.assertEqual(restored.integrity_check(), 'ok')
        self.assertEqual(SqliteSeriesStore(restored, out, 'binance', 'BTCUSDT', 'M1').load(),
                         SeriesStore(out, 'binance', 'BTCUSDT', 'M1').load())
        csv_now = {k: v for k, v in tree_bytes(self.data).items() if 'sqlite3' not in k}   # -shm/-wal belong to SQLite itself
        self.assertEqual(csv_now, {k: v for k, v in before.items() if 'sqlite3' not in k})      # the live CSV tree was only read
        again = self.run_backup('--restore', bk, '--target-dir', out)
        self.assertEqual(again.returncode, 2)                              # never overwrites

    def test_tampered_backup_and_hostile_tar_are_refused(self):
        bk = self.make('B2')
        blob = bytearray((bk / 'msas.sqlite3').read_bytes())
        blob[len(blob) // 2] ^= 0xFF
        (bk / 'msas.sqlite3').write_bytes(bytes(blob))
        self.assertEqual(self.run_backup('--verify', bk).returncode, 1)
        r = self.run_backup('--restore', bk, '--target-dir', self.tmp / 'x1')
        self.assertEqual(r.returncode, 1)
        self.assertIn('hash mismatch msas.sqlite3', r.stdout)
        bk3 = self.make('B3')                                              # hostile tar with a valid manifest entry
        evil = self.tmp / 'evil.tar.gz'
        with tarfile.open(evil, 'w:gz') as tar:
            info = tarfile.TarInfo('../escape.txt')
            info.size = 1
            tar.addfile(info, __import__('io').BytesIO(b'x'))
        shutil.copy(evil, bk3 / 'csv_tree.tar.gz')
        m = json.loads((bk3 / 'manifest.json').read_text())
        m['files']['csv_tree.tar.gz'] = {'sha256': hashlib.sha256(evil.read_bytes()).hexdigest(), 'bytes': evil.stat().st_size}
        (bk3 / 'manifest.json').write_text(json.dumps(m))
        r = self.run_backup('--restore', bk3, '--target-dir', self.tmp / 'x2')
        self.assertEqual(r.returncode, 1)
        self.assertFalse((self.tmp / 'escape.txt').exists())

    def test_backup_while_the_service_keeps_writing_is_consistent_database_subset_of_csv(self):
        db = S.open_db(self.db)
        self.addCleanup(db.close)
        st = ShadowSeriesStore(SeriesStore(self.data, 'binance', 'BTCUSDT', 'M1'),
                               SqliteSeriesStore(db, self.data, 'binance', 'BTCUSDT', 'M1'))
        warm, stop, n = threading.Event(), threading.Event(), [0]
        base = 5000

        def writer():
            while not stop.is_set() and n[0] < 3000:
                st.append([candle(base + n[0])])
                n[0] += 1
                if n[0] == 30:
                    warm.set()
        t = threading.Thread(target=writer)
        t.start()
        warm.wait(30)
        bk = self.make('B4')                                               # online backup, writer still running
        stop.set()
        t.join()
        r = self.run_backup('--restore', bk, '--target-dir', self.tmp / 'live-restore', '--report', self.tmp / 'd.json')
        self.assertEqual(r.returncode, 0, r.stdout)
        sub = json.loads((self.tmp / 'd.json').read_text())['databases']['msas.sqlite3']['subset_of_csv']
        self.assertEqual((sub['status'], sub['db_rows_missing_in_csv'], sub['rows_with_different_bits']), ('PASS', 0, 0))
        self.assertEqual((st.mismatches, st.errors), (0, 0))


class ReverseExport(Tmp):
    def test_export_csv_roundtrips_every_revision_and_refuses_to_overwrite(self):
        data = self.tmp / 'data'
        make_tree(data)
        db_file = self.tmp / 'e.sqlite3'
        self.assertEqual(MIG.main(['--data-dir', str(data), '--db', str(db_file), '--report', str(self.tmp / 'm.json'), '--apply']), 0)
        db = S.open_db(db_file)                                           # pure SQLite period: newer candles, a new series
        live = SqliteSeriesStore(db, data, 'binance', 'BTCUSDT', 'M1')
        live.append([candle(9000), candle(9001), candle(5, d=1.4)])
        SqliteSeriesStore(db, data, 'kraken', 'XBTUSD', 'M15').append([candle(1, volume=None)])
        db.close()
        out = self.tmp / 'exported'
        code = MIG.main(['--db', str(db_file), '--export-csv', str(out), '--report', str(self.tmp / 'x.json')])
        rep = json.loads((self.tmp / 'x.json').read_text())
        self.assertEqual((code, rep['verdict']), (0, 'PASS'), rep)
        self.assertEqual(len(rep['series']), 4)
        self.assertTrue(all(s['status'] == 'PASS' for s in rep['series']))
        db = S.open_db(db_file)
        self.addCleanup(db.close)
        for prov, sym, tf in (('binance', 'BTCUSDT', 'M1'), ('kraken', 'XBTUSD', 'M15'), ('bybit', 'ETHUSDT', 'H1')):
            self.assertEqual(SeriesStore(out, prov, sym, tf).load(), SqliteSeriesStore(db, out, prov, sym, tf).load())
        self.assertEqual(sorted(r for (r,) in db.query('SELECT revision FROM candle_revisions WHERE open_ms = ?', (T0 + 5 * M1,))),
                         [1, 2, 3, 4])
        rows = [dict(zip(('open_ms', 'revision'), r)) for r in MIG.read_csv_series(out / 'live' / 'binance' / 'BTCUSDT' / 'M1')
                if r[0] == T0 + 5 * M1]
        self.assertEqual([r['revision'] for r in rows], [1, 2, 3, 4])      # every superseded revision exported
        self.assertEqual(MIG.main(['--db', str(db_file), '--export-csv', str(out), '--report', str(self.tmp / 'y.json')]), 2)


class RuntimeSqlite(unittest.TestCase):
    def test_runtime_version_is_recorded_and_flagged_not_hidden(self):
        adv = runtime_advisory()
        self.assertEqual(adv['sqlite_version'], sqlite3.sqlite_version)
        self.assertIn(adv['status'], ('ok', 'upgrade_recommended'))
        self.assertEqual(runtime_advisory((3, 51, 3))['flagged'], [])
        old = {f['id'] for f in runtime_advisory((3, 37, 2))['flagged']}
        self.assertEqual(old, {'WAL-reset', 'CVE-2022-35737', 'CVE-2025-6965'})
        self.assertEqual({f['id'] for f in runtime_advisory((3, 50, 7))['flagged']}, set())       # vendor backport
        self.assertEqual({f['id'] for f in runtime_advisory((3, 50, 6))['flagged']}, {'WAL-reset'})
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
            db = S.open_db(Path(t) / 'a.sqlite3')
            try:
                self.assertEqual(db.info()['advisory'], adv['status'])
            finally:
                db.close()


if __name__ == '__main__':
    unittest.main()
