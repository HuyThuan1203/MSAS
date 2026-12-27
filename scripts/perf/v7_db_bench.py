#!/usr/bin/env python3
"""Commit latency of CSV SeriesStore.append vs SqliteSeriesStore.append on this host.

    python scripts/perf/v7_db_bench.py [--out bench.json] [--dir <scratch folder on the disk to test>]

Workloads: 1 row x 500 commits and 500 rows x 50 commits, synthetic M1 candles
(no real data). Each append is durable before return (CSV: fsync journal +
day files; SQLite: WAL, synchronous=FULL). Reports p50/p95/p99/max ms and file
sizes. Local-disk microbenchmark only: no network FS, no power-loss claim.

    python scripts/perf/v7_db_bench.py --startup 2000 10000 [--out bench.json]

adds the G4 startup benchmark (needs Node): cold engine replay of N candles vs
validated-checkpoint resume (restore + tail), parity of the final engine state,
checkpoint size, and the Node process RSS/heap. Also reports the derived-commit
latency (events + processed offset in one transaction).
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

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


# ---- G4 startup benchmark ------------------------------------------------------------------
NODE_DRIVER = r"""
'use strict';
const fs = require('fs'), crypto = require('crypto');
const [, , root, mode, inFile, outFile] = process.argv;
const A = require(root + '/static/advanced_engine.js');
const inp = JSON.parse(fs.readFileSync(inFile, 'utf8'));
const conv = c => ({time: new Date(c.open_ms).toISOString().slice(0, 19).replace('T', ' '), open: c.open, high: c.high,
  low: c.low, close: c.close, volume: c.volume, revision: c.revision});
const canon = o => JSON.stringify(o, (k, v) => v && typeof v === 'object' && !Array.isArray(v) ?
  Object.fromEntries(Object.entries(v).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0)) : v);   // key order is not state
const sha = o => crypto.createHash('sha256').update(canon(o)).digest('hex');
const cands = inp.candles.map(conv), split = inp.split;
const hr = () => process.hrtime.bigint(), ms = t => Number(hr() - t) / 1e6;
let s, from = 0, tRestore = 0, tReplay = 0, tTail = 0;
if (mode === 'resume') {
  const snap = JSON.parse(fs.readFileSync(inp.snapshot_file, 'utf8'));
  const t = hr(); s = A.restoreStream(snap, cands.slice(0, snap.count)); from = snap.count; tRestore = ms(t);
} else s = A.createStream();
const tail = [];
for (let i = from; i < cands.length; i++) {
  const t = hr(), h = s.append(cands[i]), d = ms(t);
  if (i < split) tReplay += d; else { tTail += d; tail.push(sha(h)); }
  if (mode === 'cold' && i + 1 === split) fs.writeFileSync(inp.snapshot_file, JSON.stringify(s.snapshot()));
}
const m = process.memoryUsage();
fs.writeFileSync(outFile, JSON.stringify({replay_ms: tReplay, restore_ms: tRestore, tail_ms: tTail, tail_n: tail.length,
  tail_sha: sha(tail), final_sha: sha(s.snapshot()), rss_mb: m.rss / 1048576, heap_mb: m.heapUsed / 1048576}));
