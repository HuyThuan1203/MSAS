"""Destinations (linked chats) and one-time pairing codes. Codes are hashed at rest, expire in 10 min, single use."""
from __future__ import annotations

import hashlib
import json
import secrets
from pathlib import Path

SCHEMA = Path(__file__).with_name('notify_schema.sql')

CODE_TTL_MS = 600_000
_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'


def hash_code(code: str) -> str:
    return hashlib.sha256(code.strip().upper().encode()).hexdigest()


def destination_for(chat_id, channel='telegram') -> str:
    return f'{channel}:{chat_id}'


class Destinations:
    def __init__(self, db, clock, default_rules=None, allowlist=()):
        self.db, self.clock = db, clock
        self.default_rules = default_rules or {}
        # {channel: chats}; a plain list is the Telegram one
        lists = allowlist if isinstance(allowlist, dict) else {'telegram': allowlist}
        self.allowlist = {ch: {str(c).lower() for c in chats or ()} for ch, chats in lists.items()}
        with db.transaction('notify.schema') as c:
            for stmt in SCHEMA.read_text(encoding='utf-8').split(';\n'):
                if stmt.strip() and not all(l.startswith('--') for l in stmt.strip().splitlines()):
                    c.execute(stmt)

    def allowed(self, chat_id, channel='telegram') -> bool:
        """Empty allowlist = any chat holding a valid pairing code; non-empty = only listed chats."""
        listed = self.allowlist.get(channel)
        return not listed or str(chat_id).lower() in listed

    def upsert(self, chat_id, user_id=None, rules=None, overwrite=False, channel='telegram') -> str:
        """`overwrite` links again (active, not paused). The rules change only when `rules` is given."""
        dest, ts = destination_for(chat_id, channel), self.clock()
        with self.db.transaction('notify.dest') as c:
            if user_id:
                c.execute('INSERT OR IGNORE INTO users(user_id, created_ms) VALUES (?, ?)', (user_id, ts))
            exists = c.execute('SELECT 1 FROM notify_destinations WHERE destination = ?', (dest,)).fetchone()
            if exists and not overwrite:
                return dest
            c.execute('INSERT INTO notify_destinations(destination, user_id, channel, chat_id, rules, created_ms, updated_ms) '
                      'VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(destination) DO UPDATE SET '
                      + ('rules = excluded.rules, ' if rules else '') +
                      "state = 'active', paused = 0, updated_ms = excluded.updated_ms",
                      (dest, user_id, channel, str(chat_id), json.dumps(rules or self.default_rules), ts, ts))
        return dest

    def get(self, destination) -> dict | None:
        rows = self.db.query('SELECT destination, user_id, chat_id, rules, paused, state, channel FROM notify_destinations '
                             'WHERE destination = ?', (destination,))
        return self._row(rows[0]) if rows else None

    def active(self) -> list[dict]:
        return [self._row(r) for r in self.db.query(
            "SELECT destination, user_id, chat_id, rules, paused, state, channel FROM notify_destinations WHERE state = 'active'")]

    @staticmethod
    def _row(r) -> dict:
        return {'destination': r[0], 'user_id': r[1], 'chat_id': r[2], 'rules': json.loads(r[3]),
                'paused': bool(r[4]), 'state': r[5], 'channel': r[6]}

    def _set(self, destination, **cols):
        sets = ', '.join(f'{k} = ?' for k in cols)
        with self.db.transaction('notify.dest') as c:
            c.execute(f'UPDATE notify_destinations SET {sets}, updated_ms = ? WHERE destination = ?',
                      (*cols.values(), self.clock(), destination))

    def set_rules(self, destination, rules: dict):
        self._set(destination, rules=json.dumps(rules))

    def set_paused(self, destination, paused: bool):
        self._set(destination, paused=int(paused))

    def unlink(self, destination):
        """Revoke: no further sends; pending outbox rows are dead-lettered by the Notifier."""
        self._set(destination, state='unlinked')
        with self.db.transaction('notify.unlink') as c:
            c.execute("UPDATE notification_outbox SET state = 'dead', last_error = 'destination unlinked', updated_ms = ? "
                      "WHERE destination = ? AND state = 'pending'", (self.clock(), destination))


class Pairing:
    def __init__(self, db, destinations: Destinations, clock, ttl_ms=CODE_TTL_MS):
        self.db, self.dest, self.clock, self.ttl_ms = db, destinations, clock, ttl_ms

    def create(self, user_id: str, bound_to: str = '') -> str:
        """Returns the plaintext code ONCE; only its sha256 is stored. `bound_to` (a destination id): the code links only that one,
        so a code mailed to one address proves that address and no other."""
        code = ''.join(secrets.choice(_ALPHABET) for _ in range(8))
        ts = self.clock()
        with self.db.transaction('notify.pair') as c:
            c.execute('INSERT OR IGNORE INTO users(user_id, created_ms) VALUES (?, ?)', (user_id, ts))
            c.execute('INSERT INTO notify_pairing(code_hash, user_id, expires_ms, created_ms) VALUES (?, ?, ?, ?)',
                      (hash_code(bound_to + code), user_id, ts + self.ttl_ms, ts))
        return code

    def redeem(self, code: str, chat_id, channel='telegram', bound=False) -> str | None:
        """Link chat_id to the code's user; returns the destination or None (bad/expired/used/not allowed)."""
        code = (code or '').strip().upper()
        if not self.dest.allowed(chat_id, channel) or len(code) != 8 or not set(code) <= set(_ALPHABET):   # never `email:<address><code>`
            return None
        h, ts = hash_code((destination_for(chat_id, channel) if bound else '') + code), self.clock()
        with self.db.transaction('notify.redeem') as c:
            cur = c.execute('UPDATE notify_pairing SET used_ms = ? WHERE code_hash = ? AND used_ms IS NULL '
                            'AND expires_ms > ?', (ts, h, ts))
            if cur.rowcount != 1:
                return None
            user = c.execute('SELECT user_id FROM notify_pairing WHERE code_hash = ?', (h,)).fetchone()[0]
        return self.dest.upsert(chat_id, user, overwrite=True, channel=channel)
