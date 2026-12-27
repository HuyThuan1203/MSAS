"""Durable notifier: on_signal() only INSERTs into notification_outbox; one worker per channel sends.

A channel (telegram, email, zalo) owns the rows 'channel:...': it claims them one at a time and nobody else does, so a channel that
hangs, is refused or is not configured never delays, reorders or drops the messages of another. A failure of the whole channel
(no connection, wrong password, quota used up) puts the channel on HOLD: rows stay pending, no attempt is counted.

Expiry: a new alert that could not be sent within max(max_age_timeframes x timeframe, 15 min) after its candle closed (or after quiet
hours ended) becomes `dead` with the reason "expired". It is never sent late as if it were new, and never disappears silently.
A correction of a message that was delivered does not expire.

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
CHANNELS = ('telegram', 'email', 'zalo')
MIN_DELIVERY_AGE_MS = 15 * 60_000      # an M1 alert still survives a short network failure
EXPIRE_EVERY_MS = 10_000
# How long a hold lasts before ONE message tries again. Unreachable: 2 s doubling to 5 min.
HOLD_MS = {('zalo', 'quota'): 6 * 3_600_000, 'quota': 3_600_000, 'auth': 3_600_000}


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
        # A time ahead of `now` was noted before the PC clock was set back: it no longer counts.
        since, until = self.blocked.get(chat, (0, 0))
        if since <= now:
            w = max(w, until - now)
        if self.last.get(chat, now + 1) <= now:
            w = max(w, self.last[chat] + self.interval - now)
        if chat.startswith('-'):
            win = self.window.setdefault(chat, deque())
            while win and not now - 60_000 < win[0] <= now:
                win.popleft()
            if len(win) >= self.group_per_min:
                w = max(w, win[0] + 60_000 - now)
        return int(max(0, w) + (1 if w > 0 else 0))

    def record(self, chat, now):
        chat = str(chat)
        self.last[chat] = now
        if chat.startswith('-'):
            self.window.setdefault(chat, deque()).append(now)

    def block(self, chat, now, until):
        self.blocked[str(chat)] = (now, until)


class Channel:
    """Runtime state of one channel. Only its worker (and the owner's test message) writes it."""

    def __init__(self, name, transport, limiter):
        self.name, self.transport, self.limiter = name, transport, limiter
        self.hold_reason = None          # unreachable | auth | quota
        self.hold_since = self.hold_until = 0
        self.failures = 0
        self.last_error = self.last_error_ms = self.last_ok_ms = self.poll_error = None
        self.next_expire = 0

    def held(self, now) -> bool:
        return self.hold_since <= now < self.hold_until      # a PC clock set back ends the hold

    def ok(self, now):
        if self.hold_reason:
            log.info('notify %s: channel works again', self.name)
        self.hold_reason, self.hold_until, self.failures, self.last_ok_ms = None, 0, 0, now

    def error(self, now, e: TransportError):
        self.last_error, self.last_error_ms = redact(f'{e.reason or e.kind}: {e.detail}'), now

    def hold(self, now, e: TransportError, base_ms):
        reason = e.reason or 'unreachable'
        self.failures += 1
        wait = HOLD_MS.get((self.name, reason)) or HOLD_MS.get(reason) or min(300_000, base_ms * 2 ** min(self.failures - 1, 10))
        if reason != self.hold_reason:
            log.warning('notify %s: channel on hold (%s): %s', self.name, reason, redact(e.detail))
        self.hold_reason, self.hold_since, self.hold_until = reason, now, now + int(wait)
        self.error(now, e)


class Notifier:
    def __init__(self, db, transport, destinations: Destinations, clock=wall_ms, rate_per_chat_per_sec=1.0,
                 group_per_min=20, max_attempts=6, backoff_base_ms=2000, backoff_cap_ms=300_000,
                 max_age_timeframes=2, lease_ms=120_000, image_hook=None, rng=None):
        # `transport`: {channel: transport}; a single transport is the Telegram one. `rate_per_chat_per_sec`: number or {channel: number}
        transports = transport if isinstance(transport, dict) else {'telegram': transport}
        rate = rate_per_chat_per_sec if isinstance(rate_per_chat_per_sec, dict) else dict.fromkeys(CHANNELS, rate_per_chat_per_sec)
        self.db, self.dest, self.clock = db, destinations, clock
        self.outbox = Outbox(db)
        self.channels = {c: Channel(c, transports.get(c), RateLimiter(rate.get(c, 1.0), group_per_min if c == 'telegram' else 10**9))
                         for c in CHANNELS}
        self.default_series: frozenset = frozenset()   # keys of the autostart series: what an empty watchlist means (none = every series)
        self.max_attempts, self.backoff_base_ms, self.backoff_cap_ms = max_attempts, backoff_base_ms, backoff_cap_ms
        self.max_age_timeframes, self.lease_ms = max_age_timeframes, lease_ms
        self.image_hook = image_hook  # optional record -> bytes|None; failures never affect the text alert
        self.rng = rng or random.Random()
        self.stats = {'enqueued': 0, 'dropped': 0, 'stale': 0, 'sent': 0, 'expired': 0}
        self.own_db = None              # a database this notifier's owner has to close (app/server.py)
        self._stop = threading.Event()
        self.threads: list[threading.Thread] = []
        self.background: list = []      # extra (name, function(stop event)) loops started with the workers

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

    def _told_from_another_venue(self, destination, entry, rec) -> bool:
        """The same followed series fell back to another exchange, and its newest candles gave the alert already sent once more."""
        venue, bar, signal = str(rec.get('dedupe_key') or '').partition('|')
        if not (bar and entry.get('key')):
            return False
        return bool(self.db.query(
            "SELECT 1 FROM notification_outbox WHERE destination = ? AND json_extract(payload, '$.key') = ? AND "
            "json_extract(payload, '$.record.dedupe_key') LIKE '%' || ? AND json_extract(payload, '$.record.dedupe_key') NOT LIKE ? || '%' AND "
            "json_extract(payload, '$.record.signal.direction') IS ? AND json_extract(payload, '$.record.status') <> 'retract' "
            f"AND state IN ({','.join('?' * len(LIVE_STATES))}) LIMIT 1",
            (destination, entry['key'], bar + signal, venue + bar, (rec.get('signal') or {}).get('direction'), *LIVE_STATES)))

    def on_signal(self, entry: dict) -> int:
        """Signal listener. Returns number of outbox rows requested. Never raises into ingestion."""
        try:
            return self._on_signal(entry)
        except Exception as exc:  # noqa: BLE001
            log.warning('notify enqueue failed: %s', redact(f'{type(exc).__name__}: {exc}'))
            return 0

    def _on_signal(self, entry) -> int:
        rec, now, n = entry['record'], self.clock(), 0
        for d in self.dest.active():
            try:
                n += self._enqueue(d, entry, rec, now)
            except Exception as exc:  # noqa: BLE001 - one destination must not cost the others their alert
                log.warning('notify enqueue failed (%s): %s', d['channel'], redact(f'{type(exc).__name__}: {exc}'))
        self.stats['enqueued'] += n
        return n

    def _enqueue(self, d, entry, rec, now) -> int:
        dest, bypass, due, status = d['destination'], False, now, rec.get('status', 'new')
        if status in CORRECTIONS and rec.get('supersedes'):
            orig = self._original(dest, rec)
            if orig and orig[0] in LIVE_STATES:
                bypass = True            # a correction of something we sent is always delivered
            elif status == 'retract':
                self.stats['dropped'] += 1
                return 0                 # nothing was sent for it: nothing to retract
        elif self._already_told(dest, rec) or self._told_from_another_venue(dest, entry, rec):
            self.stats['dropped'] += 1
            return 0
        if not bypass:
            if d['paused'] or self.stale(rec, now):
                self.stats['stale' if not d['paused'] else 'dropped'] += 1
                return 0
            rules, key = Rules.from_dict(d['rules']), str(entry.get('key') or '')
            if not rules.watchlist and self.default_series and key not in self.default_series:
                self.stats['dropped'] += 1
                return 0
            action, extra = rules.decide(rec, now, key.split(':')[0] if ':' in key else None)
            if action == 'drop':
                self.stats['dropped'] += 1
                return 0
            if action == 'defer':
                due = extra
        payload = {'record': rec, 'key': entry.get('key'), 'bypass': bypass, 'enq_ms': now, 'due_ms': due}
        self.outbox.enqueue(dest, rec['id'], self._revision(dest, rec), payload, next_attempt_ms=due)
        return 1

    # ---- worker side -----------------------------------------------------------------
    @staticmethod
    def _scope(channel):
        return (' AND destination >= ? AND destination < ?', (channel + ':', channel + ';')) if channel else ('', ())

    def recover(self, lease_ms=None, channel=None) -> int:
        """Rows stuck in `sending` (process died mid-send) become `uncertain`, never auto-resent."""
        lease = self.lease_ms if lease_ms is None else lease_ms
        scope, args = self._scope(channel)
        rows = self.db.query("SELECT id FROM notification_outbox WHERE state = 'sending' AND updated_ms <= ?" + scope,
                             (now_ms() - lease, *args))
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
        """Every channel once, one after the other (tests, tools). The worker threads call run_channel."""
        return sum(self.run_channel(c, now, limit) for c in CHANNELS)

    def run_channel(self, channel, now=None, limit=100) -> int:
        ch, fixed, sent = self.channels[channel], now, 0
        now = self.clock() if fixed is None else fixed
        if not ch.next_expire - EXPIRE_EVERY_MS <= now < ch.next_expire:
            ch.next_expire = now + EXPIRE_EVERY_MS
            self.expire(channel, now)
        if ch.transport is None:
            return 0
        self.recover(channel=channel)
        for _ in range(limit):
            now = self.clock() if fixed is None else fixed     # a slow send must not make the next row look younger than it is
            if ch.held(now) or self._stop.is_set():
                break
            # One at a time: a crash or a hang leaves one row in doubt, not a batch.
            items = self.outbox.claim_due(now, 1, channel)
            if not items:
                break
            sent += bool(items[0] and self._deliver(ch, items[0], now))
        return sent

    def _expired(self, rec, payload, next_ms, orig, now) -> str | None:
        """Why this waiting row must not be sent any more, or None. `orig`: what a correction corrects."""
        if payload.get('force'):                      # the owner chose "send again"
            return None
        if rec.get('status') in CORRECTIONS and rec.get('supersedes'):
            if orig and orig[0] in LIVE_STATES:
                return None
            if rec['status'] == 'retract':
                return 'the alert it takes back was never delivered'
        mins, close = (rec.get('timeframe') or {}).get('minutes'), _close_ms(rec)
        if not mins or close is None:
            return None
        age = max(self.max_age_timeframes * int(mins) * 60_000, MIN_DELIVERY_AGE_MS)
        # rows of older versions have no due_ms: their planned send time stands in for it
        return 'expired: could not be sent in time' if now - max(close, payload.get('due_ms') or next_ms) > age else None

    def _correction_of(self, destination, rec, oid):
        return self._original(destination, rec, oid) if rec.get('status') in CORRECTIONS and rec.get('supersedes') else None

    def expire(self, channel, now) -> int:
        """Also runs for a channel that is on hold or not configured."""
        scope, args = self._scope(channel)
        n = 0
        for oid, dest, payload, next_ms in self.db.query(
                "SELECT id, destination, payload, next_attempt_ms FROM notification_outbox WHERE state = 'pending'" + scope + ' ORDER BY id', args):
            payload = json.loads(payload)
            rec = payload['record']
            why = self._expired(rec, payload, next_ms, self._correction_of(dest, rec, oid), now)
            if why:
                self.outbox.mark_dead(oid, why)
                self.stats['expired'] += 1
                n += 1
        if n:
            log.warning('notify %s: %d waiting message(s) dropped: too old, or the alert they take back was never delivered', channel, n)
        return n

    def _deliver(self, ch, it, now) -> bool:
        oid, rec = it['id'], it['payload']['record']
        d = self.dest.get(it['destination'])
        if d is None or d['state'] != 'active':
            self.outbox.mark_dead(oid, 'destination unlinked')
            return False
        if d['paused'] and not (it['payload'].get('bypass') or it['payload'].get('force')):   # paused while this one waited
            self.outbox.mark_dead(oid, 'destination paused')
            self.stats['dropped'] += 1
            return False
        chat = d['chat_id']
        wait = ch.limiter.wait_ms(chat, now)
        if wait > 0:
            self._defer(oid, now + wait)
            return False
        orig = self._correction_of(it['destination'], rec, oid)
        if orig and orig[0] in ('pending', 'sending'):
            self._defer(oid, now + 1000)       # original not out yet: keep order, reply once it has a message id
            return False
        why = self._expired(rec, it['payload'], it['next_attempt_ms'], orig, now)
        if why:
            self.outbox.mark_dead(oid, why)
            self.stats['expired'] += 1
            return False
        reply_to = orig[1] if orig and orig[0] == 'sent' else None
        rules = Rules.from_dict(d['rules'])
        lang = rules.language
        t = rec['text'].get(lang) or rec['text']['en']
        text = t.get('long') or t['short']
        pm = rules.parse_mode if ch.name == 'telegram' else None
        if pm == 'MarkdownV2':
            text = escape_mdv2(text)
        ch.limiter.record(chat, now)
        extra = {'subject': t['short']} if getattr(ch.transport, 'wants_subject', False) else {}
        try:
            ref = ch.transport.send(chat, text, reply_to=reply_to, parse_mode=pm, **extra)
        except TransportError as e:
            self._failed(ch, it, d, e, now)
            return False
        except Exception as e:  # noqa: BLE001 - unknown failure: delivery state unknown
            ch.error(now, TransportError('uncertain', f'{type(e).__name__}: {e}'))
            self.outbox.mark_uncertain(oid, redact(f'{type(e).__name__}: {e}'))
            return False
        ch.ok(now)
        try:
            self.outbox.mark_sent(oid, ref)
        except Exception as e:  # noqa: BLE001 - row stays `sending`; recover() parks it as uncertain
            log.error('sent but could not mark row %s: %s', oid, redact(e))
            return True
        self.stats['sent'] += 1
        self._image(ch, chat, rec, ref)
        return True

    def _failed(self, ch, it, d, e: TransportError, now):
        oid, detail = it['id'], redact(e.detail)
        if e.kind == 'hold':                   # nothing was delivered and nothing would be: the row waits with its attempt given back
            ch.hold(now, e, self.backoff_base_ms)
            self._defer(oid, it['next_attempt_ms'])
            return
        ch.error(now, e)
        if e.kind == 'rate_limited':
            until = now + int((e.retry_after or 1) * 1000) + 50
            ch.limiter.block(d['chat_id'], now, until)
            self._defer(oid, until)            # not a failed attempt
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

    def _image(self, ch, chat, rec, reply_to):
        if not self.image_hook or not hasattr(ch.transport, 'send_photo'):
            return
        try:
            img = self.image_hook(rec)
            if img:
                ch.transport.send_photo(chat, img, reply_to=reply_to)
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
                      "next_attempt_ms = ?, updated_ms = ?, payload = json_set(payload, '$.force', ?), "
                      "attempts = CASE WHEN ? = 'pending' THEN 0 ELSE attempts END WHERE id = ? AND state = 'uncertain'",
                      (state, message_ref, self.clock(), now_ms(), int(action == 'resend'), state, item_id))

    def pending_count(self, destination) -> int:
        return self.db.query("SELECT COUNT(*) FROM notification_outbox WHERE destination = ? AND state IN "
                             "('pending', 'sending')", (destination,))[0][0]

    # ---- worker thread -------------------------------------------------------------------
    @property
    def thread(self):
        return self.threads[0] if self.threads else None

    def start_worker(self, interval=0.5):
        if any(t.is_alive() for t in self.threads):
            return
        self._stop.clear()

        def loop(channel):
            while not self._stop.is_set():
                try:
                    self.run_channel(channel)
                except Exception as exc:  # noqa: BLE001
                    log.warning('notify worker error (%s): %s', channel, redact(f'{type(exc).__name__}: {exc}'))
                self._stop.wait(interval)
        # a channel without transport has a loop too: it only expires waiting rows
        self.threads = [threading.Thread(target=loop, args=(c,), name=f'msas-notify-{c}', daemon=True) for c in CHANNELS]
        for t in self.threads:
            t.start()
        for name, fn in self.background:       # long polls: daemon threads that notice the stop event, never waited for
            threading.Thread(target=fn, args=(self._stop,), name=name, daemon=True).start()

    def stop(self, timeout=5.0):
        self._stop.set()
        end = time.monotonic() + timeout
        for t in self.threads:
            t.join(max(0.0, end - time.monotonic()))
