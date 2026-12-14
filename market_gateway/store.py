"""Closed-candle storage in one shared, human-browsable folder.

Layout (``storage.data_dir``, default ``<repo>/market_data``)::

    market_data/
      README.md                         generated description of this folder
      uploads/                          files imported through the UI
      live/<provider>/<SYMBOL>/<TF>/
          series.json                   source identity + latest lineage
          YYYY-MM-DD.csv                closed candles opened on that UTC day

Rows are append-only. A provider correction of an already stored candle is a
new row with ``revision`` + 1 (last revision wins on load), so the audit trail
is never rewritten. One ``SeriesStore`` instance (and lock) exists per folder,
so two subscriptions that resolve to the same venue series never interleave.
Retention deletes whole day files older than N days, inside ``live/`` only.
"""
from __future__ import annotations

import csv
import json
import hashlib
import math
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import timeframes as T

DAY_FILE = re.compile(r'^(\d{4})-(\d{2})-(\d{2})\.csv$')
COLUMNS = ['open_time_utc', 'open_ms', 'open', 'high', 'low', 'close', 'volume', 'revision', 'received_at_utc']
VALUE_KEYS = ('open', 'high', 'low', 'close', 'volume')

README = """# MSAS market data folder

Everything MSAS downloads or imports is stored here. Safe to inspect; delete a
folder to drop its data (it is re-downloaded from the provider when needed).

- `live/<provider>/<SYMBOL>/<TF>/YYYY-MM-DD.csv` - CLOSED candles only, one file
  per UTC day of the candle open time. `series.json` holds the source identity.
- `uploads/` - files imported with "+ Import" in the UI.

Retention: day files older than `storage.retention_days` (per timeframe override
`storage.retention_days_by_timeframe`) are deleted automatically by the server.
Configure in `msas.config.json` at the repository root.
"""


def ensure_layout(root: Path) -> None:
    (root / 'live').mkdir(parents=True, exist_ok=True)
    (root / 'uploads').mkdir(parents=True, exist_ok=True)
    readme = root / 'README.md'
    if not readme.exists():
        readme.write_text(README, encoding='utf-8')


def _publish(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + '.tmp')
    with tmp.open('wb') as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _validate(row: dict) -> None:
    o, h, l, c, v = (row[k] for k in VALUE_KEYS)
    if (not all(math.isfinite(x) for x in (o, h, l, c))
            or not l <= min(o, c) <= max(o, c) <= h
            or v is not None and (not math.isfinite(v) or v < 0)
            or not isinstance(row['open_ms'], int)):
        raise ValueError('invalid candle')


class SeriesStore:
    def __init__(self, root: Path, provider: str, symbol: str, tf: str):
        self.dir = Path(root) / 'live' / provider / symbol / T.check(tf)
        self.tf = tf
        self.lock = threading.RLock()
        self.poll_lock = threading.Lock()  # serialize overlapping native/fallback fetches
        self.undo = self.dir / '.pending.json'
        self.truncated = False
        self._latest: dict[int, dict] | None = None   # open_ms -> last stored revision row

    def _recover(self) -> None:
        """Undo an interrupted append, including all touched UTC days."""
        if not self.undo.exists():
            return
        self._latest = None
        for name, size in json.loads(self.undo.read_bytes()).items():
            path = self.dir / name
            if not DAY_FILE.fullmatch(name) or path.is_symlink():
                raise OSError('invalid journal target')
            if size is None:
                path.unlink(missing_ok=True)
            else:
                if size < 0 or path.stat().st_size < size:
                    raise OSError('incomplete pre-transaction data')
                with path.open('r+b') as fh:
                    fh.truncate(size)
                    os.fsync(fh.fileno())
        self.undo.unlink()

    def _read_all(self) -> dict[int, dict]:
        self._recover()
        rows: dict[int, dict] = {}
        self.truncated = (self.dir / '.expired').exists()
        manifest = self.dir / 'legacy.json'
        migrate = not manifest.exists()
        inventory = {}
        for path in sorted(self.dir.glob('*.csv')):
            if not DAY_FILE.fullmatch(path.name):
                continue
            if path.is_symlink():
                raise OSError('unsafe day path')
            if migrate:
                backup = self.dir / 'legacy' / path.name
                backup.parent.mkdir(exist_ok=True)
                data = path.read_bytes()
                if not backup.exists():
                    _publish(backup, data)
                    if os.name != 'nt':
                        backup.chmod(0o400)
                if backup.read_bytes() != data:
                    raise OSError('legacy backup mismatch')
                inventory[path.name] = {'sha256': hashlib.sha256(data).hexdigest(), 'rows': 0}
            with path.open('rb') as raw:
                raw.seek(-1, os.SEEK_END)
                if raw.read(1) != b'\n':
                    raise OSError('incomplete daily CSV, restore from backup')
            with path.open(newline='', encoding='utf-8') as fh:
                reader = csv.DictReader(fh, strict=True)
                if reader.fieldnames != COLUMNS:
                    raise OSError('unexpected daily CSV header')
                for r in reader:
                    ms = int(r['open_ms'])
                    rec = {'open_ms': ms, 'open': float(r['open']), 'high': float(r['high']),
                           'low': float(r['low']), 'close': float(r['close']),
                           'volume': None if r['volume'] == '' else float(r['volume']),
                           'revision': int(r['revision'])}
                    _validate(rec)
                    if (None in r or not r['received_at_utc'] or r['open_time_utc'] != T.iso(ms)
                            or T.day(ms) + '.csv' != path.name
                            or rec['revision'] != (rows[ms]['revision'] + 1 if ms in rows else 1)):
                        raise OSError('invalid daily CSV sequence, inspect backup')
                    rows[ms] = rec
                    if migrate:
                        inventory[path.name]['rows'] += 1
        if migrate and self.dir.exists():
            _publish(manifest, json.dumps({'days': inventory, 'latest': {
                k: v['revision'] for k, v in rows.items()}}).encode())
        return rows

    def _index(self):
        if self._latest is None:
            try:
                self._latest = self._read_all()
            except (csv.Error, KeyError, ValueError, TypeError, OverflowError) as exc:
                raise OSError('invalid daily CSV, inspect backup') from exc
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
        """One batch, one commit point. Never publish speculative revisions."""
        with self.lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            index = self._index()
            staged = {}
            todo = []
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
            if not (self.dir / 'legacy.json').exists():
                _publish(self.dir / 'legacy.json', b'{"days":{},"latest":{}}')
            received = datetime.now(timezone.utc).isoformat(timespec='microseconds')
            by_day: dict[str, list[dict]] = {}
            offsets = {}
            for rec in todo:
                name = T.day(rec['open_ms']) + '.csv'
                by_day.setdefault(name, []).append(rec)
            for name in by_day:
                path = self.dir / name
                if path.is_symlink():
                    raise OSError('unsafe day path')
                offsets[name] = path.stat().st_size if path.exists() else None
            _publish(self.undo, json.dumps(offsets).encode())
            try:
                for name, items in by_day.items():
                    with (self.dir / name).open('a', newline='', encoding='utf-8') as fh:
                        w = csv.writer(fh, lineterminator='\n')
                        if offsets[name] is None:
                            w.writerow(COLUMNS)
                        for r in items:
                            w.writerow([T.iso(r['open_ms']), r['open_ms'], *[repr(r[k]) for k in VALUE_KEYS[:4]],
                                        '' if r['volume'] is None else repr(r['volume']), r['revision'], received])
                        fh.flush()
                        os.fsync(fh.fileno())
                self.undo.unlink()  # process-crash commit point
            except BaseException:
                self._recover()
                raise
            index.update(staged)
            return [dict(r) for r in todo]

    def forget(self, before_ms: int) -> None:
        """Drop the in-memory index for rows removed by retention."""
        with self.lock:
            if self._latest:
                for k in [k for k in self._latest if k < before_ms]:
                    del self._latest[k]

    def write_meta(self, meta: dict) -> None:
        with self.lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            tmp = self.dir / f'series.json.{os.getpid()}.{threading.get_ident()}.tmp'
            tmp.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding='utf-8')
            os.replace(tmp, self.dir / 'series.json')


