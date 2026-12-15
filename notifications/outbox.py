"""Durable notifier: on_signal() only INSERTs into notification_outbox; a worker (run_once) sends.

Delivery semantics (see docs/v7/TELEGRAM_SETUP.md): at-least-once with an explicit `uncertain` state.
Exactly-once is NOT promised: a crash/timeout after the request left the process makes the outcome
unknown, so the row is parked as `uncertain` and is never resent automatically."""
from __future__ import annotations

import json
import logging
import random
import threading
import time
from collections import deque
from datetime import datetime

from market_gateway.db.sqlite_store import Outbox, now_ms

from .pairing import Destinations
from .rules import Rules
from .telegram import TransportError, escape_mdv2, redact

log = logging.getLogger('msas.notify')
CORRECTIONS = ('update', 'retract')
LIVE_STATES = ('sent', 'uncertain', 'pending', 'sending')


def wall_ms() -> int:
    return int(time.time() * 1000)


def _close_ms(rec: dict):
    try:
        return int(datetime.fromisoformat(rec['candle']['close_utc'].replace('Z', '+00:00')).timestamp() * 1000)
    except (KeyError, ValueError, TypeError):
        return None


class RateLimiter:
    """Per chat: min interval 1/rate_per_sec; group chats (negative id) also max 20 per rolling minute."""

    def __init__(self, rate_per_sec=1.0, group_per_min=20):
        self.interval = 1000.0 / float(rate_per_sec) if float(rate_per_sec) > 0 else 0.0  # 0 = unlimited
        self.group_per_min = group_per_min
        self.last: dict[str, float] = {}
        self.window: dict[str, deque] = {}
        self.blocked: dict[str, float] = {}

    def wait_ms(self, chat, now) -> int:
        chat, w = str(chat), 0.0
        w = max(w, self.blocked.get(chat, 0) - now)
        if chat in self.last:
            w = max(w, self.last[chat] + self.interval - now)
        if chat.startswith('-'):
            win = self.window.setdefault(chat, deque())
            while win and win[0] <= now - 60_000:
                win.popleft()
            if len(win) >= self.group_per_min:
                w = max(w, win[0] + 60_000 - now)
        return int(max(0, w) + (1 if w > 0 else 0))

    def record(self, chat, now):
        chat = str(chat)
        self.last[chat] = now
        if chat.startswith('-'):
            self.window.setdefault(chat, deque()).append(now)

    def block(self, chat, until):
        self.blocked[str(chat)] = until


