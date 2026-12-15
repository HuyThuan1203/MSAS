"""Durable derived-event replay for MSAS V7.1 (lane G4, issues I11/I12).

Two-transaction rule, now with an explicit committed offset:
  1. candle revisions are committed (``SqliteSeriesStore.append``); a trigger numbers each one in
     ``revision_ledger`` inside that same transaction;
  2. ``Derived.commit`` stores the derived events (and internal outbox items) and advances
     ``derived_offsets.processed_seq`` in ONE transaction.
Recovery never reads the event log to decide what is missing: every ledger row above
``processed_seq`` is pending, including superseded revisions, even when ``event_log`` is empty or its
writes failed. Event ids are deterministic, so a replayed commit is idempotent. Nothing here sends a
message: the outbox rows are queue entries; delivery belongs to the notification lane.
"""
from __future__ import annotations

from .sqlite_store import Database, StorageError, _run, commit_derived, now_ms

DERIVED_SIGNAL = 'derived.signal'     # engine record: status new | update | retract
DERIVED_STRUCTURE = 'derived.structure'


def signal_event(series_key: str, rec: dict, seq: int | None = None) -> dict:
    """Event-log entry for one engine signal record (status new/update/retract). The id is the record's own
    deterministic id, so replays and restarts add no duplicate."""
    return {'event_id': f"sig|{rec['id']}", 'series_key': series_key, 'type': DERIVED_SIGNAL,
            'payload': {'record': rec, 'seq': seq}}


class Derived:
    """Pending-revision ledger of a database. Thread-safe through the Database lock."""

    def __init__(self, db: Database):
        self.db = db

    # ---- attach / offsets ------------------------------------------------------
    def attach(self, series_key: str, mode: str = 'baseline') -> int:
        """Put a series under derived replay (idempotent; an existing attachment is not touched).
        ``baseline``: the history stored now is context, only later revisions are pending.
        ``replay_all``: every stored revision is pending (first start of a series that must be analysed)."""
        if mode not in ('baseline', 'replay_all'):
            raise ValueError('attach mode must be baseline or replay_all')

        def work(c):
            return attach_in(c, series_key, mode)
        return _run(self.db, 'attach', work)

    def attached(self, series_key: str) -> bool:
        return bool(self.db.query('SELECT 1 FROM derived_offsets WHERE series_key = ?', (series_key,)))

    def processed_seq(self, series_key: str) -> int:
        rows = self.db.query('SELECT processed_seq FROM derived_offsets WHERE series_key = ?', (series_key,))
        if not rows:
            raise LookupError(f'series {series_key!r} is not attached to derived replay')
        return rows[0][0]

    def head_seq(self, series_key: str) -> int:
        return self.db.query('SELECT COALESCE(MAX(seq), 0) FROM revision_ledger WHERE series_key = ?', (series_key,))[0][0]

    def seq_of(self, series_key: str, open_ms: int, revision: int) -> int | None:
        rows = self.db.query('SELECT seq FROM revision_ledger WHERE series_key = ? AND open_ms = ? AND revision = ?',
                             (series_key, int(open_ms), int(revision)))
        return rows[0][0] if rows else None

    # ---- what is still to do -----------------------------------------------------
    def pending(self, series_key: str, limit: int | None = None) -> list[dict]:
        """Revisions above processed_seq in commit order. ``prior`` is the superseded revision (or None)."""
        done = self.processed_seq(series_key)
        sql = ('SELECT l.seq, r.open_ms, r.revision, r.open, r.high, r.low, r.close, r.volume, r.finality, r.source, '
               'r.received_ms, p.open, p.high, p.low, p.close, p.volume FROM revision_ledger l '
               'JOIN candle_revisions r ON r.series_key = l.series_key AND r.open_ms = l.open_ms AND r.revision = l.revision '
               'LEFT JOIN candle_revisions p ON p.series_key = r.series_key AND p.open_ms = r.open_ms '
               'AND p.revision = r.revision - 1 WHERE l.series_key = ? AND l.seq > ? ORDER BY l.seq')
        args = [series_key, done]
        if limit is not None:
            sql += ' LIMIT ?'
            args.append(int(limit))
        out = []
        for (seq, ms, rev, o, h, lo, c, v, fin, src, rcv, po, ph, pl, pc, pv) in self.db.query(sql, args):
            out.append({'seq': seq, 'open_ms': ms, 'revision': rev, 'open': o, 'high': h, 'low': lo, 'close': c,
                        'volume': v, 'finality': fin, 'source': src, 'received_ms': rcv,
                        'prior': None if rev == 1 or po is None else
                        {'open': po, 'high': ph, 'low': pl, 'close': pc, 'volume': pv, 'revision': rev - 1}})
        return out

    def lag(self, series_key: str) -> dict:
        """Backlog monitor: pending revisions and the age of the oldest."""
        done = self.processed_seq(series_key)
        n, oldest = self.db.query(
            'SELECT COUNT(*), MIN(r.received_ms) FROM revision_ledger l JOIN candle_revisions r '
            'ON r.series_key = l.series_key AND r.open_ms = l.open_ms AND r.revision = l.revision '
            'WHERE l.series_key = ? AND l.seq > ?', (series_key, done))[0]
        return {'pending': n, 'processed_seq': done, 'head_seq': self.head_seq(series_key),
                'oldest_pending_age_ms': None if oldest is None else max(0, now_ms() - oldest)}

    def state_at(self, series_key: str, seq: int) -> list[dict]:
        """Candles as the series stood after ledger sequence ``seq`` (the revision current at that point per
        candle, ascending). With ``processed_seq`` this is exactly the state a derived consumer had built."""
        rows = self.db.query(
            'SELECT r.open_ms, r.open, r.high, r.low, r.close, r.volume, r.revision FROM revision_ledger l '
            'JOIN candle_revisions r ON r.series_key = l.series_key AND r.open_ms = l.open_ms AND r.revision = l.revision '
            'WHERE l.series_key = ? AND l.seq <= ? AND l.seq = (SELECT MAX(m.seq) FROM revision_ledger m '
            'WHERE m.series_key = l.series_key AND m.open_ms = l.open_ms AND m.seq <= ?) ORDER BY r.open_ms',
            (series_key, int(seq), int(seq)))
        return [{'open_ms': ms, 'open': o, 'high': h, 'low': lo, 'close': c, 'volume': v, 'revision': rev}
                for ms, o, h, lo, c, v, rev in rows]

    def replay_plan(self, series_key: str) -> dict:
        """What a restarted consumer must do: rebuild ``base`` (the state it had committed), then feed
        ``pending`` revisions in order (append for revision 1, correct for a later revision)."""
        done = self.processed_seq(series_key)
        return {'processed_seq': done, 'base': self.state_at(series_key, done), 'pending': self.pending(series_key)}

    # ---- commit / replay -----------------------------------------------------------
    def commit(self, series_key: str, events=(), outbox_items=(), handled_seqs=()) -> list[int]:
        """Atomic transaction 2. ``handled_seqs`` advance processed_seq over the contiguous handled prefix."""
        return commit_derived(self.db, series_key, events, outbox_items, None, handled_seqs=list(handled_seqs))

    def replay(self, series_key: str, handler, chunk: int = 100) -> dict:
        """Run ``handler(rev) -> (events, outbox_items)`` for every pending revision, in commit order, and
        commit each chunk (events + outbox + processed_seq) atomically. A handler error or a failed commit
        stops the replay with everything before it durable and everything after it still pending. The handler
        must be deterministic in its ids (a crash re-runs the chunk it was in)."""
        revisions = events_n = 0
        while True:
            batch = self.pending(series_key, limit=max(1, int(chunk)))
            if not batch:
                return {'revisions': revisions, 'events': events_n, 'processed_seq': self.processed_seq(series_key)}
            events, items = [], []
            for rev in batch:
                ev, out = handler(rev)
                events += list(ev or ())
                items += list(out or ())
            before = self.processed_seq(series_key)
            self.commit(series_key, events, items, [r['seq'] for r in batch])
            if self.processed_seq(series_key) <= before:
                raise StorageError('derived replay did not advance')       # never loop silently
            revisions += len(batch)
            events_n += len(events)


