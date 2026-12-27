"""Live subscription manager: finalization, dedupe, recovery, fallback, events.

One worker thread per subscription (bounded by realtime.max_subscriptions).
``Series.step()`` performs exactly one bootstrap or poll iteration and is what
the unit tests drive directly, without threads or network.

Concurrency: network I/O runs WITHOUT the series lock; every state change and
every snapshot runs WITH it, so a snapshot is always one consistent
(lineage, candles, last_event_id) triple. Events go to a bounded replay ring:
a client connects with ``after=<last_event_id of its snapshot>`` and receives
exactly the events it has not seen, or a reset when the ring no longer has them.

Fallback policy (architecture doc section 9):
  L0  transient error  -> exponential backoff + jitter, same provider
  L1  missed closes    -> same-provider REST backfill from a cursor, paged,
                          sized by the PROVIDER clock (works for MN1 too)
  L3  provider down / permanent error (region block, bad symbol)
                       -> next real provider with a NEW lineage and fresh
                          history; candles of different venues are never mixed.
"""
from __future__ import annotations

import bisect
import collections
import contextlib
import itertools
import json
import math
import queue
import random
import threading
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from . import config as C
from . import timeframes as T
from .adapters import (EXTRA_PROVIDERS, NATIVE_FINAL_MIN_EQUAL, PROVIDERS, REAL_PROVIDERS, Bar, ProviderError,
                       native_final_allowed, native_final_status)
from .store import SeriesStore, cleanup, ensure_layout
from .streaming import StreamHub

SCHEMA = 'msas.live.v1'
CONTRACT = 'msas.live/7.0'   # docs/v7/DATA_CONTRACT.md (superset of msas.live.v1)
PARTIAL_MIN_S = 0.05         # path A: at most one forming update per series per 50 ms
# Structural-continuity policy (I08; owner sign-off pending, see docs/v7/STREAM_CONTINUITY.md).
STRUCTURE_POLICY = ('transport freshness (status) and structural continuity (structure) are independent; a hole that '
                    'stays in the closed history is never filled with a bar; a NEW swing alert whose confirming '
                    '3-candle window spans a hole is held as uncertain, never pushed as definitive')
# After a restart the last few stored candles are analysed again as new: the process may have died after the
# commit and before the alert was enqueued. Signal ids are deterministic, so consumers drop the repeats.
REPLAY_CANDLES = 3
PENDING_FINALS_MAX = 512   # stream finals held for a REST gap repair (REST down while the stream is up)
QUARANTINE_MAX = 1000      # distinct rejected candle opens remembered per lineage (counter only)
MAX_LISTENERS = 20         # SSE clients per series
QUEUE_SIZE = 2000
# Replay ring per series. A resume replays at most one listener queue of events (older cursors get `resync`),
# so a longer ring only held memory (G5 I18: 5000 -> QUEUE_SIZE, stored as compact JSON, see Ring).
REPLAY_EVENTS = QUEUE_SIZE
INBOX_MAX = 2048           # stream finals queued per series for its stream thread (G5 I18: explicit capacity)
BOOT_ID = __import__('uuid').uuid4().hex[:12]   # changes on every server process start
LINEAGE_SEQ = itertools.count(1)   # unique even when the clock does not advance


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def valid_ohlc(b) -> bool:
    vals = (b.open, b.high, b.low, b.close)
    return (all(math.isfinite(v) for v in vals)
            and (b.volume is None or math.isfinite(b.volume) and b.volume >= 0)
            and b.low <= min(b.open, b.close) <= max(b.open, b.close) <= b.high)


def rec_of(b: Bar) -> dict:
    return {'open_ms': b.open_ms, 'open': b.open, 'high': b.high, 'low': b.low, 'close': b.close,
            'volume': b.volume, 'revision': 1}


class Ring:
    """Replay ring (G5 I18): the newest `maxlen` events, kept as compact JSON text (about 2.3x less memory than the
    event dicts). Iterating or indexing yields decoded copies; live listeners still get the original dicts."""
    __slots__ = ('_q',)

    def __init__(self, maxlen: int):
        self._q: collections.deque = collections.deque(maxlen=maxlen)

    def append(self, ev: dict) -> None:
        self._q.append((ev['id'], json.dumps(ev, ensure_ascii=False, separators=(',', ':'))))

    def clear(self) -> None:
        self._q.clear()

    def __len__(self) -> int:
        return len(self._q)

    def __iter__(self):
        return (json.loads(text) for _, text in list(self._q))

    def __getitem__(self, i: int) -> dict:
        return json.loads(self._q[i][1])

    def first_id(self):
        return self._q[0][0] if self._q else None

    def after(self, after: int) -> list[dict]:
        return [json.loads(text) for i, text in list(self._q) if i > after]

    def nbytes(self) -> int:
        return sum(len(text) for _, text in list(self._q))


class Listener:
    def __init__(self):
        self.queue: queue.Queue = queue.Queue(maxsize=QUEUE_SIZE)
        self.overflow = False   # set when an event could not be queued -> client must resync


class StreamSink:
    """Hub-facing side of one series lineage: whatever the hub still delivers after a provider switch is dropped."""
    def __init__(self, series: 'Series', lineage: str):
        self.series, self.lineage = series, lineage

    def on_stream(self, stream, kind, payload, receive_ms) -> None:
        self.series.on_stream(stream, kind, payload, receive_ms, self.lineage)

    def on_stream_state(self, up, detail) -> None:
        self.series.on_stream_state(up, detail, self.lineage)