class Notifier:
    def __init__(self, db, transport, destinations: Destinations, clock=wall_ms, rate_per_chat_per_sec=1.0,
                 group_per_min=20, max_attempts=6, backoff_base_ms=2000, backoff_cap_ms=300_000,
                 max_age_timeframes=2, lease_ms=120_000, image_hook=None, rng=None):
        self.db, self.transport, self.dest, self.clock = db, transport, destinations, clock
        self.outbox = Outbox(db)
        self.limiter = RateLimiter(rate_per_chat_per_sec, group_per_min)
        self.max_attempts, self.backoff_base_ms, self.backoff_cap_ms = max_attempts, backoff_base_ms, backoff_cap_ms
        self.max_age_timeframes, self.lease_ms = max_age_timeframes, lease_ms
        self.image_hook = image_hook  # optional record -> bytes|None; failures never affect the text alert
        self.rng = rng or random.Random()
        self.stats = {'enqueued': 0, 'dropped': 0, 'stale': 0, 'sent': 0}
        self._stop = threading.Event()
        self.thread: threading.Thread | None = None

    # ---- ingestion side: DB insert only -------------------------------------------
    def stale(self, rec: dict, now: int) -> bool:
        mins = (rec.get('timeframe') or {}).get('minutes')
        close = _close_ms(rec)
        if not mins or close is None:
            return False
        return now - close > self.max_age_timeframes * int(mins) * 60_000

    def _original(self, destination, rec, before=None):
        """(state, message_ref) of the message `rec` corrects. The exact id if that message can have reached the
        user; otherwise the latest one about the same signal that can. The exact one may be unknown (the engine
        forgets the id of an update over a restart) or dead (all attempts failed) while the alert before it was read."""
        rows = self.db.query('SELECT state, message_ref FROM notification_outbox WHERE destination = ? AND '
                             'event_id = ? AND id < ? ORDER BY revision DESC LIMIT 1',
                             (destination, rec['supersedes'], before or 2**62))
        if rows and rows[0][0] in LIVE_STATES:
            return rows[0]
        last = self._latest(destination, rec, before)
        return last[:2] if last and last[2]['status'] != 'retract' else None

    def _latest(self, destination, rec, before=None):
        """(state, message_ref, record, row id) of the newest other message about the same signal that is not dead, or None.
        `before`: only outbox rows older than this id."""
        if not rec.get('dedupe_key'):
            return None
        rows = self.db.query("SELECT state, message_ref, payload, id FROM notification_outbox WHERE destination = ? AND "
                             "event_id <> ? AND json_extract(payload, '$.record.dedupe_key') = ? AND id < ? "
                             f"AND state IN ({','.join('?' * len(LIVE_STATES))}) ORDER BY id DESC LIMIT 1",
                             (destination, rec['id'], rec['dedupe_key'], before or 2**62, *LIVE_STATES))
        return (rows[0][0], rows[0][1], json.loads(rows[0][2])['record'], rows[0][3]) if rows else None

    def _revision(self, destination, rec) -> int:
        """0, so the same record is never sent twice, unless the user's last word on this signal is the opposite:
        a signal that came back after its retraction, or the retraction of one that came back."""
        last = self._latest(destination, rec)
        if not last or (last[2]['status'] == 'retract') == (rec.get('status', 'new') == 'retract'):
            return 0
        newest = self.db.query('SELECT MAX(id), COUNT(*) FROM notification_outbox WHERE destination = ? AND '
                               'event_id = ?', (destination, rec['id']))[0]
        # _latest skips this record itself: if this record is the newer of the two, it is a plain repeat.
        return newest[1] if newest[1] and newest[0] < last[3] else 0

    def _already_told(self, destination, rec) -> bool:
        """A signal replayed as new after a restart, whose corrected form was already sent under another id."""
        last = self._latest(destination, rec)
        return bool(last and last[2]['status'] != 'retract'
                    and all(last[2].get(k) == rec.get(k) for k in ('signal', 'levels', 'trend')))

    def on_signal(self, entry: dict) -> int:
        """Signal listener. Returns number of outbox rows requested. Never raises into ingestion."""
        try:
            return self._on_signal(entry)
        except Exception as exc:  # noqa: BLE001
            log.warning('notify enqueue failed: %s', redact(f'{type(exc).__name__}: {exc}'))
            return 0

    def _on_signal(self, entry) -> int:
        rec, now, n = entry['record'], self.clock(), 0
        status = rec.get('status', 'new')
        for d in self.dest.active():
            dest, bypass, due = d['destination'], False, now
            sup = rec.get('supersedes')
            if status in CORRECTIONS and sup:
                orig = self._original(dest, rec)
                if orig and orig[0] in LIVE_STATES:
                    bypass = True            # a correction of something we sent is always delivered
                elif status == 'retract':
                    self.stats['dropped'] += 1
                    continue                 # nothing was sent for it: nothing to retract
            elif self._already_told(dest, rec):
                self.stats['dropped'] += 1
                continue
            if not bypass:
                if d['paused'] or self.stale(rec, now):
                    self.stats['stale' if not d['paused'] else 'dropped'] += 1
                    continue
                action, extra = Rules.from_dict(d['rules']).decide(rec, now)
                if action == 'drop':
                    self.stats['dropped'] += 1
                    continue
                if action == 'defer':
                    due = extra
            payload = {'record': rec, 'key': entry.get('key'), 'bypass': bypass, 'enq_ms': now}
            self.outbox.enqueue(dest, rec['id'], self._revision(dest, rec), payload, next_attempt_ms=due)
            n += 1
        self.stats['enqueued'] += n
        return n

    # ---- worker side -----------------------------------------------------------------
    def recover(self, lease_ms=None) -> int:
        """Rows stuck in `sending` (process died mid-send) become `uncertain`, never auto-resent."""
        lease = self.lease_ms if lease_ms is None else lease_ms
        rows = self.db.query("SELECT id FROM notification_outbox WHERE state = 'sending' AND updated_ms <= ?",
                             (now_ms() - lease,))
        for (i,) in rows:
            self.outbox.mark_uncertain(i, 'process died while sending; delivery unknown')
        return len(rows)

    def _defer(self, item_id, until, why=''):
        with self.db.transaction('notify.defer') as c:  # not a failed attempt: give the attempt back
            c.execute("UPDATE notification_outbox SET state = 'pending', attempts = attempts - 1, "
                      'next_attempt_ms = ?, updated_ms = ? WHERE id = ? AND state = ?', (int(until), now_ms(), item_id, 'sending'))

    def _backoff(self, attempts) -> int:
        base = min(self.backoff_cap_ms, self.backoff_base_ms * (2 ** max(0, attempts - 1)))
        return int(base * (0.8 + 0.4 * self.rng.random()))

    def run_once(self, now=None, limit=100) -> int:
        now = self.clock() if now is None else now
        self.recover()
        sent = 0
        for item in self.outbox.claim_due(now, limit):
            if item and self._deliver(item, now):
                sent += 1
        return sent

    def _deliver(self, it, now) -> bool:
        oid, rec = it['id'], it['payload']['record']
        d = self.dest.get(it['destination'])
        if d is None or d['state'] != 'active':
            self.outbox.mark_dead(oid, 'destination unlinked')
            return False
        chat = d['chat_id']
        wait = self.limiter.wait_ms(chat, now)
        if wait > 0:
            self._defer(oid, now + wait)
            return False
        reply_to = None
        if rec['status'] in CORRECTIONS and rec.get('supersedes'):
            orig = self._original(it['destination'], rec, oid)
            if orig and orig[0] in ('pending', 'sending'):
                self._defer(oid, now + 1000)   # original not out yet: keep order, reply once it has a message id
                return False
            if rec['status'] == 'retract' and not (orig and orig[0] in LIVE_STATES):
                self.outbox.mark_dead(oid, 'the alert it takes back was never delivered')
                return False
            reply_to = orig[1] if orig and orig[0] == 'sent' else None
        rules = Rules.from_dict(d['rules'])
        lang = rules.language
        t = rec['text'].get(lang) or rec['text']['en']
        text = t.get('long') or t['short']
        pm = rules.parse_mode
        if pm == 'MarkdownV2':
            text = escape_mdv2(text)
        self.limiter.record(chat, now)
        try:
            ref = self.transport.send(chat, text, reply_to=reply_to, parse_mode=pm)
        except TransportError as e:
            self._failed(it, d, e, now)
            return False
        except Exception as e:  # noqa: BLE001 - unknown failure: delivery state unknown
            self.outbox.mark_uncertain(oid, redact(f'{type(e).__name__}: {e}'))
            return False
        try:
            self.outbox.mark_sent(oid, ref)
        except Exception as e:  # noqa: BLE001 - row stays `sending`; recover() parks it as uncertain
            log.error('sent but could not mark row %s: %s', oid, redact(e))
            return True
        self.stats['sent'] += 1
        self._image(chat, rec, ref)
        return True

    def _failed(self, it, d, e: TransportError, now):
        oid, detail = it['id'], redact(e.detail)
        if e.kind == 'rate_limited':
            until = now + int((e.retry_after or 1) * 1000) + 50
            self.limiter.block(d['chat_id'], until)
            self.outbox.mark_retry(oid, until, f'429 retry_after={e.retry_after}')
        elif e.kind == 'retry':
            if it['attempts'] >= self.max_attempts:
                self.outbox.mark_dead(oid, f'max attempts: {detail}')
            else:
                self.outbox.mark_retry(oid, now + self._backoff(it['attempts']), detail)
        elif e.kind == 'uncertain':
            self.outbox.mark_uncertain(oid, detail)
        elif e.kind == 'blocked':
            self.outbox.mark_dead(oid, f'bot blocked: {detail}')
            self.dest.unlink(it['destination'])
        else:
            self.outbox.mark_dead(oid, detail)

    def _image(self, chat, rec, reply_to):
        if not self.image_hook or not hasattr(self.transport, 'send_photo'):
            return
        try:
            img = self.image_hook(rec)
            if img:
                self.transport.send_photo(chat, img, reply_to=reply_to)
        except Exception as e:  # noqa: BLE001 - image is best effort, text already delivered
            log.info('image skipped: %s', redact(e))

    # ---- operator tools ----------------------------------------------------------------
    def uncertain_items(self) -> list:
        return [self.outbox.get(i) for (i,) in self.db.query("SELECT id FROM notification_outbox WHERE state = 'uncertain'")]

    def resolve_uncertain(self, item_id, action, message_ref=None):
        """Operator decision after checking the chat: 'sent' (it arrived), 'resend' (it did not), 'dead'."""
        state = {'sent': 'sent', 'resend': 'pending', 'dead': 'dead'}[action]
        with self.db.transaction('notify.resolve') as c:
            c.execute("UPDATE notification_outbox SET state = ?, message_ref = COALESCE(?, message_ref), "
                      "next_attempt_ms = ?, updated_ms = ? WHERE id = ? AND state = 'uncertain'",
                      (state, message_ref, self.clock(), now_ms(), item_id))

    def pending_count(self, destination) -> int:
        return self.db.query("SELECT COUNT(*) FROM notification_outbox WHERE destination = ? AND state IN "
                             "('pending', 'sending')", (destination,))[0][0]

    # ---- worker thread -------------------------------------------------------------------
    def start_worker(self, interval=0.5):
        if self.thread and self.thread.is_alive():
            return
        self._stop.clear()

        def loop():
            while not self._stop.is_set():
                try:
                    self.run_once()
                except Exception as exc:  # noqa: BLE001
                    log.warning('notify worker error: %s', redact(f'{type(exc).__name__}: {exc}'))
                self._stop.wait(interval)
        self.thread = threading.Thread(target=loop, name='msas-notify-worker', daemon=True)
        self.thread.start()

    def stop(self, timeout=5.0):
        self._stop.set()
        if self.thread:
            self.thread.join(timeout)
