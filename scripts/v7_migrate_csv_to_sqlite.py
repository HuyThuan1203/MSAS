#!/usr/bin/env python3
"""Copy V6 CSV live series into the V7 SQLite store and verify every series.

    python scripts/v7_migrate_csv_to_sqlite.py --data-dir market_data --db market_data/msas.sqlite3          # dry run
    python scripts/v7_migrate_csv_to_sqlite.py --data-dir market_data --db market_data/msas.sqlite3 --apply  # copy

COPY ONLY: CSV files are opened read-only, never moved, rewritten or deleted
(the V6 legacy/ backup step is NOT run). Dry run parses every CSV and, when the
DB already exists, verifies it read-only against the CSV. For each series
folder ``<data-dir>/live/<provider>/<SYMBOL>/<TF>`` the report compares row
count, the set of (open_ms, revision), exact OHLCV bits and the sha256 of a
canonical dump of all revisions. Refuses a non-empty DB unless ``--resume``
(already-copied series are then only verified). Rollback = stop MSAS and
delete the new DB file (plus -wal/-shm); this tool never does it.

Every migrated series is attached to derived replay as a baseline (its history is context, only later
revisions are pending), in the same transaction as its rows.

Reverse export (reversible cutover): ``--export-csv OUT_DIR --db <db>`` writes the V6 CSV tree
(live/<provider>/<SYMBOL>/<TF>/YYYY-MM-DD.csv, series.json) from the database into a NEW empty folder, every
revision preserved, then re-reads it and verifies it against the database exactly like the forward
migration. It never touches the database or an existing CSV tree. Use it before leaving the ``sqlite``
backend (a pure-SQLite period leaves the live CSV tree without the newer candles).

Exit: 0 PASS (or dry run OK), 1 FAIL, 2 refused.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sqlite3
import struct
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from market_gateway import timeframes as T  # noqa: E402
from market_gateway.store import COLUMNS, DAY_FILE, _validate  # noqa: E402
from market_gateway.db import sqlite_store as S  # noqa: E402
from market_gateway.db.recovery import attach_in  # noqa: E402

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def read_csv_series(folder: Path) -> list[tuple]:
    """All revisions (open_ms, revision, o, h, l, c, v, received_ms), validated like SeriesStore."""
    if (folder / '.pending.json').exists():
        raise ValueError('interrupted CSV append (.pending.json); let the V6 server recover it first')
    rows, latest = [], {}
    for path in sorted(folder.glob('*.csv')):
        if not DAY_FILE.fullmatch(path.name):
            continue
        if path.is_symlink():
            raise ValueError(f'unsafe day path {path.name}')
        data = path.read_bytes()
        if not data.endswith(b'\n'):
            raise ValueError(f'incomplete daily CSV {path.name}')
        reader = csv.DictReader(data.decode('utf-8').splitlines(), strict=True)
        if reader.fieldnames != COLUMNS:
            raise ValueError(f'unexpected header in {path.name}')
        for r in reader:
            ms = int(r['open_ms'])
            rec = {'open_ms': ms, 'open': float(r['open']), 'high': float(r['high']), 'low': float(r['low']),
                   'close': float(r['close']), 'volume': None if r['volume'] == '' else float(r['volume']),
                   'revision': int(r['revision'])}
            _validate(rec)
            if (None in r or not r['received_at_utc'] or r['open_time_utc'] != T.iso(ms)
                    or T.day(ms) + '.csv' != path.name or rec['revision'] != latest.get(ms, 0) + 1):
                raise ValueError(f'invalid revision sequence in {path.name}')
            latest[ms] = rec['revision']
            received = (datetime.fromisoformat(r['received_at_utc']) - EPOCH) // timedelta(milliseconds=1)
            rows.append((ms, rec['revision'], rec['open'], rec['high'], rec['low'], rec['close'], rec['volume'],
                         received))
    return sorted(rows)


def dump_sha(rows) -> str:
    h = hashlib.sha256()
    for r in sorted(rows, key=lambda r: (r[0], r[1])):
        h.update(S.canonical_line(*r[:7]).encode())
    return h.hexdigest()


def bits(r) -> tuple:
    return (r[0], r[1], *[None if v is None else struct.pack('>d', v) for v in r[2:7]])


def compare(csv_rows, db_rows) -> dict:
    checks = {'row_count': len(csv_rows) == len(db_rows),
              'revision_set': {r[:2] for r in csv_rows} == {r[:2] for r in db_rows},
              'exact_ohlcv': sorted(map(bits, csv_rows)) == sorted(map(bits, db_rows))}
    a, b = dump_sha(csv_rows), dump_sha(db_rows)
    checks['canonical_sha256'] = a == b
    return {'checks': checks, 'csv_rows': len(csv_rows), 'db_rows': len(db_rows), 'csv_sha256': a, 'db_sha256': b,
            'status': 'PASS' if all(checks.values()) else 'FAIL'}


def db_rows(conn, key) -> list[tuple]:
    return conn.execute('SELECT open_ms, revision, open, high, low, close, volume FROM candle_revisions '
                        'WHERE series_key = ? ORDER BY open_ms, revision', (key,)).fetchall()


def series_folders(data_dir: Path):
    live = data_dir / 'live'
    for folder in sorted(live.glob('*/*/*')) if live.is_dir() else []:
        if folder.is_dir() and not folder.is_symlink() and folder.name in T.TIMEFRAMES:
            yield folder, *folder.relative_to(live).parts


def copy_series(db, data_dir, folder, provider, symbol, tf, rows) -> None:
    store = S.SqliteSeriesStore(db, data_dir, provider, symbol, tf)
    meta = None
    if (folder / 'series.json').is_file():
        try:
            meta = json.loads((folder / 'series.json').read_text(encoding='utf-8'))
        except ValueError:
            meta = None  # recorded as missing lineage metadata, candles still copied
    with db.transaction('migrate') as c:
        ts = S.now_ms()
        store._register(c, ts)
        c.executemany('INSERT INTO candle_revisions(series_key, open_ms, revision, open, high, low, close, volume, '
                      'finality, received_ms, source) VALUES (?,?,?,?,?,?,?,?,NULL,?,?)',
                      [(store.series_key, *r, 'csv_migration') for r in rows])
        c.execute('UPDATE series SET truncated = ?, meta_json = ?, contract_series_key = ?, lineage_id = ? '
                  'WHERE series_key = ?', (int((folder / '.expired').exists()),
                                           None if meta is None else S._dumps(meta),
                                           (meta or {}).get('series_key'), (meta or {}).get('lineage_id'),
                                           store.series_key))
        attach_in(c, store.series_key, 'baseline')
        if rows:
            c.execute('INSERT INTO ingestion_offsets(series_key, through_open_ms, updated_ms) VALUES (?, ?, ?)',
                      (store.series_key, max(r[0] for r in rows), ts))


def export_csv(db_path: Path, out_dir: Path) -> dict:
    """Database -> V6 CSV tree in a new folder, then verified by re-reading it. Returns the report."""
    report = {'tool': 'v7_migrate_csv_to_sqlite', 'mode': 'export-csv', 'sqlite_version': S.SQLITE_VERSION,
              'db': db_path.name, 'out_dir': str(out_dir), 'series': []}
    if out_dir.exists() and any(out_dir.iterdir()):
        report.update(verdict='REFUSED', detail='output folder exists and is not empty (export never overwrites)')
        return report
    if not db_path.is_file():
        report.update(verdict='REFUSED', detail='database not found')
        return report
    conn = sqlite3.connect('file:' + urllib.request.pathname2url(str(db_path.resolve())) + '?mode=ro', uri=True)
    try:
        report['integrity_check'] = conn.execute('PRAGMA integrity_check').fetchone()[0]
        series = conn.execute('SELECT series_key, provider_id, symbol, timeframe, meta_json, truncated FROM series '
                              'ORDER BY series_key').fetchall()
        for key, provider, symbol, tf, meta, truncated in series:
            item = {'series': f'{provider}/{symbol}/{tf}', 'series_key': key}
            folder = out_dir / 'live' / provider / symbol / tf
            try:
                rows = conn.execute('SELECT open_ms, revision, open, high, low, close, volume, received_ms FROM '
                                    'candle_revisions WHERE series_key = ? ORDER BY open_ms, revision', (key,)).fetchall()
                if not rows and not meta:
                    item.update(status='SKIPPED', detail='no rows')
                    report['series'].append(item)
                    continue
                folder.mkdir(parents=True)
                days: dict[str, list] = {}
                for ms, rev, o, h, lo, c, v, rcv in rows:
                    received = (EPOCH + timedelta(milliseconds=rcv)).isoformat(timespec='microseconds')
                    days.setdefault(T.day(ms) + '.csv', []).append(
                        [T.iso(ms), ms, repr(o), repr(h), repr(lo), repr(c), '' if v is None else repr(v), rev, received])
                for name, lines in sorted(days.items()):
                    with (folder / name).open('x', newline='', encoding='utf-8') as fh:
                        w = csv.writer(fh, lineterminator='\n')
                        w.writerow(COLUMNS)
                        w.writerows(lines)
                if meta:
                    (folder / 'series.json').write_text(json.dumps(json.loads(meta), indent=2, ensure_ascii=False),
                                                        encoding='utf-8')
                if truncated:
                    (folder / '.expired').write_bytes(b'retained prefix incomplete')
                back = read_csv_series(folder)
                item.update(compare(back, db_rows(conn, key)))
            except (OSError, ValueError, KeyError, TypeError, csv.Error, sqlite3.Error) as exc:
                item.update(status='FAIL', error=f'{type(exc).__name__}: {exc}')
            report['series'].append(item)
    finally:
        conn.close()
    statuses = {s['status'] for s in report['series']}
    ok = 'FAIL' not in statuses and report['integrity_check'] == 'ok'
    report['verdict'] = 'PASS' if ok else 'FAIL'
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--data-dir', type=Path)
    ap.add_argument('--db', required=True, type=Path)
    ap.add_argument('--export-csv', type=Path, metavar='OUT_DIR', help='reverse export of the database into a new CSV tree')
    ap.add_argument('--apply', action='store_true', help='copy into the DB (default: dry run)')
    ap.add_argument('--resume', action='store_true', help='allow a non-empty DB; copied series are only verified')
    ap.add_argument('--report', type=Path, help='JSON report path (default: <db>.migration-report.json)')
    a = ap.parse_args(argv)
    if a.export_csv:
        report = export_csv(a.db, a.export_csv)
        return finish(a, report, {'PASS': 0, 'REFUSED': 2}.get(report['verdict'], 1))
    if not a.data_dir:
        ap.error('--data-dir is required (except with --export-csv)')
    report = {'tool': 'v7_migrate_csv_to_sqlite', 'mode': 'apply' if a.apply else 'dry-run',
              'sqlite_version': S.SQLITE_VERSION, 'db': a.db.name,
              'started_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'series': []}
    exists = a.db.exists() and a.db.stat().st_size > 0
    conn = db = None
    if a.apply:
        db = S.open_db(a.db)
        conn = db.conn
        if not a.resume and db.query('SELECT COUNT(*) FROM candle_revisions')[0][0]:
            db.close()
            report.update(verdict='REFUSED', detail='DB already holds candles; use --resume or a new DB file')
            return finish(a, report, 2)
    elif exists:
        conn = sqlite3.connect('file:' + urllib.request.pathname2url(str(a.db.resolve())) + '?mode=ro', uri=True)
    for folder, provider, symbol, tf in series_folders(a.data_dir):
        key = S.storage_key(provider, symbol, tf)
        item = {'series': f'{provider}/{symbol}/{tf}', 'series_key': key}
        try:
            rows = read_csv_series(folder)
            if db is not None and not db_rows(conn, key):
                copy_series(db, a.data_dir, folder, provider, symbol, tf, rows)
                item['copied'] = True
            if conn is not None:
                item.update(compare(rows, db_rows(conn, key)))
            else:
                item.update(status='DRY_RUN', csv_rows=len(rows), csv_sha256=dump_sha(rows))
        except (OSError, ValueError, KeyError, TypeError, csv.Error, sqlite3.Error) as exc:
            item.update(status='FAIL', error=f'{type(exc).__name__}: {exc}')
        report['series'].append(item)
    if conn is not None:  # whole-series parity: a series present only in the DB is an extra, not a pass
        seen = {i['series_key'] for i in report['series']}
        for (key,) in conn.execute('SELECT DISTINCT series_key FROM candle_revisions ORDER BY series_key'):
            if key not in seen:
                report['series'].append({'series': key, 'series_key': key, 'status': 'FAIL',
                                         'error': 'series present in DB but absent from CSV tree'})
    if db is not None:
        report['integrity_check'] = db.integrity_check()
        report['db_info'] = db.info()
        db.close()
    elif conn is not None:
        report['integrity_check'] = conn.execute('PRAGMA integrity_check').fetchone()[0]
        conn.close()
    statuses = {s['status'] for s in report['series']}
    ok = 'FAIL' not in statuses and report.get('integrity_check', 'ok') == 'ok'
    report['verdict'] = ('PASS' if conn is not None else 'DRY_RUN_OK') if ok else 'FAIL'
    return finish(a, report, 0 if ok else 1)


def finish(a, report, code) -> int:
    path = a.report or a.db.with_name(a.db.name + '.migration-report.json')
    path.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps({'verdict': report['verdict'], 'series': len(report['series']), 'report': str(path)}))
    return code


if __name__ == '__main__':
    sys.exit(main())