"""


def gen_candles(n: int, seed: int = 7, step_ms: int = 900_000) -> list[dict]:
    """Deterministic M15-like candles, mean-reverting around 1000 (never crosses zero)."""
    r, px, out = random.Random(seed), 1000.0, []
    for i in range(n):
        o = round(px + (r.random() - .5) * 4, 2)
        hi, lo = round(max(o, px) + r.random() * 3, 2), round(min(o, px) - r.random() * 3, 2)
        c = round(lo + r.random() * (hi - lo), 2)
        px = c + (1000.0 - c) * 0.002
        out.append({'open_ms': T0 + i * step_ms, 'open': o, 'high': max(hi, o, c), 'low': min(lo, o, c), 'close': c,
                    'volume': float(r.randint(1, 100)), 'revision': 1})
    return out


def node_run(mode: str, candles: list[dict], split: int, work: Path, snapshot_file: Path) -> dict:
    drv = work / 'driver.js'
    drv.write_text(NODE_DRIVER, encoding='utf-8')
    (work / 'in.json').write_text(json.dumps({'candles': candles, 'split': split, 'snapshot_file': str(snapshot_file)}))
    subprocess.run([shutil.which('node'), str(drv), str(Path(__file__).resolve().parents[2]), mode, str(work / 'in.json'),
                    str(work / f'out_{mode}.json')], check=True, timeout=1800)
    return json.loads((work / f'out_{mode}.json').read_text())


def startup_bench(n: int, tail: int | None = None) -> dict:
    """Cold replay vs validated-checkpoint resume of an n-candle series, through the real SQLite store."""
    from market_gateway.db import Checkpoints
    tail = tail or (200 if n <= 5000 else 20)       # every tail head is hashed whole (it carries all events): keep it short for big n
    candles = gen_candles(n)
    split = n - tail
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        db = S.open_db(work / 'b.sqlite3')
        store = S.SqliteSeriesStore(db, work / 'csv', 'bench', 'BENCH', 'M15')
        t = time.perf_counter()
        for i in range(0, n, 1000):
            store.append(candles[i:i + 1000])
        load_ms = (time.perf_counter() - t) * 1000
        snap_file = work / 'snap.json'
        cold = node_run('cold', candles, split, work, snap_file)           # also writes the checkpoint at `split`
        state = json.loads(snap_file.read_text(encoding='utf-8'))
        cp = Checkpoints(db)
        t = time.perf_counter()
        saved = cp.save(store.series_key, 'v6.0', 'bench#1', state, through_open_ms=candles[split - 1]['open_ms'])
        save_ms = (time.perf_counter() - t) * 1000
        t = time.perf_counter()
        got = cp.restore(store.series_key, 'v6.0', 'bench#1')
        restore_ms = (time.perf_counter() - t) * 1000
        t = time.perf_counter()
        rows = cp.tail(store.series_key, got['tail_after_ms'])
        tail_ms = (time.perf_counter() - t) * 1000
        snap_file.write_text(json.dumps(got['checkpoint']['state']), encoding='utf-8')
        resumed = node_run('resume', candles, split, work, snap_file)
        db.close()
        return {'candles': n, 'tail': len(rows), 'db_load_ms': round(load_ms, 1),
                'checkpoint_bytes': saved['state_bytes'], 'checkpoint_save_ms': round(save_ms, 1),
                'db_validate_restore_ms': round(restore_ms, 1), 'db_tail_ms': round(tail_ms, 2), 'mode': got['mode'],
                'cold': {k: round(v, 1) if isinstance(v, float) else v for k, v in cold.items()},
                'resume': {k: round(v, 1) if isinstance(v, float) else v for k, v in resumed.items()},
                'cold_startup_ms': round(cold['replay_ms'], 1),
                'resume_startup_ms': round(restore_ms + resumed['restore_ms'] + tail_ms, 1),
                'parity': cold['final_sha'] == resumed['final_sha'] and cold['tail_sha'] == resumed['tail_sha']}


def derived_bench(commits: int = 300) -> dict:
    """Latency of the derived transaction (2 events + processed offset) after a candle commit."""
    from market_gateway.db import Derived
    with tempfile.TemporaryDirectory() as tmp:
        db = S.open_db(Path(tmp) / 'd.sqlite3')
        store = S.SqliteSeriesStore(db, Path(tmp) / 'csv', 'bench', 'BENCH', 'M1')
        d = Derived(db)
        d.attach(store.series_key, 'replay_all')
        lat = []
        for i in range(commits):
            c = candle(i)
            store.append([c])
            seq = d.seq_of(store.series_key, c['open_ms'], 1)
            ev = [{'event_id': f'{store.series_key}|{c["open_ms"]}|r1', 'series_key': store.series_key, 'type': 'candle.closed',
                   'payload': {'candle': c}}, {'event_id': f'sig|{i}', 'series_key': store.series_key,
                                               'type': 'derived.signal', 'payload': {'i': i}}]
            t = time.perf_counter()
            d.commit(store.series_key, ev, [], [seq])
            lat.append((time.perf_counter() - t) * 1000)
        assert d.lag(store.series_key)['pending'] == 0
        db.close()
        return {'commits': commits, 'p50_ms': round(pct(lat, 50), 3), 'p95_ms': round(pct(lat, 95), 3),
                'p99_ms': round(pct(lat, 99), 3), 'max_ms': round(max(lat), 3), 'target_p95_ms': 20}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', type=Path)
    ap.add_argument('--dir', type=Path, help='scratch parent folder (default: system temp)')
    ap.add_argument('--startup', type=int, nargs='*', help='G4 startup benchmark candle counts (needs Node)')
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
    result['derived_commit'] = derived_bench()
    if a.startup:
        result['startup'] = [startup_bench(n) for n in a.startup]
    text = json.dumps(result, indent=2)
    if a.out:
        a.out.write_text(text, encoding='utf-8')
    print(text)


if __name__ == '__main__':
    main()
