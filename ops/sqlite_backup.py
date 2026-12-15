#!/usr/bin/env python3
"""Consistent MSAS backup: SQLite online backup API + tar.gz of the CSV tree.

    python ops/sqlite_backup.py --data-dir /data --out-dir backups

Writes <out>/<stamp>/<name>.sqlite3 (one per *.sqlite3 in data-dir, verified with
PRAGMA integrity_check) and <out>/<stamp>/csv_tree.tar.gz (everything else, the
live SQLite files excluded). Safe while the service runs. Restore: see
docs/v7/DEPLOYMENT_AND_ROLLBACK.md. Standard library only.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
import tarfile
from datetime import datetime, timezone
from pathlib import Path

DB_SUFFIXES = ('.sqlite3', '.sqlite', '.db')
SKIP_SUFFIXES = DB_SUFFIXES + ('-wal', '-shm', '-journal')


def backup_db(src: Path, dst: Path) -> str:
    """Online backup of ``src`` to ``dst``; returns the integrity_check result of the copy."""
    source = sqlite3.connect(f'file:{src.as_posix()}?mode=ro', uri=True, timeout=30)
    try:
        dest = sqlite3.connect(dst)
        try:
            source.backup(dest)
            result = dest.execute('PRAGMA integrity_check').fetchone()[0]
        finally:
            dest.close()
    finally:
        source.close()
    return result


def tar_tree(data_dir: Path, out: Path) -> int:
    n = 0
    with tarfile.open(out, 'w:gz') as tar:
        for p in sorted(data_dir.rglob('*')):
            if p.is_file() and not p.name.endswith(SKIP_SUFFIXES):
                tar.add(p, arcname=p.relative_to(data_dir).as_posix())
                n += 1
    return n


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--data-dir', required=True, type=Path)
    ap.add_argument('--out-dir', required=True, type=Path)
    ap.add_argument('--stamp', default=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    a = ap.parse_args(argv)
    if not a.data_dir.is_dir():
        print(f'data dir not found: {a.data_dir}', file=sys.stderr)
        return 2
    dest = a.out_dir / a.stamp
    dest.mkdir(parents=True, exist_ok=False)
    bad = 0
    for db in sorted(p for p in a.data_dir.rglob('*') if p.is_file() and p.suffix in DB_SUFFIXES):
        res = backup_db(db, dest / db.name)
        print(f'{db.name}: integrity_check={res}')
        bad += res != 'ok'
    files = tar_tree(a.data_dir, dest / 'csv_tree.tar.gz')
    print(f'csv_tree.tar.gz: {files} files')
    print(f'backup written to {dest}')
    return 1 if bad else 0


if __name__ == '__main__':
    raise SystemExit(main())