def attach_in(c, series_key: str, mode: str = 'baseline') -> int:
    """attach inside an open transaction (the CSV migration uses it in its per-series transaction)."""
    row = c.execute('SELECT processed_seq FROM derived_offsets WHERE series_key = ?', (series_key,)).fetchone()
    if row:
        return row[0]
    head = c.execute('SELECT COALESCE(MAX(seq), 0) FROM revision_ledger WHERE series_key = ?', (series_key,)).fetchone()[0]
    seq = head if mode == 'baseline' else 0
    ts = now_ms()
    if not c.execute('SELECT 1 FROM series WHERE series_key = ?', (series_key,)).fetchone():
        provider, symbol, tf = series_key.split('|', 2)        # storage key; same rows SqliteSeriesStore registers
        c.execute('INSERT OR IGNORE INTO providers(provider_id, created_ms) VALUES (?, ?)', (provider, ts))
        c.execute('INSERT OR IGNORE INTO instruments(provider_id, symbol, created_ms) VALUES (?, ?, ?)', (provider, symbol, ts))
        c.execute('INSERT INTO series(series_key, provider_id, symbol, timeframe, created_ms, updated_ms) '
                  'VALUES (?, ?, ?, ?, ?, ?)', (series_key, provider, symbol, tf, ts, ts))
    c.execute('INSERT INTO derived_offsets(series_key, processed_seq, attach_mode, attached_ms, updated_ms) '
              'VALUES (?, ?, ?, ?, ?)', (series_key, seq, mode, ts, ts))
    return seq


__all__ = ['DERIVED_SIGNAL', 'DERIVED_STRUCTURE', 'Derived', 'attach_in', 'signal_event']
