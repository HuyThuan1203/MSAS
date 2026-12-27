"""SQLite durable store for MSAS V7 (DATA_CONTRACT section 5, lane G2).

Stdlib ``sqlite3`` only. One ``Database`` = one connection guarded by an RLock
(all writer threads share it, statements never interleave). WAL journal,
``synchronous=FULL``, ``foreign_keys=ON``, ``busy_timeout``.

Two-transaction crash rule:
  1. ``SqliteSeriesStore.append``: candle revisions + ``ingestion_offsets.through_open_ms``.
  2. ``commit_derived``: derived events + outbox items + ``processed_cursor``.
Recovery replays from the last processed offset; ``event_id`` and the outbox
UNIQUE key make the replay idempotent.

Nothing here makes SQLite authoritative: the gateway selects the backend
(``storage.backend``); ``ShadowSeriesStore`` keeps CSV authoritative.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import struct
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .. import timeframes as T
from ..store import VALUE_KEYS, _validate

MIGRATIONS_DIR = Path(__file__).with_name('migrations')
SQLITE_VERSION = sqlite3.sqlite_version
FINALITY = ('final_native', 'final_settled', 'corrected')

# Test-only fault injection: called with a point name, e.g. 'candles.before_commit',
# 'candles.after_commit', 'derived.before_commit', 'derived.after_commit'.
_FAULT = None


def set_fault_hook(fn) -> None:
    global _FAULT
    _FAULT = fn


def _fault(point: str) -> None:
    if _FAULT is not None:
        _FAULT(point)


# Recorded from the vendor's published notices (sqlite.org/cves.html, sqlite.org/wal.html), NOT re-fetched by
# the tool: V7.1 had no network. Re-check before a release. A version below `fixed_in` is flagged.
KNOWN_ISSUES = (
    {'id': 'WAL-reset', 'fixed_in': (3, 51, 3), 'backports': ((3, 50, 7), (3, 44, 6)), 'scope': 'two or more connections '
     'writing and checkpointing the same WAL database at once can corrupt it (all versions since 3.7.0)',
     'mitigation': 'MSAS opens ONE connection per process behind an RLock; the backup tool reads from a second '
                   'connection but never writes or checkpoints while the service is open'},
    {'id': 'CVE-2022-35737', 'fixed_in': (3, 39, 2), 'backports': (), 'scope': 'sqlite3_str_vappendf/printf with '
     'strings over 2 GB (array bounds)', 'mitigation': 'MSAS never passes untrusted text to printf-style SQL functions; '
     'all values are bound parameters'},
    {'id': 'CVE-2025-6965', 'fixed_in': (3, 50, 2), 'backports': (), 'scope': 'memory corruption when aggregate terms '
     'exceed the table columns', 'mitigation': 'MSAS builds its own fixed SQL; no user-supplied SQL reaches the engine'},
)


def runtime_advisory(version: tuple | None = None) -> dict:
    """Report the runtime SQLite library against KNOWN_ISSUES. Advisory only (never blocks opening)."""
    v = tuple(version or sqlite3.sqlite_version_info)
    flagged = []
    for k in KNOWN_ISSUES:
        fixed = tuple(k['fixed_in'])
        if v < fixed and not any(v[:2] == b[:2] and v >= b for b in k['backports']):
            flagged.append({key: k[key] for key in ('id', 'scope', 'mitigation')} | {'fixed_in': '.'.join(map(str, fixed))})
    return {'sqlite_version': '.'.join(map(str, v)), 'python_sqlite3_module': sqlite3.version if hasattr(sqlite3, 'version') else None,
            'flagged': flagged, 'status': 'ok' if not flagged else 'upgrade_recommended',
            'note': 'vendor notices recalled offline; verify against sqlite.org before release'}


def now_ms() -> int:
    return time.time_ns() // 1_000_000


class StorageError(OSError):
    """SQLite failure surfaced to the live path (an OSError, like CSV storage errors)."""


class DatabaseBusy(StorageError):
    """The write lock was not obtained within busy_timeout."""


class SchemaDriftError(StorageError):
    """Recorded migrations differ from the migration files shipped with the code."""


def _wrap(exc: sqlite3.Error) -> StorageError:
    text = str(exc)
    cls = DatabaseBusy if ('locked' in text or 'busy' in text) else StorageError
    err = cls(f'sqlite storage error: {text}')
    err.__cause__ = exc
    return err


def _migration_files(folder: Path) -> list[tuple[int, str, str, str]]:
    out = []
    for path in sorted(folder.glob('[0-9][0-9][0-9][0-9]_*.sql')):
        text = path.read_bytes().decode('utf-8').replace('\r\n', '\n')  # checkout-independent hash
        out.append((int(path.name[:4]), path.name, hashlib.sha256(text.encode('utf-8')).hexdigest(), text))
    versions = [v for v, *_ in out]
    if len(set(versions)) != len(versions):
        raise SchemaDriftError('duplicate migration version')
    return out


def _statements(sql: str):
    buf = ''
    for line in sql.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            if buf.strip():
                yield buf
            buf = ''
    if buf.strip() and not all(l.strip().startswith('--') or not l.strip() for l in buf.splitlines()):
        raise SchemaDriftError('incomplete SQL statement in migration')


class Database:
    def __init__(self, path, busy_timeout_ms: int = 5000, migrations_dir: Path | None = None):
        self.path = str(path)
        self.busy_timeout_ms = int(busy_timeout_ms)
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(self.path, timeout=self.busy_timeout_ms / 1000, isolation_level=None,
                                    check_same_thread=False)
        try:
            c = self.conn
            c.execute(f'PRAGMA busy_timeout = {self.busy_timeout_ms}')
            self.journal_mode = c.execute('PRAGMA journal_mode = WAL').fetchone()[0]
            if self.journal_mode not in ('wal', 'memory'):
                raise StorageError(f'WAL journal unavailable (got {self.journal_mode})')
            c.execute('PRAGMA synchronous = FULL')
            c.execute('PRAGMA foreign_keys = ON')
            self.applied = self._migrate(Path(migrations_dir) if migrations_dir else MIGRATIONS_DIR)
        except BaseException:
            self.conn.close()
            raise
        self.sqlite_version = SQLITE_VERSION

    # ---- transactions ---------------------------------------------------------
    @contextmanager
    def transaction(self, point: str = 'tx'):
        """BEGIN IMMEDIATE ... COMMIT; rollback on any exception. Not reentrant."""
        with self.lock:
            if self.conn.in_transaction:
                raise RuntimeError('nested transaction')
            self.conn.execute('BEGIN IMMEDIATE')
            try:
                yield self.conn
                _fault(point + '.before_commit')
                self.conn.execute('COMMIT')
            except BaseException:
                if self.conn.in_transaction:
                    self.conn.execute('ROLLBACK')
                raise
        _fault(point + '.after_commit')

    def query(self, sql: str, args=()) -> list:
        with self.lock:
            return self.conn.execute(sql, args).fetchall()

    def close(self) -> None:
        with self.lock:
            self.conn.close()

    def integrity_check(self) -> str:
        return self.query('PRAGMA integrity_check')[0][0]

    def info(self) -> dict:
        return {'sqlite_version': self.sqlite_version, 'advisory': runtime_advisory()['status'],
                'journal_mode': self.journal_mode,
                'synchronous': self.query('PRAGMA synchronous')[0][0],
                'foreign_keys': self.query('PRAGMA foreign_keys')[0][0],
                'busy_timeout_ms': self.busy_timeout_ms,
                'migrations': [r[0] for r in self.query('SELECT version FROM schema_migrations ORDER BY version')]}

    # ---- migrations -----------------------------------------------------------
    def _migrate(self, folder: Path) -> list[int]:
        files = _migration_files(folder)
        c = self.conn
        c.execute('CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, '
                  'name TEXT NOT NULL, sha256 TEXT NOT NULL, applied_utc TEXT NOT NULL)')
        applied = []
        known = {v for v, *_ in files}
        for version, name, digest, sql in files:
            with self.transaction('migration'):
                recorded = {v: h for v, h in c.execute('SELECT version, sha256 FROM schema_migrations')}
                unknown = sorted(set(recorded) - known)
                if unknown:
                    raise SchemaDriftError(f'database has migrations unknown to this code: {unknown}')
                if version in recorded:
                    if recorded[version] != digest:
                        raise SchemaDriftError(f'migration {name} hash differs from the recorded one')
                    continue
                for stmt in _statements(sql):
                    c.execute(stmt)
                c.execute('INSERT INTO schema_migrations VALUES (?, ?, ?, ?)',
                          (version, name, digest, datetime.now(timezone.utc).isoformat(timespec='seconds')))
                applied.append(version)
        recorded = {v for (v,) in c.execute('SELECT version FROM schema_migrations')}
        if recorded - known:
            raise SchemaDriftError(f'database has migrations unknown to this code: {sorted(recorded - known)}')
        return applied

    # ---- derived commit (transaction 2) ----------------------------------------
    def commit_derived(self, series_key: str, events, outbox_items, processed_cursor: int) -> list[int]:
        return commit_derived(self, series_key, events, outbox_items, processed_cursor)


def open_db(path, busy_timeout_ms: int = 5000, migrations_dir=None) -> Database:
    """Open (and migrate) the MSAS database. Raises SchemaDriftError on hash drift."""
    try:
        return Database(path, busy_timeout_ms, migrations_dir)
    except sqlite3.Error as exc:
        raise _wrap(exc) from exc


def _dumps(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


# ---- candles -----------------------------------------------------------------
def exact(rec: dict) -> tuple:
    """Bit-exact comparable form of a record (float(-0.0) keeps its sign here)."""
    return (rec['open_ms'], rec['revision'], *[
        None if rec[k] is None else struct.pack('>d', float(rec[k])).hex() for k in VALUE_KEYS])


def storage_key(provider: str, symbol: str, tf: str) -> str:
    return f'{provider}|{symbol}|{tf}'


class SqliteSeriesStore:
    """Drop-in for ``market_gateway.store.SeriesStore`` backed by ``candle_revisions``."""

    def __init__(self, db, root, provider: str, symbol: str, tf: str):
        self.db = db if isinstance(db, Database) else open_db(db)
        self.dir = Path(root) / 'live' / provider / symbol / T.check(tf)  # identity/compat only; not written
        self.tf = tf
        self.provider, self.symbol = provider, symbol
        self.series_key = storage_key(provider, symbol, tf)
        self.lock = threading.RLock()
        self.poll_lock = threading.Lock()
        self.truncated = False
        self._latest: dict[int, dict] | None = None

    def _register(self, c, ts: int) -> None:
        c.execute('INSERT OR IGNORE INTO providers(provider_id, created_ms) VALUES (?, ?)', (self.provider, ts))
        c.execute('INSERT OR IGNORE INTO instruments(provider_id, symbol, created_ms) VALUES (?, ?, ?)',
                  (self.provider, self.symbol, ts))
        c.execute('INSERT OR IGNORE INTO series(series_key, provider_id, symbol, timeframe, created_ms, updated_ms) '
                  'VALUES (?, ?, ?, ?, ?, ?)', (self.series_key, self.provider, self.symbol, self.tf, ts, ts))

    def _read_all(self) -> dict[int, dict]:
        key = self.series_key
        try:
            flag = self.db.query('SELECT truncated FROM series WHERE series_key = ?', (key,))
            bad = self.db.query('SELECT open_ms FROM candle_revisions WHERE series_key = ? GROUP BY open_ms '
                                'HAVING MIN(revision) != 1 OR MAX(revision) != COUNT(*) LIMIT 1', (key,))
            rows = self.db.query('SELECT open_ms, open, high, low, close, volume, revision FROM candles_current '
                                 'WHERE series_key = ? ORDER BY open_ms', (key,))
        except sqlite3.Error as exc:
            raise _wrap(exc) from exc
        if bad:
            raise StorageError('invalid revision sequence in candle_revisions')
        self.truncated = bool(flag and flag[0][0]) or (self.dir / '.expired').exists()
        out = {}
        for ms, o, h, l, c, v, rev in rows:
            rec = {'open_ms': ms, 'open': o, 'high': h, 'low': l, 'close': c, 'volume': v, 'revision': rev}
            try:
                _validate(rec)
            except (ValueError, TypeError) as exc:
                raise StorageError('invalid stored candle') from exc
            out[ms] = rec
        return out

    def _index(self) -> dict[int, dict]:
        if self._latest is None:
            self._latest = self._read_all()
        return self._latest

    def load(self, limit: int | None = None) -> list[dict]:
        with self.lock:
            index = self._index()
            keys = sorted(index)
            return [dict(index[k]) for k in (keys[-limit:] if limit else keys)]

    def committed(self, keys) -> dict[int, dict]:
        with self.lock:
            index = self._index()
            return {k: dict(index[k]) for k in keys}

    def append(self, records: list[dict]) -> list[dict]:
        """Same staging rules as the CSV store; durable (COMMIT, synchronous=FULL) before return."""
        with self.lock:
            index = self._index()
            staged, todo = {}, []
            for rec in records:
                _validate(rec)
                ms = rec['open_ms']
                old = staged.get(ms) or index.get(ms)
                if old and all(old[k] == rec[k] for k in VALUE_KEYS):
                    continue
                staged[ms] = dict(rec, revision=old['revision'] + 1 if old else 1)
                todo.append(staged[ms])
            if not todo:
                return []
            ts = now_ms()
            rows = [(self.series_key, r['open_ms'], r['revision'], float(r['open']), float(r['high']),
                     float(r['low']), float(r['close']), None if r['volume'] is None else float(r['volume']),
                     r.get('finality'), ts, r.get('source') or 'live') for r in todo]
            try:
                with self.db.transaction('candles') as c:
                    self._register(c, ts)
                    c.executemany('INSERT INTO candle_revisions(series_key, open_ms, revision, open, high, low, close, '
                                  'volume, finality, received_ms, source) VALUES (?,?,?,?,?,?,?,?,?,?,?)', rows)
                    c.execute('INSERT INTO ingestion_offsets(series_key, through_open_ms, updated_ms) VALUES (?, ?, ?) '
                              'ON CONFLICT(series_key) DO UPDATE SET through_open_ms = '
                              'MAX(COALESCE(through_open_ms, excluded.through_open_ms), excluded.through_open_ms), '
                              'updated_ms = excluded.updated_ms',
                              (self.series_key, max(r['open_ms'] for r in todo), ts))
            except sqlite3.Error as exc:
                self._latest = None  # re-read: another writer may have changed the rows
                raise _wrap(exc) from exc
            except BaseException:
                self._latest = None
                raise
            index.update(staged)
            return [dict(r) for r in todo]

    def forget(self, before_ms: int) -> int:
        """Retention: whole candles (all of their revisions) opened before ``before_ms`` leave the database
        and memory (mirrors a CSV reload after day files were deleted); the series is marked truncated.
        Safety rules, enforced in the same transaction as the delete:
          * the newest stored candle is never removed (``before_ms`` is clamped to it);
          * a candle with a revision above ``derived_offsets.processed_seq`` is kept: its derived
            events are still pending, and deleting it would lose them;
          * checkpoints of the series are removed (their prefix hash covers the deleted rows).
        Returns the number of revision rows deleted."""
        with self.lock:
            try:
                with self.db.transaction('retention') as c:
                    top = c.execute('SELECT MAX(open_ms) FROM candle_revisions WHERE series_key = ?',
                                    (self.series_key,)).fetchone()[0]
                    if top is None:
                        return 0
                    cut = min(int(before_ms), top)
                    att = c.execute('SELECT processed_seq FROM derived_offsets WHERE series_key = ?',
                                    (self.series_key,)).fetchone()
                    keep = ''
                    args = [self.series_key, cut]
                    if att is not None:
                        keep = (' AND open_ms NOT IN (SELECT open_ms FROM revision_ledger WHERE series_key = ? '
                                'AND seq > ?)')
                        args += [self.series_key, att[0]]
                    n = c.execute('DELETE FROM candle_revisions WHERE series_key = ? AND open_ms < ?' + keep,
                                  args).rowcount
                    if n:
                        c.execute('UPDATE series SET truncated = 1, updated_ms = ? WHERE series_key = ?',
                                  (now_ms(), self.series_key))
                        c.execute('DELETE FROM engine_checkpoints WHERE series_key = ?', (self.series_key,))
            except sqlite3.Error as exc:
                raise _wrap(exc) from exc
            self._latest = None          # re-read: kept pending candles may survive below the cut
            return n

    def write_meta(self, meta: dict) -> None:
        with self.lock:
            ts = now_ms()
            try:
                with self.db.transaction('meta') as c:
                    self._register(c, ts)
                    c.execute('UPDATE series SET meta_json = ?, contract_series_key = ?, lineage_id = ?, updated_ms = ? '
                              'WHERE series_key = ?', (_dumps(meta), meta.get('series_key'), meta.get('lineage_id'),
                                                       ts, self.series_key))
            except sqlite3.Error as exc:
                raise _wrap(exc) from exc


class ShadowSeriesStore:
    """CSV authoritative; SQLite written in the same call and compared, never raised, never returned."""

    def __init__(self, csv_store, sqlite_store, compare_loads: bool = False):
        self.csv, self.sql = csv_store, sqlite_store
        self.lock = csv_store.lock
        self.poll_lock = csv_store.poll_lock
        self.dir = csv_store.dir
        self.tf = csv_store.tf
        self.compare_loads = compare_loads
        self.checks = self.mismatches = self.errors = 0
        self.last_mismatch: dict | None = None
        self.last_error: str | None = None

    @property
    def truncated(self):
        return self.csv.truncated

    @truncated.setter
    def truncated(self, value):
        self.csv.truncated = value
        self.sql.truncated = value

    @property
    def _latest(self):
        return self.csv._latest

    @_latest.setter
    def _latest(self, value):  # manager.run_cleanup resets the cache
        self.csv._latest = value
        self.sql._latest = value

    def _shadow(self, op: str, fn, expected) -> bool:
        """Run the SQLite side; False when it raised (recorded, swallowed)."""
        self.checks += 1
        try:
            got = fn()
        except Exception as exc:  # never into the live path
            self.errors += 1
            self.last_error = f'{op}: {type(exc).__name__}: {exc}'
            return False
        if expected is None:
            return True
        norm = (lambda xs: [exact(r) for r in xs]) if isinstance(expected, list) else \
            (lambda d: {k: exact(r) for k, r in d.items()})
        a, b = norm(expected), norm(got)
        if a != b:
            self.mismatches += 1
            diff = [x for x in (a if isinstance(a, list) else a.values()) if x not in
                    (b if isinstance(b, list) else b.values())][:3]
            self.last_mismatch = {'op': op, 'at_ms': now_ms(), 'csv_rows': len(a), 'sqlite_rows': len(b),
                                  'first_csv_only': diff}
        return True

    def append(self, records):
        with self.lock:
            out = self.csv.append(records)
            ok = self._shadow('append', lambda: self.sql.append(records), out)
            keys = sorted({r['open_ms'] for r in records})
            if ok and keys:
                self._shadow('committed', lambda: self.sql.committed(keys), self.csv.committed(keys))
            return out

    def load(self, limit=None):
        with self.lock:
            out = self.csv.load(limit)
            if self.compare_loads:
                self._shadow('load', lambda: self.sql.load(limit), out)
            return out

    def committed(self, keys):
        return self.csv.committed(keys)

    def verify(self) -> bool:
        """Full load comparison; returns True when SQLite equals CSV exactly."""
        with self.lock:
            before = self.mismatches + self.errors
            self._shadow('verify', self.sql.load, self.csv.load())
            return self.mismatches + self.errors == before

    def write_meta(self, meta):
        with self.lock:
            self.csv.write_meta(meta)
            self._shadow('write_meta', lambda: self.sql.write_meta(meta), None)

    def forget(self, before_ms):
        with self.lock:
            self.csv.forget(before_ms)
            self._shadow('forget', lambda: self.sql.forget(before_ms), None)

    def status(self) -> dict:
        return {'checks': self.checks, 'mismatches': self.mismatches, 'errors': self.errors,
                'last_mismatch': self.last_mismatch, 'last_error': self.last_error}


# ---- event log, checkpoints, outbox -------------------------------------------
def _insert_events(c, events) -> list[int]:
    cursors = []
    for e in events:
        payload = e.get('payload', e)
        c.execute('INSERT OR IGNORE INTO event_log(event_id, series_key, type, payload, created_ms) '
                  'VALUES (?, ?, ?, ?, ?)', (e['event_id'], e.get('series_key'), e['type'], _dumps(payload),
                                             int(e.get('created_ms') or now_ms())))
        cursors.append(c.execute('SELECT cursor FROM event_log WHERE event_id = ?', (e['event_id'],)).fetchone()[0])
    return cursors


def _insert_outbox(c, destination, event_id, revision, payload, next_attempt_ms=None) -> int:
    ts = now_ms()
    c.execute('INSERT OR IGNORE INTO notification_outbox(destination, event_id, revision, payload, next_attempt_ms, '
              'created_ms, updated_ms) VALUES (?, ?, ?, ?, ?, ?, ?)',
              (destination, event_id, int(revision), _dumps(payload),
               ts if next_attempt_ms is None else int(next_attempt_ms), ts, ts))
    return c.execute('SELECT id FROM notification_outbox WHERE destination = ? AND event_id = ? AND revision = ?',
                     (destination, event_id, int(revision))).fetchone()[0]


def _run(db: Database, point: str, fn):
    try:
        with db.transaction(point) as c:
            return fn(c)
    except sqlite3.Error as exc:
        raise _wrap(exc) from exc


class EventLog:
    def __init__(self, db: Database):
        self.db = db

    def append(self, events) -> list[int]:
        """Idempotent on event_id: a replayed event returns its existing cursor."""
        events = list(events)
        return _run(self.db, 'events', lambda c: _insert_events(c, events)) if events else []

    def read_after(self, cursor: int, series_key: str | None = None, limit: int = 1000) -> list[dict]:
        sql = 'SELECT cursor, event_id, series_key, type, payload, created_ms FROM event_log WHERE cursor > ?'
        args = [int(cursor)]
        if series_key is not None:
            sql += ' AND series_key = ?'
            args.append(series_key)
        rows = self.db.query(sql + ' ORDER BY cursor LIMIT ?', (*args, int(limit)))
        return [{'cursor': r[0], 'event_id': r[1], 'series_key': r[2], 'type': r[3],
                 'payload': json.loads(r[4]), 'created_ms': r[5]} for r in rows]

    def first_open_ms(self, series_key: str) -> int | None:
        """Open time of the first logged candle of a series: from there on the log must be complete."""
        rows = self.db.query("SELECT json_extract(payload, '$.candle.open_ms') FROM event_log WHERE series_key = ? "
                             'ORDER BY cursor LIMIT 1', (series_key,))
        return int(rows[0][0]) if rows and rows[0][0] is not None else None

    def missing(self, event_ids) -> set[str]:
        """Those of `event_ids` that are not in the log."""
        ids = list(event_ids)
        gone = set(ids)
        for i in range(0, len(ids), 500):
            part = ids[i:i + 500]
            gone.difference_update(r[0] for r in self.db.query(
                f"SELECT event_id FROM event_log WHERE event_id IN ({','.join('?' * len(part))})", tuple(part)))
        return gone

    def high_watermark(self) -> int:
        return self.db.query('SELECT COALESCE(MAX(cursor), 0) FROM event_log')[0][0]


CHECKPOINT_FORMAT = 1


def prefix_hash(candles) -> str:
    """sha256 over the canonical lines (open_ms, revision, OHLCV exact floats) of the candles, ascending."""
    h = hashlib.sha256()
    for r in candles:
        h.update(canonical_line(r['open_ms'], r.get('revision', 1), r['open'], r['high'], r['low'], r['close'],
                                r.get('volume')).encode())
    return h.hexdigest()


def _prefix_hash_rows(c, series_key: str, through_open_ms: int) -> tuple[str, int]:
    h, n = hashlib.sha256(), 0
    for ms, o, hi, lo, cl, v, rev in c.execute(
            'SELECT open_ms, open, high, low, close, volume, revision FROM candles_current '
            'WHERE series_key = ? AND open_ms <= ? ORDER BY open_ms', (series_key, int(through_open_ms))):
        h.update(canonical_line(ms, rev, o, hi, lo, cl, v).encode())
        n += 1
    return h.hexdigest(), n


class Checkpoints:
    """Versioned engine checkpoints keyed by (STORAGE series key, engine_version, through_open_ms).

    ``save`` computes the prefix hash itself, inside the transaction, from the stored current revisions, so a
    checkpoint can never describe rows other than the ones it hashes. ``restore`` re-verifies everything
    before it hands a state out and falls back (older checkpoint, then cold replay) instead of trusting it."""

    def __init__(self, db: Database):
        self.db = db

    def put(self, series_key, engine_version, through_open_ms, prefix_hash, state, lineage_id: str = '') -> None:
        """Low-level insert with a caller-supplied hash (kept for compatibility). Marked format 0: ``restore``
        never trusts it, use ``save``."""
        _run(self.db, 'checkpoint', lambda c: c.execute(
            'INSERT OR REPLACE INTO engine_checkpoints(series_key, engine_version, through_open_ms, prefix_hash, '
            'state, created_ms, lineage_id, state_sha256, format_version) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, 0)',
            (series_key, engine_version, int(through_open_ms), prefix_hash, _dumps(state), now_ms(), lineage_id)))

    def save(self, series_key: str, engine_version: str, lineage_id: str, state, through_open_ms: int | None = None,
             keep: int = 3) -> dict:
        """Store a validated checkpoint of ``state`` covering every stored candle up to ``through_open_ms``
        (default: the newest). Keeps the newest ``keep`` per engine version."""
        blob = _dumps(state)
        digest = hashlib.sha256(blob.encode('utf-8')).hexdigest()

        def work(c):
            top = c.execute('SELECT MAX(open_ms) FROM candles_current WHERE series_key = ?', (series_key,)).fetchone()[0]
            through = top if through_open_ms is None else int(through_open_ms)
            if top is None or through > top or not c.execute(
                    'SELECT 1 FROM candle_revisions WHERE series_key = ? AND open_ms = ?', (series_key, through)).fetchone():
                raise ValueError('checkpoint must end at a stored candle')
            ph, n = _prefix_hash_rows(c, series_key, through)
            c.execute('INSERT OR REPLACE INTO engine_checkpoints(series_key, engine_version, through_open_ms, '
                      'prefix_hash, state, created_ms, lineage_id, state_sha256, format_version) '
                      'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                      (series_key, engine_version, through, ph, blob, now_ms(), lineage_id, digest, CHECKPOINT_FORMAT))
            c.execute('DELETE FROM engine_checkpoints WHERE series_key = ? AND engine_version = ? AND through_open_ms NOT IN '
                      '(SELECT through_open_ms FROM engine_checkpoints WHERE series_key = ? AND engine_version = ? '
                      'ORDER BY through_open_ms DESC LIMIT ?)', (series_key, engine_version, series_key, engine_version,
                                                                  max(1, int(keep))))
            return {'series_key': series_key, 'engine_version': engine_version, 'through_open_ms': through,
                    'prefix_hash': ph, 'candles': n, 'state_bytes': len(blob)}
        return _run(self.db, 'checkpoint', work)

    def get_latest(self, series_key, engine_version) -> dict | None:
        rows = self.db.query('SELECT through_open_ms, prefix_hash, state, created_ms FROM engine_checkpoints '
                             'WHERE series_key = ? AND engine_version = ? ORDER BY through_open_ms DESC LIMIT 1',
                             (series_key, engine_version))
        if not rows:
            return None
        t, h, s, ts = rows[0]
        return {'series_key': series_key, 'engine_version': engine_version, 'through_open_ms': t,
                'prefix_hash': h, 'state': json.loads(s), 'created_ms': ts}

    def restore(self, series_key: str, engine_version: str, lineage_id: str, max_candidates: int = 3) -> dict:
        """Newest checkpoint that passes every check, else a cold start.

        ``{'mode': 'resume'|'cold', 'checkpoint': {...}|None, 'rejected': [{through_open_ms, reason}], 'reason'}``.
        Never raises on bad content. Reasons: engine_version_changed, unvalidated_format, lineage_mismatch,
        state_corrupt, state_invalid, through_missing, prefix_mismatch."""
        rejected, rows = [], []
        try:
            rows = self.db.query('SELECT through_open_ms, prefix_hash, state, lineage_id, state_sha256, format_version '
                                 'FROM engine_checkpoints WHERE series_key = ? AND engine_version = ? '
                                 'ORDER BY through_open_ms DESC LIMIT ?', (series_key, engine_version, int(max_candidates)))
            other = self.db.query('SELECT COUNT(*) FROM engine_checkpoints WHERE series_key = ? AND engine_version != ?',
                                  (series_key, engine_version))[0][0]
        except sqlite3.Error as exc:
            raise _wrap(exc) from exc
        for through, ph, blob, lineage, sha, fmt in rows:
            why = None
            if fmt != CHECKPOINT_FORMAT or not sha:
                why = 'unvalidated_format'
            elif lineage != lineage_id:
                why = 'lineage_mismatch'
            elif hashlib.sha256(blob.encode('utf-8')).hexdigest() != sha:
                why = 'state_corrupt'
            else:
                try:
                    state = json.loads(blob)
                except ValueError:
                    state, why = None, 'state_invalid'
            if why is None:
                try:
                    with self.db.lock:
                        got, n = _prefix_hash_rows(self.db.conn, series_key, through)
                        at = self.db.conn.execute('SELECT 1 FROM candles_current WHERE series_key = ? AND open_ms = ?',
                                                  (series_key, through)).fetchone()
                except sqlite3.Error as exc:
                    raise _wrap(exc) from exc
                if not at:
                    why = 'through_missing'
                elif got != ph:
                    why = 'prefix_mismatch'
            if why is not None:
                rejected.append({'through_open_ms': through, 'reason': why})
                continue
            return {'mode': 'resume', 'reason': 'ok', 'rejected': rejected, 'tail_after_ms': through, 'candles': n,
                    'checkpoint': {'series_key': series_key, 'engine_version': engine_version, 'lineage_id': lineage,
                                   'through_open_ms': through, 'prefix_hash': ph, 'state': state}}
        reason = rejected[0]['reason'] if rejected else ('engine_version_changed' if other else 'no_checkpoint')
        return {'mode': 'cold', 'reason': reason, 'rejected': rejected, 'tail_after_ms': None, 'checkpoint': None}

    def tail(self, series_key: str, after_open_ms: int | None) -> list[dict]:
        """Current revisions of the candles after ``after_open_ms`` (None: all), ascending: the bounded replay input."""
        rows = self.db.query('SELECT open_ms, open, high, low, close, volume, revision FROM candles_current '
                             'WHERE series_key = ? AND open_ms > ? ORDER BY open_ms',
                             (series_key, -1 << 62 if after_open_ms is None else int(after_open_ms)))
        return [{'open_ms': ms, 'open': o, 'high': h, 'low': l, 'close': c, 'volume': v, 'revision': rev}
                for ms, o, h, l, c, v, rev in rows]

    def prune(self, series_key: str, engine_version: str | None = None) -> int:
        """Delete checkpoints of a series (all engine versions unless one is named); returns the count."""
        def work(c):
            if engine_version is None:
                return c.execute('DELETE FROM engine_checkpoints WHERE series_key = ?', (series_key,)).rowcount
            return c.execute('DELETE FROM engine_checkpoints WHERE series_key = ? AND engine_version = ?',
                             (series_key, engine_version)).rowcount
        return _run(self.db, 'checkpoint', work)


class Outbox:
    """pending -> sending (claim_due) -> sent | uncertain | pending (retry) | dead."""
    MOVES = {'sent': ('sending', 'uncertain'), 'uncertain': ('sending',),
             'retry': ('sending', 'uncertain'), 'dead': ('sending', 'uncertain', 'pending')}

    def __init__(self, db: Database):
        self.db = db

    def enqueue(self, destination, event_id, revision, payload, next_attempt_ms=None) -> int:
        """Idempotent on (destination, event_id, revision); returns the row id."""
        return _run(self.db, 'outbox', lambda c: _insert_outbox(c, destination, event_id, revision, payload,
                                                                next_attempt_ms))

    def claim_due(self, now: int, limit: int = 100, channel: str | None = None) -> list[dict]:
        """`channel`: only destinations 'channel:...' (one worker per channel, so a slow one never holds another's rows)."""
        # ';' is the character after ':', so this is a range on the prefix
        scope, args = (' AND destination >= ? AND destination < ?', (channel + ':', channel + ';')) if channel else ('', ())

        def claim(c):
            rows = c.execute('SELECT id FROM notification_outbox WHERE state = ? AND next_attempt_ms <= ?' + scope +
                             ' ORDER BY next_attempt_ms, id LIMIT ?', ('pending', int(now), *args, int(limit))).fetchall()
            ids = [r[0] for r in rows]
            c.executemany("UPDATE notification_outbox SET state = 'sending', attempts = attempts + 1, updated_ms = ? "
                          "WHERE id = ? AND state = 'pending'", [(now_ms(), i) for i in ids])
            return ids
        ids = _run(self.db, 'claim', claim)
        return [self.get(i) for i in ids]

    def get(self, item_id: int) -> dict | None:
        rows = self.db.query('SELECT id, destination, event_id, revision, payload, state, attempts, next_attempt_ms, '
                             'message_ref, last_error FROM notification_outbox WHERE id = ?', (item_id,))
        if not rows:
            return None
        r = rows[0]
        return {'id': r[0], 'destination': r[1], 'event_id': r[2], 'revision': r[3], 'payload': json.loads(r[4]),
                'state': r[5], 'attempts': r[6], 'next_attempt_ms': r[7], 'message_ref': r[8], 'last_error': r[9]}

    def _move(self, item_id, outcome, state, detail=None, message_ref=None, next_attempt_ms=None):
        def move(c):
            row = c.execute('SELECT state, attempts FROM notification_outbox WHERE id = ?', (item_id,)).fetchone()
            if row is None or row[0] not in self.MOVES[outcome]:
                raise ValueError(f'outbox item {item_id}: cannot mark {outcome} from {row and row[0]}')
            ts = now_ms()
            c.execute('UPDATE notification_outbox SET state = ?, message_ref = COALESCE(?, message_ref), '
                      'last_error = ?, next_attempt_ms = COALESCE(?, next_attempt_ms), updated_ms = ? WHERE id = ?',
                      (state, message_ref, detail if outcome != 'sent' else None, next_attempt_ms, ts, item_id))
            c.execute('INSERT INTO notification_deliveries(outbox_id, attempt, outcome, detail, message_ref, at_ms) '
                      'VALUES (?, ?, ?, ?, ?, ?)', (item_id, row[1], outcome, detail, message_ref, ts))
        _run(self.db, 'outbox', move)

    def mark_sent(self, item_id, message_ref=None):
        self._move(item_id, 'sent', 'sent', message_ref=message_ref)

    def mark_uncertain(self, item_id, detail=None):
        self._move(item_id, 'uncertain', 'uncertain', detail)

    def mark_retry(self, item_id, next_attempt_ms, detail=None):
        self._move(item_id, 'retry', 'pending', detail, next_attempt_ms=int(next_attempt_ms))

    def mark_dead(self, item_id, detail=None):
        self._move(item_id, 'dead', 'dead', detail)


def commit_derived(db: Database, series_key: str, events, outbox_items, processed_cursor: int | None,
                   handled_seqs=None) -> list[int]:
    """Transaction 2: derived events + outbox items + processed offset, all or nothing.

    ``outbox_items``: dicts {destination, event_id, revision, payload[, next_attempt_ms]}.
    ``processed_cursor`` must not move backwards (a replay commits the same value again); None leaves it.
    ``handled_seqs`` (revision_ledger sequence numbers whose derived output is in ``events``) advance
    ``derived_offsets.processed_seq`` over the CONTIGUOUS handled prefix of the pending revisions in the
    same transaction: an unhandled lower revision keeps everything above it pending, never lost.
    Returns the event cursors (existing cursors for replayed events)."""
    events, items = list(events), list(outbox_items)
    handled = None if handled_seqs is None else {int(x) for x in handled_seqs}

    def work(c):
        row = c.execute('SELECT processed_cursor FROM ingestion_offsets WHERE series_key = ?', (series_key,)).fetchone()
        if processed_cursor is not None and row and row[0] is not None and int(processed_cursor) < row[0]:
            raise ValueError(f'processed_cursor would move backwards ({row[0]} -> {processed_cursor})')
        if handled is not None and not c.execute('SELECT 1 FROM derived_offsets WHERE series_key = ?',
                                                 (series_key,)).fetchone():
            raise LookupError(f'series {series_key!r} is not attached to derived replay')
        cursors = _insert_events(c, events)
        for it in items:
            _insert_outbox(c, it['destination'], it['event_id'], it.get('revision', 0), it['payload'],
                           it.get('next_attempt_ms'))
        ts = now_ms()
        c.execute('INSERT INTO ingestion_offsets(series_key, processed_cursor, updated_ms) VALUES (?, ?, ?) '
                  'ON CONFLICT(series_key) DO UPDATE SET processed_cursor = COALESCE(excluded.processed_cursor, '
                  'processed_cursor), updated_ms = excluded.updated_ms',
                  (series_key, None if processed_cursor is None else int(processed_cursor), ts))
        if handled:
            cur = c.execute('SELECT processed_seq FROM derived_offsets WHERE series_key = ?', (series_key,)).fetchone()[0]
            top = cur
            for (seq,) in c.execute('SELECT seq FROM revision_ledger WHERE series_key = ? AND seq > ? ORDER BY seq LIMIT ?',
                                    (series_key, cur, len(handled) + 1)):
                if seq not in handled:
                    break
                top = seq
            if top != cur:
                c.execute('UPDATE derived_offsets SET processed_seq = ?, updated_ms = ? WHERE series_key = ?',
                          (top, ts, series_key))
        return cursors
    return _run(db, 'derived', work)


def offsets(db: Database, series_key: str) -> dict | None:
    rows = db.query('SELECT through_open_ms, processed_cursor, updated_ms FROM ingestion_offsets WHERE series_key = ?',
                    (series_key,))
    return dict(zip(('through_open_ms', 'processed_cursor', 'updated_ms'), rows[0])) if rows else None


def canonical_line(open_ms, revision, o, h, l, c, v) -> str:
    """One revision of the canonical dump used by the migration verifier (repr = shortest exact float text)."""
    vals = [repr(float(x)) for x in (o, h, l, c)] + ['' if v is None else repr(float(v))]
    if not all(math.isfinite(float(x)) for x in (o, h, l, c)):
        raise ValueError('non-finite price')
    return f'{int(open_ms)},{int(revision)},' + ','.join(vals) + '\n'
