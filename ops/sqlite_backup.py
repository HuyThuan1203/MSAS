#!/usr/bin/env python3
"""Consistent MSAS backup and restore drill: SQLite online backup API + tar.gz of the CSV tree.

    python ops/sqlite_backup.py --data-dir /data --out-dir backups                   # backup
    python ops/sqlite_backup.py --verify backups/<stamp>                              # re-check hashes + integrity
    python ops/sqlite_backup.py --restore backups/<stamp> --target-dir /restore/data  # restore into a NEW folder

Backup writes <out>/<stamp>/<name>.sqlite3 (one per *.sqlite3 in data-dir, verified with PRAGMA
integrity_check), <out>/<stamp>/csv_tree.tar.gz (everything else, the live SQLite files excluded) and
manifest.json (sha256 + size of every file, SQLite version, schema versions, candle row counts). Order
matters: the databases are copied FIRST and the CSV tree SECOND. In shadow mode CSV is written before
SQLite, so every row in the database copy is already in the CSV copy: the restore check is "database rows
are a subset of the CSV rows, bit for bit"; CSV-only rows are just the tail written between the two
copies. Safe while the service runs. A pure-SQLite deployment (no CSV authority) must also export a CSV
tree (scripts/v7_migrate_csv_to_sqlite.py --export-csv) before a rollback to CSV.

Restore never overwrites: the target must not exist or must be empty (exit 2 otherwise). It checks every
hash in the manifest, unpacks the tar with path-traversal and link checks, copies the databases, runs
integrity_check on each and the subset check above. Exit: 0 ok, 1 verification failed, 2 refused.
Standard library only (the Docker backup job runs this one file).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import platform
import sqlite3
import struct
import sys
import tarfile
import time
from datetime import datetime, timezone
from pathlib import Path

DB_SUFFIXES = ('.sqlite3', '.sqlite', '.db')
SKIP_SUFFIXES = DB_SUFFIXES + ('-wal', '-shm', '-journal', '.tmp')   # .tmp: a writer's half-published file
MANIFEST = 'manifest.json'
TREE = 'csv_tree.tar.gz'


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def backup_db(src: Path, dst: Path) -> str:
    """Online backup of ``src`` to ``dst``; returns the integrity_check result of the copy."""
    source = sqlite3.connect(f'file:{src.as_posix()}?mode=ro', uri=True, timeout=30)
    try:
        dest = sqlite3.connect(dst)
        try:
            source.backup(dest)
            dest.execute('PRAGMA journal_mode = DELETE')        # one self-contained file: no -wal/-shm beside the copy
            result = dest.execute('PRAGMA integrity_check').fetchone()[0]
        finally:
            dest.close()
    finally:
        source.close()
    return result


def db_facts(path: Path) -> dict:
    con = sqlite3.connect(f'file:{path.as_posix()}?mode=ro', uri=True)
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        out = {'integrity_check': con.execute('PRAGMA integrity_check').fetchone()[0]}
        if 'schema_migrations' in tables:
            out['schema_versions'] = [r[0] for r in con.execute('SELECT version FROM schema_migrations ORDER BY 1')]
        if 'candle_revisions' in tables:
            out['candle_revisions'] = con.execute('SELECT COUNT(*) FROM candle_revisions').fetchone()[0]
        return out
    finally:
        con.close()


def tar_tree(data_dir: Path, out: Path) -> int:
    """All CSV-tree files. A file a running writer is replacing at that instant is retried (it is either the
    old or the new file, both consistent); `.pending.json` is kept on purpose: the V6 store rolls an
    interrupted append back from it on the first load of the restored tree."""
    n = 0
    with tarfile.open(out, 'w:gz') as tar:
        for p in sorted(data_dir.rglob('*')):
            if p.is_file() and not p.name.endswith(SKIP_SUFFIXES):
                for attempt in range(20):
                    try:
                        tar.add(p, arcname=p.relative_to(data_dir).as_posix())
                        n += 1
                        break
                    except (PermissionError, FileNotFoundError):
                        if not p.exists():
                            break                      # removed meanwhile (the writer finished with it)
                        if attempt == 19:
                            raise
                        time.sleep(0.05)
    return n


def make_backup(data_dir: Path, dest: Path) -> tuple[dict, int]:
    dest.mkdir(parents=True, exist_ok=False)
    bad, dbs = 0, {}
    for db in sorted(p for p in data_dir.rglob('*') if p.is_file() and p.suffix in DB_SUFFIXES):
        res = backup_db(db, dest / db.name)
        print(f'{db.name}: integrity_check={res}')
        bad += res != 'ok'
        dbs[db.name] = db_facts(dest / db.name)
    files = tar_tree(data_dir, dest / TREE)               # CSV second: see the module docstring
    print(f'{TREE}: {files} files')
    manifest = {'tool': 'sqlite_backup', 'created_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                'sqlite_version': sqlite3.sqlite_version, 'python': platform.python_version(),
                'order': 'databases first, csv tree second', 'databases': dbs, 'csv_files': files,
                'files': {p.name: {'sha256': sha256(p), 'bytes': p.stat().st_size}
                          for p in sorted(dest.iterdir()) if p.name != MANIFEST}}
    (dest / MANIFEST).write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    return manifest, bad


def verify_backup(folder: Path) -> list[str]:
    """Problems found in a backup folder (empty list = hashes and integrity all fine)."""
    problems = []
    try:
        manifest = json.loads((folder / MANIFEST).read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        return [f'manifest unreadable: {exc}']
    for name, want in manifest.get('files', {}).items():
        p = folder / name
        if not p.is_file():
            problems.append(f'missing {name}')
        elif sha256(p) != want['sha256'] or p.stat().st_size != want['bytes']:
            problems.append(f'hash mismatch {name}')
    extra = {p.name for p in folder.iterdir()} - set(manifest.get('files', {})) - {MANIFEST}
    problems += [f'unlisted file {n}' for n in sorted(extra)]
    for name in manifest.get('databases', {}):
        p = folder / name
        if p.is_file():
            try:
                res = db_facts(p)['integrity_check']
            except sqlite3.Error as exc:
                res = str(exc)
            if res != 'ok':
                problems.append(f'integrity_check {name}: {res}')
    return problems


def safe_extract(tar_path: Path, target: Path) -> int:
    root = target.resolve()
    n = 0
    with tarfile.open(tar_path, 'r:gz') as tar:
        for m in tar.getmembers():
            dest = (target / m.name).resolve()
            if not m.isfile() or Path(m.name).is_absolute() or not dest.is_relative_to(root):
                raise ValueError(f'unsafe tar member {m.name!r}')
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(m) as src, dest.open('xb') as out:      # 'x': never overwrite
                out.write(src.read())
            n += 1
    return n


def _bits(vals) -> tuple:
    return tuple(None if v is None else struct.pack('>d', v) for v in vals)


def subset_check(target: Path, db_path: Path) -> dict:
    """Every (series, open_ms, revision, OHLCV bits) of the database exists in the restored CSV tree."""
    live = target / 'live'
    if not live.is_dir():
        return {'status': 'SKIPPED', 'reason': 'no live/ CSV tree in the backup'}
    csv_rows = {}
    for tf_dir in sorted(live.glob('*/*/*')):
        key = '|'.join(tf_dir.relative_to(live).parts)
        for day in sorted(tf_dir.glob('2*.csv')):
            with day.open(newline='', encoding='utf-8') as fh:
                for r in csv.DictReader(fh):
                    vol = None if r['volume'] == '' else float(r['volume'])
                    csv_rows[(key, int(r['open_ms']), int(r['revision']))] = _bits(
                        [float(r[k]) for k in ('open', 'high', 'low', 'close')] + [vol])
    con = sqlite3.connect(f'file:{db_path.as_posix()}?mode=ro', uri=True)
    try:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'candle_revisions'").fetchone():
            return {'status': 'SKIPPED', 'reason': 'database has no candle_revisions'}
        db_only = changed = n = 0
        seen = set()
        for key, ms, rev, *vals in con.execute('SELECT series_key, open_ms, revision, open, high, low, close, volume '
                                               'FROM candle_revisions'):
            n += 1
            seen.add((key, ms, rev))
            got = csv_rows.get((key, ms, rev))
            if got is None:
                db_only += 1
            elif got != _bits(vals):
                changed += 1
    finally:
        con.close()
    csv_only = len(csv_rows.keys() - seen)
    return {'status': 'PASS' if not (db_only or changed) else 'FAIL', 'db_rows': n, 'db_rows_missing_in_csv': db_only,
            'rows_with_different_bits': changed, 'csv_only_rows_tail': csv_only}


def restore(folder: Path, target: Path) -> tuple[dict, int]:
    report = {'tool': 'sqlite_backup', 'mode': 'restore', 'backup': folder.name, 'target': str(target)}
    if target.exists() and any(target.iterdir()):
        report.update(verdict='REFUSED', detail='target exists and is not empty (restore never overwrites)')
        return report, 2
    problems = verify_backup(folder)
    if problems:
        report.update(verdict='FAIL', problems=problems)
        return report, 1
    manifest = json.loads((folder / MANIFEST).read_text(encoding='utf-8'))
    target.mkdir(parents=True, exist_ok=True)
    try:
        report['csv_files_restored'] = safe_extract(folder / TREE, target)
    except (ValueError, OSError, tarfile.TarError) as exc:
        report.update(verdict='FAIL', problems=[f'tar: {exc}'])
        return report, 1
    report['databases'] = {}
    bad = 0
    for name in manifest['databases']:
        dst = target / name
        if dst.exists():
            report['databases'][name] = {'status': 'FAIL', 'detail': 'name collides with a CSV-tree file'}
            bad += 1
            continue
        dst.write_bytes((folder / name).read_bytes())
        facts = db_facts(dst)
        facts['rows_match_manifest'] = facts.get('candle_revisions') == manifest['databases'][name].get('candle_revisions')
        facts['subset_of_csv'] = subset_check(target, dst)
        ok = (facts['integrity_check'] == 'ok' and facts['rows_match_manifest']
              and facts['subset_of_csv']['status'] in ('PASS', 'SKIPPED'))
        facts['status'] = 'PASS' if ok else 'FAIL'
        bad += not ok
        report['databases'][name] = facts
    report['verdict'] = 'FAIL' if bad else 'PASS'
    return report, 1 if bad else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--data-dir', type=Path)
    ap.add_argument('--out-dir', type=Path)
    ap.add_argument('--stamp', default=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    ap.add_argument('--verify', type=Path, metavar='BACKUP_DIR')
    ap.add_argument('--restore', type=Path, metavar='BACKUP_DIR')
    ap.add_argument('--target-dir', type=Path)
    ap.add_argument('--report', type=Path, help='write the restore/verify report as JSON')
    a = ap.parse_args(argv)
    if a.verify:
        problems = verify_backup(a.verify)
        print(json.dumps({'verdict': 'FAIL' if problems else 'PASS', 'problems': problems}))
        return 1 if problems else 0
    if a.restore:
        if not a.target_dir:
            ap.error('--restore needs --target-dir')
        report, code = restore(a.restore, a.target_dir)
        if a.report:
            a.report.write_text(json.dumps(report, indent=2), encoding='utf-8')
        print(json.dumps(report, indent=2))
        return code
    if not (a.data_dir and a.out_dir):
        ap.error('backup needs --data-dir and --out-dir')
    if not a.data_dir.is_dir():
        print(f'data dir not found: {a.data_dir}', file=sys.stderr)
        return 2
    manifest, bad = make_backup(a.data_dir, a.out_dir / a.stamp)
    problems = verify_backup(a.out_dir / a.stamp)
    for p in problems:
        print('VERIFY FAIL:', p, file=sys.stderr)
    print(f'backup written to {a.out_dir / a.stamp}')
    return 1 if bad or problems else 0


if __name__ == '__main__':
    raise SystemExit(main())