class Series:
    def __init__(self, mgr: 'LiveManager', provider_id: str, symbol: str, tf: str, autostart: bool = False):
        self.mgr = mgr
        self.requested_provider = provider_id
        self.symbol = symbol
        self.tf = T.check(tf)
        self.id = f'{provider_id}:{symbol}:{tf}'
        self.autostart = autostart
        self.lock = threading.RLock()
        self.listeners: set[Listener] = set()
        self.ring = Ring(REPLAY_EVENTS)
        self.cooldowns = {}
        self.seq = 0
        self.failures = 0
        self.next_due = 0.0
        self.last_listener_seen = time.monotonic()
        self.stopped = threading.Event()
        self.thread: threading.Thread | None = None
        self.status = 'connecting'
        self.detail = ''
        # V7 path A (forming): latest-value cache written by the stream hub thread
        self._alock = threading.Lock()
        self._inbox: collections.deque = collections.deque()   # finals and stream state, in arrival order
        self._wake = threading.Event()
        self._hub = None
        self.ws_up = False
        self.stream_errors = 0
        self.last_stream_ms = None
        self.inbox_shed = 0            # finals not queued because the inbox was full: REST repairs them
        self.inbox_peak = 0
        with self.lock:
            self._use_provider(provider_id, reason=None)

    # ---- identity (call with lock held) ----------------------------------
    def _use_provider(self, provider_id: str, reason: str | None) -> None:
        self._detach_stream()
        self.provider = self.mgr.make_provider(provider_id)
        self.transport = self.mgr.transport_for(self.provider)
        self.store = self.mgr.store_for(provider_id, self.symbol, self.tf)
        self.feed = getattr(self.provider, 'feed', 'spot')
        self.basis = self.provider.capabilities()['price_basis']
        self.series_key = f'{provider_id}|{self.provider.venue}|{self.feed}|{self.symbol}|{self.basis}|{self.tf}|UTC24x7'
        self.lineage_id = f'{self.series_key}#{BOOT_ID}.{next(LINEAGE_SEQ)}'
        self._positions = {}
        self._missing = []
        self._asked: dict[int, int] = {}      # missing open_ms -> answers of the provider without that candle
        self._repair_cursor = 0
        self._repair_failures = 0
        self._repair_due = 0.0
        self.received_ms = self.committed_ms = None
        self._clock = None                     # (provider ms, monotonic) of the last poll
        self.quiet_retries = 0                 # single transient failures retried without an outage
        self.candles: list[dict] = []
        self.partial: dict | None = None
        with self._alock:                      # lineage_id is already the new one: see on_stream
            self._form = None                  # forming candle from the stream (never analysed)
            self._form_dirty = False
            self._inbox.clear()                # never splice a queued final of the previous provider
        self._last_partial_mono = 0.0
        self._pending_finals: dict[int, tuple] = {}
        self.gaps = 0
        self._gap_idx: list[int] = []         # index of the first candle after each hole in self.candles
        self._cache: list[dict] | None = None   # stored closed rows shown while the first bootstrap cannot run
        self._quarantined: dict[int, int] = {}  # open_ms -> observations of an invalid candle (never stored)
        self._native: set[int] = set()          # native finals not yet checked against the settled REST candle
        self.parity = {'compared': 0, 'equal': 0, 'corrected': 0, 'missing_reference': 0, 'streak': 0}
        self.bootstrapped = False
        self.status, self.detail = 'connecting', reason or ''

    @property
    def skey(self):
        """Storage key of the derived ledger (None when the backend is csv: nothing durable is added there)."""
        if self.mgr.derived is None:
            return None
        st = self.store
        return getattr(st, 'series_key', None) or getattr(getattr(st, 'sql', None), 'series_key', None)

    def _log(self, entries: list[dict], handled=()) -> list[int]:
        """Append events to the durable log. On a database backend with the series attached, the processed offset
        over `handled` ledger revisions moves in the SAME transaction (G4); otherwise a plain idempotent append."""
        d, key = self.mgr.derived, self.skey
        if d is not None and key:
            try:
                return d.commit(key, entries, [], handled)
            except LookupError:
                pass                      # not attached yet (first bootstrap in progress): plain append
        return self.mgr.event_log.append(entries)

    def head_seq(self):
        d, key = self.mgr.derived, self.skey
        try:
            return d.head_seq(key) if d is not None and key else None
        except OSError:
            return None

    def source(self) -> dict:
        return {'provider': self.provider.id, 'venue': self.provider.venue, 'feed': self.feed, 'symbol': self.symbol,
                'timeframe': self.tf, 'price_basis': self.basis,
                'volume_kind': self.provider.capabilities()['volume_kind']}

    # ---- events -----------------------------------------------------------
    def _emit(self, typ: str, *, event_id: str | None = None, transport: str = 'rest',
              source_event_ms: int | None = None, trace: dict | None = None, live: bool = True,
              batch: list | None = None, **body) -> dict:
        """live=False: durable log and plugins only. For candles whose clients reload through history.reset.
        With `batch` the event is only collected; the caller stores all of them with _flush."""
        with self.lock:
            if live:
                self.seq += 1
            now = time.time_ns() // 1_000_000
            ev = {'event_schema': SCHEMA, 'contract': CONTRACT, 'id': self.seq, 'boot': BOOT_ID, 'type': typ,
                  'subscription_id': self.id, 'lineage_id': self.lineage_id, 'series_key': self.series_key,
                  'gaps': self.gaps, 'gaps_pending': len(self._pending_gaps()), 'emit_ms': now, 'source': self.source(), 'received_at_utc': utc_now_iso(),
                  'event_id': event_id or f'{self.lineage_id}|{typ}|{self.seq}', 'cursor': None,
                  'transport': transport, 'source_event_ms': source_event_ms,
                  'trace': {'receive_ms': None, 'normalize_ms': None, 'commit_ms': None, **(trace or {}),
                            'publish_ms': now}, **body}
            if batch is not None:
                batch.append(ev)
                return ev
            if self.mgr.event_log is not None and typ in ('candle.closed', 'candle.corrected'):
                try:   # durable cursor (DATA_CONTRACT 2/5); idempotent on event_id
                    entry = [{'event_id': ev['event_id'], 'series_key': self.series_key, 'type': typ, 'payload': ev}]
                    d, key = self.mgr.derived, self.skey
                    seq = d.seq_of(key, ev['candle']['open_ms'], ev['candle']['revision']) if d is not None and key else None
                    # with the engine on, the offset moves when the engine acknowledged this revision (on_ack)
                    ev['cursor'] = self._log(entry, [seq] if seq and self.mgr.engine is None else [])[0]
                except OSError:
                    pass          # the candle is durable (and still pending in the ledger: replayed at the next start)
            if self.mgr.plugin_host is not None:
                self.mgr.plugin_host.on_event(ev)   # non-blocking; each plugin receives its own copy
            if not live:
                return ev
            self.ring.append(ev)
            if self.mgr.engine is not None and typ in ('candle.closed', 'candle.corrected'):
                self._feed_engine(typ, ev)
            for lst in list(self.listeners):
                try:
                    lst.queue.put_nowait(ev)
                except queue.Full:
                    lst.overflow = True   # never drop silently: that client resyncs
            return ev

    def engine_meta(self) -> dict:
        return {'provider': self.provider.id, 'symbol': self.symbol, 'tf': self.tf, 'lineage': self.lineage_id,
                'lineage_override': self.lineage_id, 'policy': C.structure_policy(self.mgr.rt)}

    def _feed_engine(self, typ: str, ev: dict) -> None:   # lock held; enqueue only, never blocks
        eng = self.mgr.engine
        d, key = self.mgr.derived, self.skey
        seq = d.seq_of(key, ev['candle']['open_ms'], ev['candle']['revision']) if d is not None and key else None
        if typ == 'candle.closed':
            eng.submit_append(self.id, ev['candle'], seq=seq)
        else:
            eng.submit_correct(self.id, ev['candle']['index'], ev['candle'], seq=seq)

    def _catch_up(self, prior: list[dict]) -> None:   # lock held, after a bootstrap
        """Candles that closed or were revised while nothing was running are finals like any other: log them and
        let the engine report their signals (the notifier's age limit drops old alerts). `prior` is what the store
        held before this bootstrap; empty on a first run, where history is only seeded."""
        if self.mgr.derived is not None and self.skey:
            return self._catch_up_derived()
        # Older history fetched now (a larger history_limit) is context, not news: it is seeded too.
        seed = ([r for r in self.candles if r['open_ms'] < prior[0]['open_ms']] + prior[:-REPLAY_CANDLES]
                if prior else self.candles)
        if self.mgr.engine is not None:
            self.mgr.engine.submit_open(self.id, self.engine_meta(), list(seed))
            if prior:
                self.mgr.engine.submit_rebase(self.id, self.engine_meta(), list(self.candles))
        if not prior:
            return
        old, log = {r['open_ms']: r for r in prior}, self.mgr.event_log
        todo = {r['open_ms'] for r in self.candles if old.get(r['open_ms']) != r and r['open_ms'] >= prior[0]['open_ms']}
        first = log.first_open_ms(self.series_key) if log is not None else None
        if first is not None:      # also whatever an earlier crash or a busy database kept out of the log
            ids = {self._event_id(r): r['open_ms'] for r in self.candles if r['open_ms'] >= first}
            todo |= {ids[x] for x in log.missing(ids)}
        batch: list[dict] = []
        for i, rec in enumerate(self.candles):
            if rec['open_ms'] in todo:
                fixed = rec.get('revision', 1) > 1
                self._candle_event('candle.corrected' if fixed else 'candle.closed', rec, i, True,
                                   'corrected' if fixed else 'final_settled', live=False, batch=batch)
        self._flush(batch)

    def _catch_up_derived(self) -> None:   # lock held
        """Recovery from the committed offset (G4, I11/I12): the engine is rebuilt in the state it had COMMITTED
        (revisions up to processed_seq), then rebased onto the stored candles, so every difference since
        (new, update, retract) is emitted, including a correction that was stored just before a crash. Every
        pending revision, superseded ones included, is logged, whether or not the event log has any row."""
        d, key, eng = self.mgr.derived, self.skey, self.mgr.engine
        self.mgr._ack_hold.discard(self.id)           # this replay re-derives everything above the offset
        if not d.attached(key):                       # first run of this series: stored history is context
            d.attach(key, 'baseline')
            if eng is not None:
                eng.submit_open(self.id, self.engine_meta(), list(self.candles))
            return
        plan = d.replay_plan(key)
        head = d.head_seq(key)
        if eng is not None:
            eng.submit_open(self.id, self.engine_meta(), plan['base'])
            eng.submit_rebase(self.id, self.engine_meta(), list(self.candles), seq=head)
        at = {r['open_ms']: i for i, r in enumerate(self.candles)}
        todo = [p for p in plan['pending'] if p['open_ms'] in at]
        log, first = self.mgr.event_log, None
        if log is not None:                                  # anti-entropy: a logged-then-lost event is re-logged too
            first = log.first_open_ms(self.series_key)
        if first is not None:
            have = {self._event_id(p) for p in todo}
            ids = {self._event_id(r): r for r in self.candles if r['open_ms'] >= first}
            todo += [ids[x] for x in sorted(log.missing(ids) - have, key=lambda x: ids[x]['open_ms'])]
        batch: list[dict] = []
        for p in todo:
            fixed = p.get('revision', 1) > 1
            self._candle_event('candle.corrected' if fixed else 'candle.closed', p, at[p['open_ms']], True,
                               'corrected' if fixed else 'final_settled', live=False, batch=batch)
        self._flush(batch, handled=None if eng is not None else [p['seq'] for p in plan['pending']])

    def _flush(self, batch: list[dict], handled=None) -> None:
        log = self.mgr.event_log
        if handled and not batch and log is not None:     # revisions outside the stored window: nothing to log, still done
            try:
                self._log([], handled)
            except OSError:
                pass
        for at in range(0, len(batch), 500):              # one transaction per 500, not one per candle
            part = batch[at:at + 500]
            if log is not None:
                try:
                    entries = [{'event_id': e['event_id'], 'series_key': self.series_key, 'type': e['type'],
                                'payload': e} for e in part]
                    if handled is not None:
                        cursors = self._log(entries, handled if at + 500 >= len(batch) else [])
                    else:
                        cursors = log.append(entries)
                    for e, c in zip(part, cursors):
                        e['cursor'] = c
                except OSError:
                    pass                                  # candles are durable; the next start logs them once any event is logged
            if self.mgr.plugin_host is not None:
                for e in part:
                    self.mgr.plugin_host.on_event(e)

    def _set_status(self, status: str, detail: str = '') -> None:
        with self.lock:
            if status != self.status or detail != self.detail:
                self.status, self.detail = status, detail
                self._emit('feed.status', status=status, detail=detail)

    def ui_candle(self, rec: dict, index: int, rows: list | None = None) -> dict:
        t = T.iso(rec['open_ms'])
        rows = self.candles if rows is None else rows
        out = {'time': t, 'source_time': t, 'lineage_id': self.lineage_id,
               'open_ms': rec['open_ms'], 'close_ms': T.end_ms(self.tf, rec['open_ms']),
               'revision': rec['revision'], 'open': rec['open'], 'high': rec['high'], 'low': rec['low'],
               'close': rec['close'], 'volume': rec['volume'], 'index': index}
        if 0 < index <= len(rows) and rows[index - 1]['open_ms'] != rec['open_ms'] \
                and T.end_ms(self.tf, rows[index - 1]['open_ms']) != rec['open_ms']:
            out['gap_before'] = True      # structural discontinuity: the candle before this one is NOT its neighbour
        return out

    def _event_id(self, rec: dict) -> str:
        return f'{self.series_key}|{rec["open_ms"]}|r{rec.get("revision", 1)}'

    def _candle_event(self, typ: str, rec: dict, index: int, closed: bool, finality: str,
                      transport: str = 'rest', source_event_ms: int | None = None, trace: dict | None = None,
                      live: bool = True, batch: list | None = None) -> None:
        rev = rec.get('revision', 1)
        event_id = (self._event_id(rec) if closed
                    else f'{self.lineage_id}|p|{rec["open_ms"]}|{self.seq + 1}')
        if trace is None:
            trace = {'receive_ms': self.received_ms, 'commit_ms': self.committed_ms if closed else None}
        self._emit(typ, event_id=event_id, transport=transport, source_event_ms=source_event_ms, trace=trace, live=live,
                   batch=batch,
                   finality=finality, closed=closed, revision=rev,
                   received_ms=self.received_ms, committed_ms=self.committed_ms if closed else None,
                   timestamps={'candle_open_utc': T.iso(rec['open_ms']),
                               'candle_end_exclusive_utc': T.iso(T.end_ms(self.tf, rec['open_ms']))},
                   candle=self.ui_candle(rec, index))

    def listen(self, after: int | None) -> Listener:
        """Register atomically and replay everything after ``after``."""
        with self.lock:
            if self.stopped.is_set():
                raise KeyError(self.id)
            if len(self.listeners) >= MAX_LISTENERS:
                raise OverflowError('too many listeners for this subscription')
            lst = Listener()
            if after is not None and after > self.seq:
                lst.overflow = True           # cursor from an earlier server process -> reset
            elif after is not None and after < self.seq:
                oldest = self.ring.first_id() if self.ring else self.seq + 1
                if after + 1 < oldest or self.seq - after > lst.queue.maxsize:
                    lst.overflow = True       # history no longer replayable -> reset
                else:
                    for ev in self.ring.after(after):
                        lst.queue.put_nowait(ev)
            self.listeners.add(lst)
            return lst

    def unlisten(self, lst: Listener) -> None:
        with self.lock:
            self.listeners.discard(lst)
            self.last_listener_seen = time.monotonic()

    # ---- one iteration ------------------------------------------------------
    def step(self) -> None:
        try:
            with self.store.poll_lock:
                if not self.bootstrapped:
                    self._bootstrap()
                else:
                    self._poll()
            self.failures = 0
            if self.bootstrapped and self._hub is None and self.transport == 'ws':
                self._attach_stream()
            self.next_due = self._next_poll()
        except ProviderError as exc:
            self._on_error(exc)
        except OSError:
            self.next_due = time.monotonic() + 5
            self._set_status('error', 'Local storage failure. Check free space, permissions and CSV integrity.')
        except Exception as exc:
            self.next_due = time.monotonic() + 5
            self._set_status('error', f'Local processing error ({type(exc).__name__})')

    # Poll at the candle boundary instead of a fixed cadence that is not
    # aligned to it. Finality is still decided by the provider clock in the
    # adapters; this only chooses WHEN to ask. If the provider has not
    # published the bar yet, retry every BOUNDARY_RETRY s for up to
    # BOUNDARY_WINDOW s after the end, then fall back to poll_seconds.
    BOUNDARY_MARGIN, BOUNDARY_RETRY, BOUNDARY_WINDOW = 0.05, 0.5, 10.0

    def _next_poll(self) -> float:
        mono = time.monotonic()
        regular = mono + float(self.mgr.rt['poll_seconds'])
        if self.ws_up and self.transport == 'ws':
            # The stream delivers forming and final candles; REST only reconciles
            # (and still verifies every close at end + settle, below).
            regular = mono + max(float(self.mgr.rt['poll_seconds']), float(self.mgr.rt.get('ws_reconcile_seconds', 30)))
        clock = getattr(self, '_clock', None)
        if not clock or not self.candles or self.tf not in T.FIXED_MS:
            return regular
        if self._pending_gaps():         # clients wait for this repair; do not leave it to the slow reconcile
            regular = min(regular, max(mono + 1.0, self._repair_due))
        provider_ms, sampled = clock
        forming_end = T.end_ms(self.tf, T.end_ms(self.tf, self.candles[-1]['open_ms']))
        due = sampled + (forming_end + self.settle_ms() - provider_ms) / 1000 + self.BOUNDARY_MARGIN
        if due > mono:
            return min(regular, due)
        if mono - due < self.BOUNDARY_WINDOW:
            return min(regular, mono + self.BOUNDARY_RETRY)
        return regular

    # One transient failure while the data is still current is not an outage:
    # venues reject a few % of requests even when paced (Kraken ~2 % at 0.5-1
    # req/s, measured 2026-12-15), and a single URLError used to flip the
    # status to 'reconnecting' for ~2 s. Retry once quickly and keep 'live';
    # a second consecutive failure, or overdue data, reports as before.
    QUIET_RETRY = 1.0

    def _current(self) -> bool:
        clock = getattr(self, '_clock', None)
        if not clock or not self.candles or self.tf not in T.FIXED_MS:
            return False
        provider_now = clock[0] + (time.monotonic() - clock[1]) * 1000
        return not self._overdue(self.candles[-1]['open_ms'], provider_now - self.settle_ms())

    def _on_error(self, exc: ProviderError) -> None:
        self.failures += 1
        if (not exc.permanent and self.failures == 1 and self.bootstrapped and self.status == 'live'
                and self._current()):
            self.quiet_retries += 1
            self.next_due = time.monotonic() + max(self.QUIET_RETRY, getattr(exc, 'retry_after', 0) or 0)
            return
        limit = int(self.mgr.rt['fallback_after_failures'])
        delay = min(60.0, 2.0 ** min(self.failures, 6)) * random.uniform(0.8, 1.2)
        delay = max(delay, getattr(exc, 'retry_after', 0) or 0)
        if exc.permanent:
            delay = max(delay, 60)
        self.next_due = time.monotonic() + delay
        self.cooldowns[self.provider.id] = self.next_due
        if (exc.permanent or self.failures >= limit) and self._fallback(str(exc)):
            return
        self._set_status('reconnecting' if self.bootstrapped else 'error', f'{exc} (retry in {delay:.0f}s)')

    def _fallback(self, reason: str) -> bool:
        if not self.mgr.rt.get('fallback_providers'):
            return False
        order = [self.mgr.rt['default_provider']] + list(self.mgr.rt.get('fallback_providers', []))
        # Only real providers; a real series never falls back to synthetic data.
        order = [p for i, p in enumerate(order) if p in ('binance', 'bybit') and p not in order[:i]]
        candidates = [p for p in order if p != self.provider.id and self.tf in PROVIDERS[p].intervals
                      and time.monotonic() >= self.cooldowns.get(p, 0)]
        if not candidates or self.provider.id not in ('binance', 'bybit'):
            return False
        with self.lock:
            previous, old = self.lineage_id, self.provider.id
            self._use_provider(candidates[0], reason=f'fallback from {old}: {reason}')
            self.failures = 0
            self.next_due = time.monotonic()
            self._emit('source.changed', previous_lineage=previous, new_lineage=self.lineage_id, reason=reason,
                       action='reload_history')
            self.status = ''   # force the status event below
            self._set_status('source_changed', f'Using {self.provider.name}; history reloaded as a new series')
        return True

    def _bootstrap(self) -> None:
        self._set_status('backfilling')
        limit = int(self.mgr.rt['history_limit'])
        provider = self.provider
        now = provider.server_time_ms()                       # clock BEFORE the data
        self._clock = (now, time.monotonic())
        bars = provider.klines(self.symbol, self.tf, limit, now_ms=now)
        bars, asked = self._fill_holes(provider, bars, now)
        now = self._final_clock(provider, now)
        bars = self._settle(bars, now)
        # Stored rows the provider clock has not closed yet (clock skew, copied
        # folders) are not trusted: only candles closed by the provider's own
        # time are ever handed to the engines.
        self.received_ms = time.time_ns() // 1_000_000
        with self.lock, self.store.lock:
            if provider is not self.provider:
                return
            fresh = [rec_of(b) for b in self._ordered(bars) if b.closed]
            prior = [r for r in self.store.load() if T.end_ms(self.tf, r['open_ms']) <= now]
            self.store.append(fresh)
            self.committed_ms = time.time_ns() // 1_000_000
            self.candles = [r for r in self.store.load() if T.end_ms(self.tf, r['open_ms']) <= now]
            self.store.write_meta({'series_key': self.series_key, 'lineage_id': self.lineage_id,
                                   'folder': f'{provider.id}/{self.symbol}/{self.tf}',
                                   **self.source(), 'updated_at_utc': utc_now_iso(),
                                   'closed_rule': 'provider clock >= end + finality settle plus adapter finality checks',
                                   'finality_settle_ms': self.settle_ms(provider)})
            self._asked = asked
            self._recount_gaps()
            live = [b for b in self._ordered(bars) if not b.closed and
                    (not self.candles or b.open_ms > self.candles[-1]['open_ms'])]
            self.partial = rec_of(live[0]) if live else None
            self.bootstrapped = True
            self._emit('history.reset', rows=len(self.candles), gaps=self.gaps)
            self._catch_up(prior)
            self._freshness(now)

    # Pages are paced by the provider; what is left over is repaired by the polls that follow at once.
    BOOT_FILL_PAGES, BOOT_FILL_S, GAP_ANSWERS = 20, 15.0, 3

    def _holes(self, opens) -> list[int]:
        c = sorted(opens)
        return [T.end_ms(self.tf, a) for a, b in zip(c, c[1:]) if b != T.end_ms(self.tf, a)]

    def _ask(self, provider, target: int, stop: int, now: int):
        """One look at a hole: (candles of target..stop, where the answer ends, requests used). Venues with a fixed
        query window answer nothing when the window itself is empty, so move on window by window."""
        at = target
        for used in range(1, 6):
            page = provider.klines(self.symbol, self.tf, provider.max_limit, start_ms=at, now_ms=now)
            page = [b for b in page if b.closed and b.open_ms >= target and valid_ohlc(b)]
            if page:
                return [b for b in page if b.open_ms < stop], max(b.open_ms for b in page), used
            for _ in range(provider.max_limit):
                at = T.end_ms(self.tf, at)
            if at >= stop:
                break
        return [], min(at, stop), used

    def _answered(self, asked: dict, holes, first: int, last: int, settled_before: int) -> None:
        """Holes inside first..last got an answer without their candle. For an old one that is final; near the
        live edge the venue may only be late, so it takes GAP_ANSWERS of them."""
        for m in holes:
            if first <= m <= last:
                asked[m] = self.GAP_ANSWERS if m < settled_before and m < last else asked.get(m, 0) + 1

    def _fill_holes(self, provider, bars: list[Bar], now: int):
        """Fetch what closed while the app was off BEFORE the history is published, so nobody is handed a
        history with a hole that the next poll would fill anyway."""
        with self.store.lock:
            have = {r['open_ms'] for r in self.store.load()}
        have |= {b.open_ms for b in bars if b.closed}
        bars, asked, stop, pages = list(bars), {}, time.monotonic() + self.BOOT_FILL_S, 0
        tail = sorted(have)[-32:]
        while pages < self.BOOT_FILL_PAGES:
            target = next((m for m in self._holes(have) if m not in asked), None)
            if target is None or time.monotonic() > stop:
                break
            self._set_status('backfilling', 'fetching candles missed while offline')
            try:
                page, end, used = self._ask(provider, target, tail[-1] + 1, now)
            except ProviderError:
                break                                    # the history we have is still good; polls retry
            pages += used
            have |= {b.open_ms for b in page}
            # Older rows first: the latest observation of a candle wins in _ordered().
            bars = page + bars
            self._answered(asked, self._holes(have), target, end, tail[0])
        return bars, asked

    def _pending_gaps(self) -> list[int]:
        """Holes still being repaired. The others were asked for GAP_ANSWERS times and the provider has no such
        candle: they are reported (`gaps`), never fabricated, and no longer hold the series back."""
        return [m for m in self._missing if self._asked.get(m, 0) < self.GAP_ANSWERS]

    def _freshness(self, now):
        pending = len(self._pending_gaps())
        if pending:
            self._set_status('gap', f'{pending} gap(s) in provider history, asking the provider again')
        elif not self.candles or self._overdue(self.candles[-1]['open_ms'], now):
            self._set_status('stale', 'Waiting for a finalized provider candle')
        else:
            self._set_status('live', f'{self.gaps} gap(s): the provider returned no candles there' if self.gaps else '')

    def _overdue(self, last, now):
        return T.end_ms(self.tf, T.end_ms(self.tf, last)) <= now

    def _recount_gaps(self) -> None:
        c = self.candles
        self._positions = {r['open_ms']: i for i, r in enumerate(c)}
        self._missing = self._holes(self._positions)
        self._asked = {m: self._asked[m] for m in self._missing if m in self._asked}
        self.gaps = len(self._missing)
        self._gap_idx = [i for i in range(1, len(c)) if c[i]['open_ms'] != T.end_ms(self.tf, c[i - 1]['open_ms'])]

    def settle_ms(self, provider=None) -> int:
        provider = provider or self.provider
        override = (self.mgr.rt.get('finality_settle_ms') or {}).get(provider.id)
        return max(0, int(provider.finality_settle_ms if override is None else override))

    def _final_clock(self, provider, now: int) -> int:
        return now - self.settle_ms(provider)

    def _settle(self, bars, final_now: int):
        # A bar the venue may still revise is shown as the forming candle, not closed.
        return [replace(b, closed=False) if b.closed and T.end_ms(self.tf, b.open_ms) > final_now else b
                for b in bars]

    def _ordered(self, bars):
        # A response has no provider revision numbers. Last observation wins
        # within a poll, but a partial may never displace a finalized candle.
        # An invalid row is quarantined (counted, never stored or analysed): it must not stop the valid rows of the
        # same page, so a bad candle stays a visible hole instead of freezing the series or forcing a venue fallback.
        rows = {}
        for b in bars:
            if not valid_ohlc(b):
                self._quarantined[b.open_ms] = self._quarantined.get(b.open_ms, 0) + 1
                if len(self._quarantined) > QUARANTINE_MAX:
                    self._quarantined.pop(min(self._quarantined))
                continue
            if b.closed or b.open_ms not in rows or not rows[b.open_ms].closed:
                rows[b.open_ms] = b
        return [rows[k] for k in sorted(rows)]

    def _poll(self) -> None:
        provider = self.provider
        now = provider.server_time_ms()                       # clock BEFORE the data
        self._clock = (now, time.monotonic())
        with self.lock:
            # Cursor: re-read the last few closed candles (corrections) and
            # everything after them; page until the provider has no more.
            horizon = min(max(3, int(self.mgr.rt.get('revision_bars', 32))), provider.max_limit)
            start = self.candles[-min(horizon, len(self.candles))]['open_ms'] if self.candles else None
            holes = self._pending_gaps() or list(self._missing)
        bars: list[Bar] = []
        covered = []                # [first, last] open times this poll asked the provider for
        if holes and time.monotonic() >= self._repair_due:
            target = holes[self._repair_cursor % len(holes)]
            self._repair_cursor += 1
            if start is not None and target < start:
                try:
                    page, end, _ = self._ask(provider, target, start, now)
                except ProviderError as exc:
                    if getattr(exc, 'retry_after', 0):
                        raise                            # told to slow down: no further request now
                    page, end = [], target               # old history unavailable: new candles still go on
                bars.extend(page)
                recovered = any(b.open_ms == target for b in bars)
                self._repair_failures = 0 if recovered else min(6, self._repair_failures + 1)
                self._repair_due = 0 if recovered else time.monotonic() + (
                    2 if self._pending_gaps() else 2 ** self._repair_failures)
                covered.append((target, end))
        if start is None:
            bars = provider.klines(self.symbol, self.tf, 3, now_ms=now)
        else:
            for page_no in range(50):
                page = provider.klines(self.symbol, self.tf, provider.max_limit, start_ms=start, now_ms=now)
                bars.extend(page)
                if page_no == 0 and len(page) >= provider.max_limit:
                    self._set_status('backfilling', 'catching up after a disconnect')
                if len(page) < provider.max_limit or not page:
                    break
                nxt = T.end_ms(self.tf, page[-1].open_ms)
                if nxt <= start or nxt > now:
                    break
                start = nxt
        # Some providers bound the query window or no longer retain this
        # cursor. Still observe the tail, recording the discontinuity.
        final_now = self._final_clock(provider, now)
        if self.candles and self._overdue(self.candles[-1]['open_ms'], final_now) and not any(
                b.open_ms > self.candles[-1]['open_ms'] for b in bars):
            bars.extend(provider.klines(self.symbol, self.tf, 3, now_ms=now))
        bars, now = self._settle(bars, final_now), final_now
        with self.lock:
            if provider is not self.provider:
                return
            self.received_ms = time.time_ns() // 1_000_000
            self._apply(bars)
            if start is not None:
                covered.append((start, max((b.open_ms for b in bars if b.closed), default=start)))
            for a, z in covered:
                self._answered(self._asked, self._missing, a, z, start if start is not None else 0)
            self._freshness(now)

    def _apply(self, bars: list[Bar]) -> None:  # lock held
        ordered = self._ordered(bars)
        partial = next((rec_of(b) for b in ordered if not b.closed and
                        (not self.candles or b.open_ms > self.candles[-1]['open_ms'])), None)
        fresh = [rec_of(b) for b in ordered if b.closed and
                 (not self.candles or b.open_ms >= self.candles[0]['open_ms'])]
        with self.store.lock:
            self.store.append(fresh)
            committed = self.store.committed(r['open_ms'] for r in fresh)
            self.committed_ms = time.time_ns() // 1_000_000
        inserted = False
        silent = []          # finals that clients get through history.reset instead of their own event
        last = self.candles[-1]['open_ms'] if self.candles else None
        for ms, rec in committed.items():
            if last is None or ms > last:
                if last is not None and ms != T.end_ms(self.tf, last):
                    self._missing.append(T.end_ms(self.tf, last))
                    self._gap_idx.append(len(self.candles))
                    self.gaps += 1
                    self._emit('gap.detected', missing_from_utc=T.iso(T.end_ms(self.tf, last)), next_open_utc=T.iso(ms))
                self._positions[ms] = len(self.candles)
                self.candles.append(rec)
                last = ms
                if inserted:
                    silent.append(('candle.closed', rec, 'final_settled'))
                else:
                    self._candle_event('candle.closed', rec, len(self.candles) - 1, True, 'final_settled')
            elif ms in self._positions:
                i = self._positions[ms]
                if ms in self._native:                     # I10: the settled REST candle vs the stream's own final
                    self._native.discard(ms)
                    p = self.parity
                    p['compared'] += 1
                    if self.candles[i] == rec:
                        p['equal'] += 1
                        p['streak'] += 1
                    else:
                        p['corrected'] += 1
                        p['streak'] = 0
                if self.candles[i] != rec:
                    self.candles[i] = rec
                    if inserted:
                        silent.append(('candle.corrected', rec, 'corrected'))
                    else:
                        self._candle_event('candle.corrected', rec, i, True, 'corrected')
            else:
                self.candles.append(rec)
                silent.append(('candle.closed', rec, 'final_settled'))
                inserted = True
        if self._native and committed:                     # native finals REST can no longer verify: reported, not hidden
            newest = max(committed)
            for ms in [m for m in self._native if m < newest]:    # REST answered past it without it
                self._native.discard(ms)
                self.parity['missing_reference'] += 1
        if inserted:
            self.candles.sort(key=lambda r: r['open_ms'])
            self._recount_gaps()
            for typ, rec, finality in silent:
                self._candle_event(typ, rec, self._positions[rec['open_ms']], True, finality, live=False)
            self._emit('history.reset', rows=len(self.candles), reason='late candle filled a gap')
            if self.mgr.engine is not None:   # same series, changed history: report what it adds or takes back
                head = self.head_seq()       # the rebase covers every stored revision: its ack moves the offset
                self.mgr.engine.submit_rebase(self.id, self.engine_meta(), list(self.candles),
                                              **({} if head is None else {'seq': head}))
        if partial and last is not None and partial['open_ms'] <= last:
            partial = None
        if self.ws_up and self.transport == 'ws':
            return            # the stream owns the forming candle; a REST snapshot is older
        if partial != self.partial:
            self.partial = partial
            if partial is None:
                self._emit('candle.partial', closed=False, candle=None)
            else:
                self._candle_event('candle.partial', partial, len(self.candles), False, 'forming')

    # ---- V7 stream (path A forming, path B native final) ----------------------
    def _attach_stream(self) -> None:
        hub = self.mgr.hub_for(self.provider)
        if hub is None:
            return
        self._hub, self._sink = hub, StreamSink(self, self.lineage_id)
        hub.add(self.provider.ws_streams(self.symbol, self.tf), self._sink)

    def _detach_stream(self) -> None:
        hub, self._hub = getattr(self, '_hub', None), None
        if hub is not None:
            hub.remove(self._sink)
        self.ws_up = False

    def on_stream_state(self, up: bool, detail: str, lineage: str | None = None) -> None:      # hub thread
        with self._alock:
            if lineage is not None and lineage != self.lineage_id:
                return                 # message of a provider this series no longer uses
            if not up:
                self._form = None      # the cache may have missed trades; REST partial takes over
            self._inbox.append(('state', up, detail))
        self._wake.set()

    def on_stream(self, stream: str, kind: str, payload, receive_ms: int, lineage: str | None = None) -> None:   # hub thread
        self.last_stream_ms = receive_ms
        if kind == 'kline':
            bar, src = payload
            with self._alock:
                if lineage is not None and lineage != self.lineage_id:
                    return
                if bar.closed:
                    if len(self._inbox) >= INBOX_MAX:
                        # Bounded: the stream thread is far behind. The final is NOT lost: it is committed by the
                        # venue's REST history, which the series thread polls now (same path as a missed close).
                        self.inbox_shed += 1
                        self.next_due = time.monotonic()
                        self._wake.set()
                        return
                    self._inbox.append(('final', bar, src, receive_ms, self.lineage_id))
                    self.inbox_peak = max(self.inbox_peak, len(self._inbox))
                    self._wake.set()
                    return
                f = self._form
                if f is None or bar.open_ms > f['open_ms']:
                    self._form = {'open_ms': bar.open_ms, 'open': bar.open, 'high': bar.high, 'low': bar.low,
                                  'close': bar.close, 'volume': bar.volume, 'E': src, 'tE': 0, 'recv': receive_ms}
                elif bar.open_ms == f['open_ms']:
                    f.update(open=bar.open, high=max(f['high'], bar.high), low=min(f['low'], bar.low),
                             volume=bar.volume, recv=receive_ms)
                    if src is None or src >= f['tE']:      # no venue time (OKX): arrival order
                        f['close'] = bar.close
                    if src is not None:
                        f['E'] = src if f['E'] is None else max(f['E'], src)
                else:
                    return
                self._form_dirty = True
        elif kind == 'trade':
            trade_ms, price, src = payload
            if not math.isfinite(price) or price <= 0:
                return
            with self._alock:
                if lineage is not None and lineage != self.lineage_id:
                    return
                f = self._form
                if f is None or trade_ms < f['open_ms']:
                    return              # no snapshot yet, or a late trade of a finalized candle
                end = T.end_ms(self.tf, f['open_ms'])
                if trade_ms >= end:
                    for _ in range(3):  # trades may skip a whole quiet candle
                        if trade_ms < T.end_ms(self.tf, end):
                            break
                        end = T.end_ms(self.tf, end)
                    else:
                        return
                    self._form = {'open_ms': end, 'open': price, 'high': price, 'low': price, 'close': price,
                                  'volume': None, 'E': src, 'tE': src, 'recv': receive_ms}
                else:
                    f.update(high=max(f['high'], price), low=min(f['low'], price), close=price,
                             tE=src, E=src if f['E'] is None else max(f['E'], src), recv=receive_ms)
                self._form_dirty = True
        else:
            return
        self._wake.set()

    def pump(self) -> float | None:
        """Series thread: apply queued stream finals in order, then the forming
        update. Returns seconds until a held forming update may be sent."""
        while self._inbox:
            try:
                item = self._inbox.popleft()
            except IndexError:                 # cleared by a provider switch
                break
            if item[0] == 'final':
                self._on_final(*item[1:])
            elif item[0] == 'state':
                self._on_state(item[1], item[2])
        if self._pending_finals:
            self._retry_pending()
        return self._maybe_partial()

    def _on_state(self, up: bool, detail: str) -> None:
        if up == self.ws_up:
            return
        self.ws_up = up
        if not up:
            self.stream_errors += 1
            self.next_due = time.monotonic()      # REST takes over immediately and repairs any gap
        with self.lock:
            self._emit('feed.status', transport='ws', status=self.status,
                       detail=('stream connected' if up else 'stream reconnecting; REST polling meanwhile'))

    def _provider_now(self) -> int | None:
        clock = getattr(self, '_clock', None)
        return None if clock is None else int(clock[0] + (time.monotonic() - clock[1]) * 1000)

    def _on_final(self, bar: Bar, src: int, receive_ms: int, lineage: str) -> None:
        if not native_final_allowed(self.provider, bool(self.mgr.rt.get('strict_native_final', False))):
            return                     # finals of this venue come from the REST settle rule only (I10 promotion rule)
        if not valid_ohlc(bar):
            self.stream_errors += 1
            self.next_due = time.monotonic()
            return
        normalize_ms = time.time_ns() // 1_000_000
        with self.lock:
            if not self.bootstrapped or lineage != self.lineage_id:
                return
            last = self.candles[-1]['open_ms'] if self.candles else None
            if last is not None and bar.open_ms <= last:
                i = self._positions.get(bar.open_ms)
                old = self.candles[i] if i is not None else None
                if old is None or any(old[k] != v for k, v in rec_of(bar).items() if k != 'revision'):
                    self.next_due = time.monotonic()   # REST history decides corrections
                return
            if last is not None and bar.open_ms != T.end_ms(self.tf, last):
                self._pending_finals[bar.open_ms] = (bar, src, receive_ms, lineage)
                while len(self._pending_finals) > PENDING_FINALS_MAX:
                    del self._pending_finals[max(self._pending_finals)]   # REST repairs the far end later
                self.next_due = time.monotonic()       # repair the gap through REST first, never skip
                return
            with self.store.lock:
                self.store.append([rec_of(bar)])
                rec = self.store.committed([bar.open_ms])[bar.open_ms]
            commit_ms = time.time_ns() // 1_000_000
            self.received_ms, self.committed_ms = receive_ms, commit_ms
            self._positions[bar.open_ms] = len(self.candles)
            self.candles.append(rec)
            self._native.add(bar.open_ms)
            self._pending_finals.pop(bar.open_ms, None)
            if self.partial and self.partial['open_ms'] <= bar.open_ms:
                self.partial = None
            self._candle_event('candle.closed', rec, len(self.candles) - 1, True, 'final_native', transport='ws',
                               source_event_ms=src, trace={'receive_ms': receive_ms, 'normalize_ms': normalize_ms,
                                                           'commit_ms': commit_ms})
            now = self._provider_now()
            if now is not None:
                self._freshness(max(now, T.end_ms(self.tf, bar.open_ms)))
        with self._alock:
            if self._form is not None:
                self._form_dirty = True   # the held next forming candle may go out now

    def _retry_pending(self) -> None:
        for _ in range(PENDING_FINALS_MAX):       # a burst arriving in reverse order is applied in one pass
            with self.lock:
                last = self.candles[-1]['open_ms'] if self.candles else None
                for k in [k for k in self._pending_finals if last is not None and k <= last]:
                    del self._pending_finals[k]       # REST already closed it
                nxt = self._pending_finals.get(T.end_ms(self.tf, last)) if last is not None else None
                before = len(self.candles)
            if not nxt:
                return
            self._on_final(*nxt)
            with self.lock:
                if len(self.candles) == before:
                    return

    def _maybe_partial(self) -> float | None:
        if not self._form_dirty or not self.ws_up:
            return None
        wait = self._last_partial_mono + PARTIAL_MIN_S - time.monotonic()
        if wait > 0:
            return wait
        with self._alock:
            f = dict(self._form) if self._form else None
            self._form_dirty = False
        if not f:
            return None
        with self.lock:
            if not self.bootstrapped or not self.candles:
                return None
            # Only the exact next candle: while the previous final is still in
            # flight, hold the new forming candle instead of drawing it one slot early.
            if f['open_ms'] != T.end_ms(self.tf, self.candles[-1]['open_ms']):
                return None
            rec = {'open_ms': f['open_ms'], 'open': f['open'], 'high': f['high'], 'low': f['low'],
                   'close': f['close'], 'volume': f['volume'], 'revision': 1}
            if rec == self.partial:
                return None
            self.partial = rec
            self._candle_event('candle.partial', rec, len(self.candles), False, 'forming', transport='ws',
                               source_event_ms=f['E'], trace={'receive_ms': f['recv'],
                                                              'normalize_ms': time.time_ns() // 1_000_000})
        self._last_partial_mono = time.monotonic()
        return None

    def run_stream(self) -> None:
        """Second worker of a streamed series: never does network I/O, so a slow
        REST request can not delay a final or a forming update."""
        timeout = 1.0
        while not self.stopped.is_set():
            self._wake.wait(timeout)
            self._wake.clear()
            try:
                wait = self.pump()
            except Exception as exc:     # report, keep the worker alive; REST still runs
                wait = None
                self.stream_errors += 1
                try:
                    self._set_status('error', f'stream worker error: {type(exc).__name__}')
                except Exception:
                    pass
            timeout = wait if wait is not None else 1.0

    # ---- views ---------------------------------------------------------------
    def _cached_rows(self) -> list[dict]:   # lock held
        """Closed rows already stored for THIS lineage's folder, shown (flagged `cached`) while the first bootstrap
        cannot complete, e.g. the app was restarted while the venue is unreachable. Display only: never an event,
        never engine input; the next successful bootstrap replaces it through history.reset. Rows the local clock
        has not closed (plus the settle margin) are left out."""
        if self._cache is None:
            horizon = time.time_ns() // 1_000_000 - self.settle_ms()
            try:
                with self.store.lock:
                    rows = [r for r in self.store.load() if T.end_ms(self.tf, r['open_ms']) <= horizon]
            except OSError:
                rows = []
            self._cache = rows[-int(self.mgr.rt['history_limit']):]
        return self._cache

    def _showing_cache(self) -> bool:
        return not self.bootstrapped and self.failures > 0 and bool(self._cached_rows())

    def structure(self) -> dict:
        """Structural continuity of the retained closed history, separate from transport freshness (`status`)."""
        with self.lock:
            rows = self._cached_rows() if self._showing_cache() else self.candles
            idx = self._gap_idx if rows is self.candles else [
                i for i in range(1, len(rows)) if rows[i]['open_ms'] != T.end_ms(self.tf, rows[i - 1]['open_ms'])]
            spans = [{'missing_from': T.iso(T.end_ms(self.tf, rows[i - 1]['open_ms'])), 'next_open': T.iso(rows[i]['open_ms']),
                      'next_index': i} for i in idx[-20:]]
            return {'continuity': 'uncertain' if idx else 'continuous', 'unresolved_gaps': len(idx),
                    'gap_spans': spans, 'policy': STRUCTURE_POLICY}

    def continuity_at(self, index: int) -> str:
        """'uncertain' when the 3-candle window that confirms a swing at `index` contains both sides of a hole."""
        with self.lock:
            g = self._gap_idx
            at = bisect.bisect_left(g, index - 1)
            return 'uncertain' if at < len(g) and g[at] <= index else 'continuous'

    def snapshot(self) -> dict:
        with self.lock:
            cached = self._showing_cache()
            rows = self._cached_rows() if cached else self.candles
            candles = [self.ui_candle(r, i, rows) for i, r in enumerate(rows)]
            label = T.LABELS[self.tf]
            meta = {'source': f'{self.provider.name} {self.symbol}', 'rows': len(candles),
                    'volume_present': any(c['volume'] is not None for c in candles),
                    'timeframe': self.tf, 'timezone': 'UTC',
                    'interval_seconds': (T.FIXED_MS.get(self.tf, 0) // 1000), 'gaps': self.gaps,
                    'first_time': candles[0]['time'] if candles else None,
                    'last_time': candles[-1]['time'] if candles else None,
                    'provider': self.provider.id, 'venue': self.provider.venue, 'symbol': self.symbol,
                    'series_key': self.series_key, 'lineage_id': self.lineage_id, 'live': True, 'cached': cached}
            warnings = []
            if self.gaps:
                warnings.append(f'{self.gaps} gap(s): provider has no candle for some intervals; nothing was fabricated.')
            if cached:
                warnings.append('Provider unreachable: showing the closed history stored earlier (cached, not live).')
            return {'candles': candles, 'meta': meta, 'warnings': warnings,
                    'dataset': {'id': 'live:' + self.id, 'name': f'{self.symbol} · {label} · {self.provider.name} · LIVE',
                                'filename': f'{self.provider.id}_{self.symbol}_{self.tf}', 'builtin': True, 'live': True},
                    'live': self.status_view()}

    def status_view(self) -> dict:
        with self.lock:
            return {'subscription_id': self.id, 'boot': BOOT_ID, 'lineage_id': self.lineage_id, 'status': self.status, 'detail': self.detail,
                    'provider': self.provider.id, 'symbol': self.symbol, 'timeframe': self.tf,
                    'series_key': self.series_key, 'warmup': self.store.truncated,
                    'bootstrapped': self.bootstrapped, 'closed_rows': len(self.candles), 'gaps': self.gaps,
                    'cached': self._showing_cache(), 'structure': self.structure(),
                    'quarantined_rows': len(self._quarantined),
                    'native_final': {'active': native_final_allowed(
                        self.provider, bool(self.mgr.rt.get('strict_native_final', False))),
                        'promotion': native_final_status(self.provider.id, NATIVE_FINAL_MIN_EQUAL),
                        'live_parity': dict(self.parity), 'unverified': len(self._native)},
                    'gaps_pending': len(self._pending_gaps()),
                    'last_event_id': self.seq, 'quiet_retries': self.quiet_retries,
                    'partial': self.ui_candle(self.partial, len(self.candles)) if self.partial else None,
                    'listeners': len(self.listeners), 'autostart': self.autostart,
                    'transport': 'ws' if (self.ws_up and self.transport == 'ws') else 'rest',
                    'stream_errors': self.stream_errors,
                    'queues': {'inbox': len(self._inbox), 'inbox_peak': self.inbox_peak, 'inbox_capacity': INBOX_MAX,
                               'inbox_shed': self.inbox_shed,
                               'listener_max': max([l.queue.qsize() for l in self.listeners] or [0]),
                               'listener_capacity': QUEUE_SIZE},
                    'freshness_ms': (None if self.received_ms is None and self.last_stream_ms is None else
                                     time.time_ns() // 1_000_000 - max(self.received_ms or 0, self.last_stream_ms or 0)),
                    'storage': str(self.store.dir.relative_to(self.mgr.root)).replace('\\', '/')}

    # ---- worker ----------------------------------------------------------------
    def run(self) -> None:
        idle = float(self.mgr.rt['idle_release_minutes']) * 60
        while not self.stopped.is_set():
            try:
                if self.listeners:
                    self.last_listener_seen = time.monotonic()
                elif not self.autostart and self.id not in self.mgr.pinned and time.monotonic() - self.last_listener_seen > idle:
                    self.mgr.release(self.id)
                    break
                wait = self.next_due - time.monotonic()
                if wait > 0:
                    self.stopped.wait(min(wait, 1.0))
                    continue
                self.step()
            except Exception as exc:   # last-resort guard: report and keep the worker alive
                self.next_due = time.monotonic() + 30
                try:
                    self._set_status('error', f'worker error: {type(exc).__name__}: {exc}')
                except Exception:
                    pass


# Closed M15 candles next to a chart that cannot show a trading session exactly (sessions indicator, Feedback 5 F4b).
COMPANION_STEP = T.FIXED_MS['M15']
COMPANION_SPAN = 8 * T.FIXED_MS['D1']      # one answer: 5 days of sessions before any cursor inside the newest 3 days of the block
COMPANION_GRID = 3 * T.FIXED_MS['D1']      # a block in the past ends on this grid, so the number of different answers is bounded
COMPANION_PAST = 400 * T.FIXED_MS['D1']    # the oldest block; the endpoint refuses others, and blocks that have not begun
COMPANION_KEEP = 64
COMPANION_JOBS = threading.BoundedSemaphore(2)   # venue slots are shared with the candles alerts need


class LiveManager:
    DERIVED_REPLAY = True      # G4: restart recovery from durable offsets (tests check this flag)

    def __init__(self, cfg: dict, fetch=None, start_threads: bool = True, hub_factory=None):
        self.cfg = cfg
        self.hub_factory = hub_factory   # tests inject a fake hub; None -> real StreamHub when threads run
        self.hubs: dict[str, object] = {}
        self.engine = None               # engine_worker.host.EngineHost (server-side canonical engine)
        self.signals: collections.deque = collections.deque(maxlen=1000)
        self.held_signals: collections.deque = collections.deque(maxlen=1000)   # NEW alerts held as gap-uncertain (I08)
        self._held_keys: set = set()
        self.signal_listeners: list = []
        self.pinned: frozenset = frozenset()   # series alert rules need (notifications/series.py): never released for being idle
        self.plugin_host = None          # plugins.runtime.PluginHost when plugins.enabled (display/export only)
        self.rt = cfg['realtime']
        self.st = cfg['storage']
        self.root = C.data_dir(cfg)
        ensure_layout(self.root)
        self.backend = str(self.st.get('backend', 'csv'))
        self.db = self.event_log = self.derived = None
        self._ack_hold: set = set()      # series whose derived signal write failed: offsets stay put until a restart
        if self.backend != 'csv':
            from .db import Derived, EventLog, open_db
            self.db = open_db(self.root / str(self.st.get('db_file', 'msas.sqlite3')))
            self.event_log = EventLog(self.db)
            self.derived = Derived(self.db)
        self.fetch = fetch
        self.start_threads = start_threads
        self.series: dict[str, Series] = {}
        self.stores: dict[tuple, SeriesStore] = {}
        self.lock = threading.RLock()
        self.stopped = threading.Event()
        self.last_cleanup: list[str] = []
        self._companions: dict[tuple, dict] = {}   # (provider, symbol, end) -> closed M15 candles, see companion()

    def make_provider(self, provider_id: str):
        if provider_id not in PROVIDERS:
            raise ProviderError(f'Unknown provider {provider_id!r}', permanent=True)
        kwargs = {'timeout': float(self.rt['request_timeout_seconds'])}
        if self.fetch:
            kwargs['fetch'] = self.fetch
        return PROVIDERS[provider_id](**kwargs)

    def transport_for(self, provider) -> str:
        mode = str(self.rt.get('transport', 'auto')).lower()
        streamable = bool(getattr(provider, 'ws_url', None)) and (self.start_threads or self.hub_factory is not None)
        return 'ws' if mode in ('auto', 'ws') and streamable else 'rest'

    def hub_for(self, provider):
        """One shared stream connection per provider endpoint."""
        with self.lock:
            if self.stopped.is_set():
                return None
            hub = self.hubs.get(provider.ws_url)
            if hub is None:
                fresh = self.make_provider(provider.id)
                hub = self.hub_factory(fresh) if self.hub_factory else StreamHub(fresh)
                self.hubs[provider.ws_url] = hub
            return hub

    def store_for(self, provider: str, symbol: str, tf: str) -> SeriesStore:
        """One store (one writer lock) per venue series folder."""
        with self.lock:
            key = (provider, symbol, tf)
            if key not in self.stores:
                if self.backend == 'csv':
                    self.stores[key] = SeriesStore(self.root, provider, symbol, tf)
                else:
                    from .db import ShadowSeriesStore, SqliteSeriesStore
                    lite = SqliteSeriesStore(self.db, self.root, provider, symbol, tf)
                    self.stores[key] = (lite if self.backend == 'sqlite' else
                                        ShadowSeriesStore(SeriesStore(self.root, provider, symbol, tf), lite))
            return self.stores[key]

    def allowed(self) -> list[str]:
        extras = [p for p in self.rt.get('additional_providers', []) if p in EXTRA_PROVIDERS]
        return list(REAL_PROVIDERS) + extras + (['simulated'] if self.rt.get('simulator') else [])

    def providers(self) -> list[dict]:
        return [PROVIDERS[p]().capabilities() for p in self.allowed()]

    def subscribe(self, provider: str, symbol: str, tf: str, autostart: bool = False) -> Series:
        provider = provider or self.rt['default_provider']
        if provider not in self.allowed():
            raise ValueError(f'Unknown provider {provider!r}')
        symbol = PROVIDERS[provider]().check_symbol(symbol)
        T.check(tf)
        if tf not in PROVIDERS[provider].intervals:
            raise ValueError(f'{provider} does not offer {tf}')
        key = f'{provider}:{symbol}:{tf}'
        with self.lock:
            if key in self.series:
                s = self.series[key]
                s.autostart = s.autostart or autostart
                s.last_listener_seen = time.monotonic()
                return s
            if len(self.series) >= int(self.rt['max_subscriptions']):
                raise ValueError(f'Too many live subscriptions (max {self.rt["max_subscriptions"]})')
            s = Series(self, provider, symbol, tf, autostart)
            self.series[key] = s
        if self.start_threads:
            s.thread = threading.Thread(target=s.run, name=f'live-{key}', daemon=True)
            s.thread.start()
            if s.transport == 'ws':
                threading.Thread(target=s.run_stream, name=f'stream-{key}', daemon=True).start()
        return s

    def companion(self, key: str, end: int | None = None) -> dict | None:
        """Closed M15 candles of the instrument of a running series: the newest 8 days, or the 8 days before ``end``. Not a subscription: no worker,
        no stream, no storage, no alerts. The venue is asked once per closed M15 candle (once per block of the past), whatever the number of
        charts; a late or failed answer keeps the last good candles and is asked for again after 15, 30, ... 900 seconds."""
        s = self.series.get(key)
        if s is None:
            return None
        with s.lock:
            provider_id = s.provider.id
        with self.lock:
            k = (provider_id, s.symbol, end)
            e = self._companions.pop(k, None) or {'lock': threading.Lock(), 'rows': [], 'end': 0, 'clock': None, 'retry': 0.0, 'misses': 0, 'error': ''}
            self._companions[k] = e                                     # last used, last dropped
            while len(self._companions) > COMPANION_KEEP:
                self._companions.pop(next(iter(self._companions)))
        with e['lock']:
            clock = lambda: e['clock'][0] + int((time.monotonic() - e['clock'][1]) * 1000)
            if (not e['clock'] or e['end'] < self._companion_due(s, clock(), end)) and time.monotonic() >= e['retry']:
                try:
                    with COMPANION_JOBS:
                        provider = self.make_provider(provider_id)
                        now = provider.server_time_ms()                 # clock BEFORE the data
                        e['clock'] = (now, time.monotonic())
                        due = self._companion_due(s, now, end)
                        rows = self._companion_rows(provider, s.symbol, due, now)
                    if rows:
                        e['rows'] = rows
                    # A block of the past is complete once it was answered; the newest candle may still be on its way.
                    e['end'] = due if end is not None else rows[-1][0] + COMPANION_STEP if rows else 0
                    e['error'] = '' if e['end'] >= due else 'the newest M15 candle is not available yet'
                except ProviderError as exc:
                    e['error'], wait = str(exc), exc.retry_after
                else:
                    wait = 0
                e['misses'] = e['misses'] + 1 if e['error'] else 0
                e['retry'] = time.monotonic() + max(wait, min(900, 15 * 2 ** min(e['misses'] - 1, 6))) if e['error'] else 0.0
            if e['error']:
                next_ms = max(0, int((e['retry'] - time.monotonic()) * 1000))
            else:
                next_ms = None if end is not None else max(0, e['end'] + COMPANION_STEP + s.settle_ms() - clock())
            return {'provider': provider_id, 'symbol': s.symbol, 'timeframe': 'M15', 'end': end, 'rows': e['rows'],
                    'stale': bool(e['error']), 'error': e['error'], 'next_ms': next_ms}

    @staticmethod
    def _companion_due(s: Series, now: int, end: int | None) -> int:
        """End of the last M15 candle that is final by the provider clock (at most ``end``)."""
        return min((now - s.settle_ms()) // COMPANION_STEP * COMPANION_STEP, end or 1 << 62)

    @staticmethod
    def _companion_rows(provider, symbol: str, due: int, now: int) -> list[list]:
        at, rows = due - COMPANION_SPAN, {}
        for _ in range(12):                                             # the smallest page of a venue is 100 candles, the block has 768
            page = provider.klines(symbol, 'M15', provider.max_limit, start_ms=at, now_ms=now)
            rows.update((b.open_ms, [b.open_ms, b.high, b.low]) for b in page
                        if b.closed and due - COMPANION_SPAN <= b.open_ms < due and valid_ohlc(b))
            after = max((b.open_ms for b in page), default=at + (provider.max_limit - 1) * COMPANION_STEP) + COMPANION_STEP
            if after <= at or after >= due:
                break
            at = after
        return [rows[k] for k in sorted(rows)]

    def get(self, key: str) -> Series | None:
        return self.series.get(key)

    def release(self, key: str) -> None:
        with self.lock:
            s = self.series.pop(key, None)
        if s:
            if self.engine is not None:
                self.engine.submit_close(key)
            s.stopped.set()
            s._wake.set()
            s._detach_stream()
            s._set_status('offline', 'subscription released')

    def run_cleanup(self) -> list[Path]:
        with self.lock, contextlib.ExitStack() as locks:
            for store in self.stores.values():
                locks.enter_context(store.lock)
            deleted = cleanup(self.root, int(self.st['retention_days']),
                              self.st.get('retention_days_by_timeframe'), managed_only=True)
            affected = {p.parent for p in deleted}
            for store in self.stores.values():
                if store.dir in affected:
                    store._latest = None
                    store.truncated = True
        self.last_cleanup = [str(p.relative_to(self.root)) for p in deleted]
        return deleted

    def _cleanup_loop(self) -> None:
        period = max(1.0, float(self.st['cleanup_interval_minutes'])) * 60
        while not self.stopped.is_set():
            try:
                self.run_cleanup()
            except OSError as exc:
                print('market_data cleanup failed:', exc, flush=True)
            self.stopped.wait(period)

    def start_engine(self, host=None) -> None:
        """Server-side canonical engine for alerts (no browser needed). 'auto':
        on when Node is installed; failures leave the gateway running without it."""
        mode = str(self.rt.get('engine_worker', 'auto')).lower()
        if host is None and (mode == 'off' or not self.start_threads):
            return
        try:
            if host is None:
                from engine_worker.host import EngineHost, find_node
                if not find_node():
                    print('engine worker off: node not found', flush=True)
                    return
                host = EngineHost(on_records=self._on_records, history=self._engine_history, on_ack=self._on_ack).start()
            if getattr(host, 'on_ack', 1) is None:      # an injected host: durable offsets move on its acknowledgements
                host.on_ack = self._on_ack
            self.engine = host
        except Exception as exc:
            print('engine worker failed to start:', exc, flush=True)

    def _engine_history(self, key: str):
        s = self.series.get(key)
        if s is None:
            return None
        with s.lock:
            return s.engine_meta(), list(s.candles)

    def _on_ack(self, key: str, msg: dict, reply: dict) -> None:
        """The engine answered the request that covers ledger revisions up to msg['_seq']: they are done."""
        s = self.series.get(key)
        skey = s.skey if s is not None else None
        if not skey or reply.get('op') == 'error' or key in self._ack_hold:
            return
        done = [p['seq'] for p in self.derived.pending(skey) if p['seq'] <= msg['_seq']]
        if done:
            self.derived.commit(skey, [], [], done)

    def _on_records(self, key: str, records: list, reply: dict) -> None:
        s = self.series.get(key)
        if self.derived is not None and s is not None and s.skey and records:
            from .db import signal_event
            try:      # durable derived events (internal; no delivery here) BEFORE listeners or the offset move
                self.derived.commit(s.skey, [signal_event(s.series_key, r) for r in records], [], [])
            except OSError:
                self._ack_hold.add(key)   # the revisions stay pending: replayed (idempotent ids) after a restart
        now = time.time_ns() // 1_000_000
        if reply.get('op') == 'rebased':
            # Catch-up after downtime or a gap fill: alerts are for recent candles. Corrections always pass.
            age = (self.cfg.get('notifications') or {}).get('max_age_timeframes', 2)
            oldest = reply['count'] - max(REPLAY_CANDLES, math.ceil(age) + 1)
            records = [r for r in records if r['status'] != 'new' or r['candle']['index'] >= oldest]
        s = self.series.get(key)
        hold_on = bool(self.rt.get('hold_uncertain_signals', True))
        for rec in records:
            entry = {'key': key, 'received_ms': now, 'record': rec, 'continuity': 'continuous'}
            index = (rec.get('candle') or {}).get('index')
            if s is not None and isinstance(index, int):
                entry['continuity'] = s.continuity_at(index)
            self.signals.append(entry)
            dedupe = rec.get('dedupe_key')
            if hold_on and entry['continuity'] == 'uncertain' and rec.get('status') == 'new':
                # I08: a swing confirmed by a window that spans an unresolved hole is not a definitive alert
                self.held_signals.append(entry)
                self._held_keys.add((key, dedupe))
                continue
            if (key, dedupe) in self._held_keys and rec.get('status') in ('update', 'retract'):
                if rec.get('status') == 'retract':
                    self._held_keys.discard((key, dedupe))
                continue                   # never announced, so nothing to update or take back
            for fn in list(self.signal_listeners):
                try:
                    fn(entry)
                except Exception as exc:
                    print('signal listener failed:', type(exc).__name__, flush=True)

    def recent_signals(self, key: str | None = None, limit: int = 100) -> list:
        rows = [e for e in list(self.signals) if key is None or e['key'] == key]
        return rows[-max(1, min(int(limit), 1000)):]

    def start(self) -> None:
        self.start_engine()
        if self.start_threads:
            threading.Thread(target=self._cleanup_loop, name='market-data-retention', daemon=True).start()
        for item in self.rt.get('autostart', []):
            for tf in item.get('timeframes', []):
                try:
                    self.subscribe(item.get('provider') or self.rt['default_provider'], item['symbol'], tf, autostart=True)
                except (ValueError, ProviderError) as exc:
                    print('autostart skipped:', item, tf, exc, flush=True)

    def stop(self) -> None:
        self.stopped.set()
        for key in list(self.series):
            self.release(key)
        for hub in list(self.hubs.values()):
            hub.stop()
        if self.engine is not None:
            self.engine.stop()
        if self.plugin_host is not None:
            self.plugin_host.stop()

    def public_config(self) -> dict:
        return {'enabled': True, 'default_provider': self.rt['default_provider'],
                'fallback_providers': self.rt.get('fallback_providers', []),
                'providers': self.providers(), 'timeframes': [{'id': tf, 'label': T.LABELS[tf]} for tf in T.TIMEFRAMES],
                'autostart': self.rt.get('autostart', []), 'poll_seconds': self.rt['poll_seconds'],
                'transport': self.rt.get('transport', 'auto'), 'contract': CONTRACT,
                'engine': self.engine.status() if self.engine is not None else None,
                'streams': [h.status() for h in list(self.hubs.values()) if hasattr(h, 'status')],
                'storage': {'data_dir': '.', 'retention_days': self.st['retention_days'],
                            'retention_days_by_timeframe': self.st.get('retention_days_by_timeframe', {})},
                'series': [s.status_view() for s in list(self.series.values())]}
