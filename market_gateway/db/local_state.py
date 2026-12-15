"""Single-user desktop state in SQLite: settings, watchlists, gap ranges (lane G4, issue I15).

Local contract: ONE implicit user, ``local``. There is no account, device or sign-in here. The mobile
tables (``devices``, ``alert_rules``, ``subscriptions``) stay in the schema untouched and are DEFERRED:
nothing in this module reads or writes them. A value lives in exactly one place: once a key is in
``user_settings`` the database is its source of truth, and a browser keeps at most a cache that the
server value overwrites (``import_prefs`` copies the V6 localStorage blob in only when the key is absent).
Secrets never belong here: keys that look like credentials are refused.
"""
from __future__ import annotations

import json
import re
import sqlite3

from .. import timeframes as T
from .sqlite_store import Database, StorageError, _dumps, _run, now_ms

USER = 'local'
KEY = re.compile(r'^[a-z][a-z0-9_.-]{0,63}$')
SECRET = re.compile(r'token|secret|password|passwd|api[_-]?key|credential', re.I)
MAX_VALUE_BYTES = 64 * 1024
MAX_SETTINGS = 200
MAX_WATCHLISTS = 50
MAX_ITEMS = 500
PREFS_KEY = 'prefs.v1'


def _clean_items(items) -> list[dict]:
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        raise ValueError(f'watchlist items must be a list of at most {MAX_ITEMS}')
    out, seen = [], set()
    for it in items:
        if not isinstance(it, dict) or set(it) - {'provider', 'symbol', 'timeframe'} or not (
                isinstance(it.get('provider'), str) and isinstance(it.get('symbol'), str)):
            raise ValueError('watchlist item must be {provider, symbol[, timeframe]}')
        tf = it.get('timeframe')
        if tf is not None and tf not in T.TIMEFRAMES:
            raise ValueError(f'unknown timeframe {tf!r}')
        if not (1 <= len(it['provider']) <= 64 and 1 <= len(it['symbol']) <= 64):
            raise ValueError('provider/symbol length')
        key = (it['provider'], it['symbol'], tf)
        if key in seen:
            raise ValueError(f'duplicate watchlist item {key}')
        seen.add(key)
        out.append({k: it[k] for k in ('provider', 'symbol', 'timeframe') if it.get(k) is not None})
    return out


def _name(name) -> str:
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 64:
        raise ValueError('watchlist name must be 1..64 characters')
    return name.strip()


