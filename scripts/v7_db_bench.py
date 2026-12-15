#!/usr/bin/env python3
"""Commit latency of CSV SeriesStore.append vs SqliteSeriesStore.append on this host.

    python scripts/v7_db_bench.py [--out bench.json] [--dir <scratch folder on the disk to test>]

Workloads: 1 row x 500 commits and 500 rows x 50 commits, synthetic M1 candles
(no real data). Each append is durable before return (CSV: fsync journal +
day files; SQLite: WAL, synchronous=FULL). Reports p50/p95/p99/max ms and file
sizes. Local-disk microbenchmark only: no network FS, no power-loss claim.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from market_gateway.store import SeriesStore  # noqa: E402
from market_gateway.db import sqlite_store as S  # noqa: E402

T0 = 1_795_000_000_000 - 1_795_000_000_000 % 86_400_000
M1 = 60_000


def candle(i):
    p = 100.0 + (i % 97) * 0.125
    return {'open_ms': T0 + i * M1, 'open': p, 'high': p + 1.5, 'low': p - 1.25, 'close': p + 0.5,
            'volume': None if i % 11 == 0 else 12.345 + i}


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, max(0, round(q / 100 * len(xs)) - 1))]


def run(store, rows_per_commit, commits):
    lat, i = [], 0
    for _ in range(commits):
        batch = [candle(i + k) for k in range(rows_per_commit)]
        i += rows_per_commit
        t = time.perf_counter()
        store.append(batch)
        lat.append((time.perf_counter() - t) * 1000)
    return {'p50_ms': round(pct(lat, 50), 3), 'p95_ms': round(pct(lat, 95), 3), 'p99_ms': round(pct(lat, 99), 3),
            'max_ms': round(max(lat), 3), 'mean_ms': round(statistics.fmean(lat), 3), 'commits': commits,
            'rows_per_commit': rows_per_commit}


def size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(f.stat().st_size for f in path.rglob('*') if f.is_file())


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', type=Path)
    ap.add_argument('--dir', type=Path, help='scratch parent folder (default: system temp)')
    a = ap.parse_args(argv)
    result = {'tool': 'v7_db_bench', 'python': platform.python_version(), 'sqlite_version': S.SQLITE_VERSION,
              'platform': platform.platform(), 'cpu': platform.processor() or platform.machine(),
              'cpu_count': os.cpu_count(), 'workloads': {}}
    with tempfile.TemporaryDirectory(dir=a.dir) as tmp:
        for name, rows, commits in (('1row_x500', 1, 500), ('500rows_x50', 500, 50)):
            root = Path(tmp) / name
            csv_store = SeriesStore(root / 'csv', 'bench', 'BENCH', 'M1')
            db_file = root / 'bench.sqlite3'
            root.mkdir(parents=True)
            db = S.open_db(db_file)
            sql_store = S.SqliteSeriesStore(db, root / 'csv', 'bench', 'BENCH', 'M1')
            res = {'csv': run(csv_store, rows, commits), 'sqlite': run(sql_store, rows, commits)}
            res['csv']['bytes'] = size(csv_store.dir)
            res['sqlite']['bytes_db'] = size(db_file)
            res['sqlite']['bytes_wal'] = size(Path(str(db_file) + '-wal')) if Path(str(db_file) + '-wal').exists() else 0
            db.conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
            res['sqlite']['bytes_after_checkpoint'] = size(db_file)
            db.close()
            result['workloads'][name] = res
    text = json.dumps(result, indent=2)
    if a.out:
        a.out.write_text(text, encoding='utf-8')
    print(text)


if __name__ == '__main__':
    main()