def _inside(path: Path, root_real: Path) -> bool:
    """Canonical containment: resolves symlinks AND Windows junctions."""
    try:
        return Path(os.path.realpath(path)).is_relative_to(root_real)
    except (OSError, ValueError):
        return False


def cleanup(root: Path, retention_days: int, by_tf: dict | None = None, now: float | None = None,
            managed_only: bool = False) -> list[Path]:
    """Delete ``live/<provider>/<SYMBOL>/<TF>/YYYY-MM-DD.csv`` older than the window.

    Fail-closed: a folder or file is skipped unless its canonical path equals
    the expected path under the canonical ``<root>/live`` (so symlinks and
    junctions pointing elsewhere are never followed). Empty folders are
    removed with ``rmdir`` only. Returns the deleted files.
    """
    live = Path(root) / 'live'
    if not live.is_dir() or live.is_symlink():
        return []
    live_real = Path(os.path.realpath(live))
    today = datetime.fromtimestamp(now if now is not None else time.time(), tz=timezone.utc).date()
    deleted: list[Path] = []
    for tf_dir in live.glob('*/*/*'):
        rel = tf_dir.relative_to(live)
        if tf_dir.name not in T.TIMEFRAMES or not tf_dir.is_dir():
            continue
        if any((live / Path(*rel.parts[:i + 1])).is_symlink() for i in range(len(rel.parts))):
            continue
        if Path(os.path.realpath(tf_dir)) != live_real / rel:   # junction / reparse point
            continue
        if managed_only and (not (tf_dir / 'legacy.json').is_file() or (tf_dir / '.pending.json').exists()):
            continue  # no automatic deletion before verified backup or recovery
        keep = int((by_tf or {}).get(tf_dir.name, retention_days))
        cutoff = today - timedelta(days=keep)
        for f in tf_dir.iterdir():
            m = DAY_FILE.match(f.name)
            if not m or f.is_symlink() or not f.is_file():
                continue
            if Path(os.path.realpath(f)) != live_real / rel / f.name:
                continue
            try:
                file_day = datetime(int(m[1]), int(m[2]), int(m[3])).date()
            except ValueError:
                continue
            if file_day < cutoff:
                if managed_only:
                    _publish(tf_dir / '.expired', b'retained prefix incomplete')
                f.unlink()
                deleted.append(f)
    # Remove folders that are now completely empty (rmdir refuses non-empty ones).
    for pattern in ('*/*/*', '*/*', '*'):
        for d in sorted(live.glob(pattern), reverse=True):
            if d.is_dir() and not d.is_symlink() and _inside(d, live_real) and not any(d.iterdir()):
                d.rmdir()
    return deleted