class LocalState:
    def __init__(self, db: Database):
        self.db = db

    def _user(self, c) -> None:
        c.execute('INSERT OR IGNORE INTO users(user_id, display_name, created_ms) VALUES (?, ?, ?)',
                  (USER, 'Local user', now_ms()))

    def _write(self, point, fn):
        def work(c):
            self._user(c)
            return fn(c)
        return self._user_free(point, work)

    # ---- settings ---------------------------------------------------------------
    def set_setting(self, key: str, value) -> None:
        if not isinstance(key, str) or not KEY.match(key) or SECRET.search(key):
            raise ValueError(f'invalid setting key {key!r}')
        blob = _dumps(value)                       # rejects NaN/Infinity; sorted, compact, stable
        if len(blob.encode('utf-8')) > MAX_VALUE_BYTES:
            raise ValueError('setting value too large')

        def work(c):
            if not c.execute('SELECT 1 FROM user_settings WHERE user_id = ? AND key = ?', (USER, key)).fetchone() and \
                    c.execute('SELECT COUNT(*) FROM user_settings WHERE user_id = ?', (USER,)).fetchone()[0] >= MAX_SETTINGS:
                raise ValueError('too many settings')
            c.execute('INSERT INTO user_settings(user_id, key, value, updated_ms) VALUES (?, ?, ?, ?) '
                      'ON CONFLICT(user_id, key) DO UPDATE SET value = excluded.value, updated_ms = excluded.updated_ms',
                      (USER, key, blob, now_ms()))
        self._write('settings', work)

    def get_setting(self, key: str, default=None):
        rows = self.db.query('SELECT value FROM user_settings WHERE user_id = ? AND key = ?', (USER, key))
        return json.loads(rows[0][0]) if rows else default

    def settings(self) -> dict:
        return {k: json.loads(v) for k, v in self.db.query(
            'SELECT key, value FROM user_settings WHERE user_id = ? ORDER BY key', (USER,))}

    def delete_setting(self, key: str) -> bool:
        return bool(self._write('settings', lambda c: c.execute(
            'DELETE FROM user_settings WHERE user_id = ? AND key = ?', (USER, key)).rowcount))

    def import_prefs(self, blob) -> bool:
        """One-time copy of the V6 ``localStorage["msas.prefs.v1"]`` object. Does nothing (False) when the
        key already exists: the database value wins, there is no merge and no second source of truth."""
        if not isinstance(blob, dict) or blob.get('v') != 1 or not isinstance(blob.get('layers'), dict):
            raise ValueError('not a msas.prefs.v1 object')
        layers = {k: v for k, v in blob['layers'].items() if isinstance(k, str) and isinstance(v, bool)}
        if self.get_setting(PREFS_KEY) is not None:
            return False
        self.set_setting(PREFS_KEY, {'v': 1, 'layers': layers})
        return True

    # ---- watchlists ---------------------------------------------------------------
    def _wl(self, row) -> dict:
        return {'id': row[0], 'name': row[1], 'items': json.loads(row[2]), 'created_ms': row[3]}

    def create_watchlist(self, name: str, items=()) -> int:
        name, items = _name(name), _clean_items(list(items))

        def work(c):
            if c.execute('SELECT COUNT(*) FROM watchlists WHERE user_id = ?', (USER,)).fetchone()[0] >= MAX_WATCHLISTS:
                raise ValueError('too many watchlists')
            return c.execute('INSERT INTO watchlists(user_id, name, items, created_ms) VALUES (?, ?, ?, ?)',
                             (USER, name, _dumps(items), now_ms())).lastrowid
        return self._write('watchlist', work)

    def watchlist(self, watchlist_id: int) -> dict | None:
        rows = self.db.query('SELECT watchlist_id, name, items, created_ms FROM watchlists '
                             'WHERE user_id = ? AND watchlist_id = ?', (USER, int(watchlist_id)))
        return self._wl(rows[0]) if rows else None

    def watchlists(self) -> list[dict]:
        return [self._wl(r) for r in self.db.query(
            'SELECT watchlist_id, name, items, created_ms FROM watchlists WHERE user_id = ? ORDER BY watchlist_id', (USER,))]

    def update_watchlist(self, watchlist_id: int, name: str | None = None, items=None) -> dict:
        name = None if name is None else _name(name)
        items = None if items is None else _clean_items(list(items))

        def work(c):
            row = c.execute('SELECT name, items FROM watchlists WHERE user_id = ? AND watchlist_id = ?',
                            (USER, int(watchlist_id))).fetchone()
            if row is None:
                raise KeyError(watchlist_id)
            c.execute('UPDATE watchlists SET name = ?, items = ? WHERE user_id = ? AND watchlist_id = ?',
                      (row[0] if name is None else name, row[1] if items is None else _dumps(items), USER, int(watchlist_id)))
        self._write('watchlist', work)
        return self.watchlist(watchlist_id)

    def delete_watchlist(self, watchlist_id: int) -> bool:
        return bool(self._write('watchlist', lambda c: c.execute(
            'DELETE FROM watchlists WHERE user_id = ? AND watchlist_id = ?', (USER, int(watchlist_id))).rowcount))

    # ---- gaps --------------------------------------------------------------------
    def record_gap(self, series_key: str, first_missing_ms: int, last_missing_ms: int) -> None:
        """Open gap range (idempotent on series_key + first_missing_ms; a repeat only widens last_missing_ms)."""
        first, last = int(first_missing_ms), int(last_missing_ms)
        if last < first:
            raise ValueError('gap end before start')

        def work(c):
            if not c.execute('SELECT 1 FROM series WHERE series_key = ?', (series_key,)).fetchone():
                raise ValueError(f'unknown series {series_key!r}')
            c.execute('INSERT INTO gaps(series_key, first_missing_ms, last_missing_ms, detected_ms) VALUES (?, ?, ?, ?) '
                      'ON CONFLICT(series_key, first_missing_ms) DO UPDATE SET last_missing_ms = '
                      'MAX(last_missing_ms, excluded.last_missing_ms), resolved_ms = NULL', (series_key, first, last, now_ms()))
        self._user_free('gaps', work)

    def _user_free(self, point, fn):
        try:
            return _run(self.db, point, fn)
        except StorageError as exc:        # a violated constraint is a caller error, not a storage failure
            if isinstance(exc.__cause__, sqlite3.IntegrityError):
                raise ValueError(f'constraint failed: {exc.__cause__}') from exc
            raise

    def resolve_gap(self, series_key: str, first_missing_ms: int) -> bool:
        return bool(self._user_free('gaps', lambda c: c.execute(
            'UPDATE gaps SET resolved_ms = ? WHERE series_key = ? AND first_missing_ms = ? AND resolved_ms IS NULL',
            (now_ms(), series_key, int(first_missing_ms))).rowcount))

    def sync_gaps(self, series_key: str, ranges) -> dict:
        """Make the open gap set of a series equal to ``ranges`` [(first, last), ...]: new ones are recorded,
        open ones no longer listed are resolved. Resolved history is kept. Returns counts."""
        want = {int(a): int(b) for a, b in ranges}
        if any(b < a for a, b in want.items()):
            raise ValueError('gap end before start')

        def work(c):
            if not c.execute('SELECT 1 FROM series WHERE series_key = ?', (series_key,)).fetchone():
                raise ValueError(f'unknown series {series_key!r}')
            ts = now_ms()
            have = {a for (a,) in c.execute('SELECT first_missing_ms FROM gaps WHERE series_key = ? AND resolved_ms IS NULL',
                                            (series_key,))}
            for a in sorted(have - set(want)):
                c.execute('UPDATE gaps SET resolved_ms = ? WHERE series_key = ? AND first_missing_ms = ?', (ts, series_key, a))
            for a, b in sorted(want.items()):
                c.execute('INSERT INTO gaps(series_key, first_missing_ms, last_missing_ms, detected_ms) VALUES (?, ?, ?, ?) '
                          'ON CONFLICT(series_key, first_missing_ms) DO UPDATE SET last_missing_ms = excluded.last_missing_ms, '
                          'resolved_ms = NULL', (series_key, a, b, ts))
            return {'opened': len(set(want) - have), 'resolved': len(have - set(want)), 'open': len(want)}
        return self._user_free('gaps', work)

    def gaps(self, series_key: str | None = None, open_only: bool = True) -> list[dict]:
        sql = 'SELECT series_key, first_missing_ms, last_missing_ms, detected_ms, resolved_ms FROM gaps WHERE 1 = 1'
        args = []
        if series_key is not None:
            sql += ' AND series_key = ?'
            args.append(series_key)
        if open_only:
            sql += ' AND resolved_ms IS NULL'
        return [dict(zip(('series_key', 'first_missing_ms', 'last_missing_ms', 'detected_ms', 'resolved_ms'), r))
                for r in self.db.query(sql + ' ORDER BY series_key, first_missing_ms', args)]


__all__ = ['USER', 'LocalState', 'PREFS_KEY']
