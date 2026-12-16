"""Supervisor for the persistent JS engine worker (engine_worker/worker.js).

Series threads call ``submit_*`` which only appends to an in-memory queue (it
never blocks ingestion and never drops a final). One dispatcher thread writes
requests in order and reads each reply; replies with ``records`` go to
``on_records(key, records, reply)``.

Bounded memory (G5, I18): at most ``capacity`` requests are held in memory. Beyond that every new
request goes, in arrival order, to a disk-backed spool (an anonymous temporary file) and is read back
into the queue as it drains, so nothing is dropped, coalesced or reordered, and the in-memory backlog
and the queue age stay bounded by the capacity. Crash durability is not the spool's job: finals are
committed to the store before they are submitted, and the revision ledger (G4) replays whatever the
engine had not acknowledged after a restart. Acknowledged candles are kept as compact tuples.

Crash recovery: the host keeps exactly the candles the worker has ACKNOWLEDGED
(revisions included). A restarted worker is re-opened from those, never from the
gateway history, which may already hold a correction or a gap fill the old worker
had not seen. Every unacknowledged request is still queued and runs again, so its
signals, updates and retractions are emitted once.
"""
from __future__ import annotations

import collections
import itertools
import json
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

WORKER = Path(__file__).with_name('worker.js')


def find_node() -> str | None:
    return shutil.which('node')


class EngineHost:
    CAPACITY = 4096    # requests held in memory; the rest waits in the spool (never dropped)

    def __init__(self, node: str | None = None, on_records=None, history=None, timeout: float = 30.0, on_ack=None,
                 capacity: int | None = None):
        self.node = node or find_node()
        self.on_records = on_records or (lambda key, records, reply: None)
        self.on_ack = on_ack              # (key, msg, reply) after EVERY answered request: durable offsets (G4)
        self.history = history            # key -> (meta, candles) under the series lock
        self.timeout = timeout
        self.queue: collections.deque = collections.deque()
        self.qlock = threading.Lock()
        self.last_open: dict[str, int] = {}   # key -> open_ms of the last acknowledged candle
        self.wake = threading.Event()
        self.stopped = threading.Event()
        self.proc: subprocess.Popen | None = None
        self.meta: dict[str, dict] = {}   # key -> open message without candles
        self.acked: dict[str, int] = {}   # key -> number of candles the worker has
        self.known: dict[str, list[tuple]] = {}  # key -> the acknowledged candles (compact tuples, see _pack)
        self.capacity = max(1, int(capacity or self.CAPACITY))
        self._spool = None                 # temporary file of JSON lines, oldest first
        self._spool_read = 0               # read offset
        self.spooled = 0                   # requests currently in the spool
        self.spooled_total = 0
        self.spool_peak = 0
        self.answered = 0                  # requests answered by the worker (counter, never reset)
        self.appended = 0                  # append requests acknowledged
        self.restarts = 0
        self.errors = 0
        self.last_error = ''
        self.latency = collections.deque(maxlen=2000)   # (engine_ms, roundtrip_ms) per append
        self.thread: threading.Thread | None = None
        self.idle = threading.Event()
        self.idle.set()

    # ---- public (any thread, non-blocking) -----------------------------------
    def start(self) -> 'EngineHost':
        if not self.node:
            raise RuntimeError('node not found')
        self._spawn()
        self.thread = threading.Thread(target=self._run, name='engine-host', daemon=True)
        self.thread.start()
        return self

    def stop(self) -> None:
        self.stopped.set()
        self.wake.set()
        if self.proc:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    # `seq` (optional) is the revision_ledger sequence the request covers; it is never sent to the worker
    # (keys starting with '_' stay on the host) and comes back to ``on_ack`` with the reply.
    def submit_open(self, key: str, meta: dict, candles: list[dict]) -> None:
        self._put({'op': 'open', 'key': key, **meta, 'candles': [_slim(c) for c in candles]})

    def submit_rebase(self, key: str, meta: dict, candles: list[dict], seq: int | None = None) -> None:
        """The history changed as a whole (gap fill, catch-up after downtime): emit every signal difference."""
        self._put({'op': 'rebase', 'key': key, **meta, 'candles': [_slim(c) for c in candles], '_seq': seq})

    def submit_append(self, key: str, candle: dict, seq: int | None = None) -> None:
        self._put({'op': 'append', 'key': key, 'candle': _slim(candle), '_seq': seq})

    def submit_correct(self, key: str, index: int, candle: dict, seq: int | None = None) -> None:
        self._put({'op': 'correct', 'key': key, 'index': index, 'candle': _slim(candle), '_seq': seq})

    def submit_close(self, key: str) -> None:
        self._put({'op': 'close', 'key': key})

    def drain(self, timeout: float = 10.0) -> bool:
        """Test helper: wait until every queued request has been answered."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.queue and not self.spooled and self.idle.is_set():
                return True
            time.sleep(0.005)
        return False

    def status(self) -> dict:
        lat = sorted(x[1] for x in self.latency)
        eng = sorted(x[0] for x in self.latency)
        pick = (lambda v, q: round(v[min(len(v) - 1, int(q * (len(v) - 1)))], 3) if v else None)
        return {'running': bool(self.proc and self.proc.poll() is None), 'series': len(self.meta),
                'queued': len(self.queue), 'spooled': self.spooled, 'spooled_total': self.spooled_total,
                'spool_peak': self.spool_peak, 'capacity': self.capacity, 'answered': self.answered,
                'appended': self.appended, 'oldest_ms': self.metrics()['oldest_ms'],
                'restarts': self.restarts, 'errors': self.errors,
                'last_error': self.last_error, 'appends': len(lat),
                'engine_ms_p50': pick(eng, .5), 'engine_ms_p95': pick(eng, .95),
                'roundtrip_ms_p50': pick(lat, .5), 'roundtrip_ms_p95': pick(lat, .95),
                'roundtrip_ms_max': lat[-1] if lat else None}

    def metrics(self) -> dict:
        """Backlog depth (memory + spool) and age of the oldest unanswered request, in ms."""
        with self.qlock:
            head = self.queue[0] if self.queue else None
            depth = len(self.queue)
            spooled = self.spooled
        age = (time.perf_counter() - head['_enq']) * 1000 if head is not None else 0.0
        return {'queued': depth + spooled, 'memory': depth, 'spooled': spooled, 'oldest_ms': round(age, 3)}

    # ---- internals -------------------------------------------------------------
    def _put(self, msg: dict) -> None:
        msg['_enq'] = time.perf_counter()      # queue wait is part of the measured latency
        with self.qlock:
            self.idle.clear()
            if self.spooled or len(self.queue) >= self.capacity:
                self._spool_write(msg)          # FIFO: once spooling, everything newer waits behind it
            else:
                self.queue.append(msg)
        self.wake.set()

    def _spool_write(self, msg: dict) -> None:     # qlock held
        if self._spool is None:
            self._spool = tempfile.TemporaryFile(prefix='msas-engine-spool-')
            self._spool_read = 0
        self._spool.seek(0, 2)
        self._spool.write(json.dumps(msg, separators=(',', ':'), allow_nan=False).encode('utf-8') + b'\n')
        self.spooled += 1
        self.spooled_total += 1
        self.spool_peak = max(self.spool_peak, self.spooled)

    def _refill(self) -> None:
        """Move spooled requests back into memory, oldest first, while the queue is below half capacity."""
        with self.qlock:
            if not self.spooled or len(self.queue) > self.capacity // 2:
                return
            f = self._spool
            f.flush()
            f.seek(self._spool_read)
            while self.spooled and len(self.queue) < self.capacity:
                line = f.readline()
                if not line:
                    break
                self.queue.append(json.loads(line))
                self.spooled -= 1
            self._spool_read = f.tell()
            if not self.spooled:                 # drained: start the next spool empty
                f.close()
                self._spool = None

    def _spawn(self) -> None:
        self.proc = subprocess.Popen([self.node, str(WORKER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, encoding='utf-8', bufsize=1)
        ready = json.loads(self.proc.stdout.readline() or '{}')
        if ready.get('op') != 'ready':
            raise RuntimeError('engine worker did not start')
        self.engine_version = ready.get('engine_version')

    def _call(self, msg: dict) -> dict:
        wire = {k: v for k, v in msg.items() if not k.startswith('_')}
        self.proc.stdin.write(json.dumps(wire, separators=(',', ':')) + '\n')
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            raise BrokenPipeError('engine worker exited')
        return json.loads(line)

    def _recover(self) -> None:
        """Restart and re-open every series from its acknowledged candles; the queue is untouched."""
        self.restarts += 1
        try:
            if self.proc and self.proc.poll() is None:
                self.proc.kill()
        except OSError:
            pass
        self._spawn()
        for key, meta in list(self.meta.items()):
            reply = self._call({'op': 'open', 'key': key, **meta, 'candles': [_unpack(c) for c in self.known.get(key, [])]})
            if reply.get('op') != 'opened':
                raise RuntimeError(f"reopen failed: {reply.get('code')}")

    BATCH = 128   # requests pipelined per write; replies come back in the same order

    def _run(self) -> None:
        while not self.stopped.is_set():
            self._refill()
            if not self.queue:
                self.idle.set()
                self.wake.wait(1.0)
                self.wake.clear()
                continue
            # Pipeline: write a batch, then read one reply per sent request, in order.
            # Items leave the queue only after their reply, so a crash re-sends them.
            with self.qlock:
                batch = list(itertools.islice(self.queue, self.BATCH))   # not a copy of the whole backlog
            projected, plan = dict(self.last_open), []
            for msg in batch:
                dup = msg['op'] == 'append' and msg['candle']['open_ms'] <= projected.get(msg['key'], -1)
                if msg['op'] == 'append' and not dup:
                    projected[msg['key']] = msg['candle']['open_ms']
                elif msg['op'] in ('open', 'rebase'):
                    projected[msg['key']] = msg['candles'][-1]['open_ms'] if msg['candles'] else -1
                plan.append((msg, not dup))
            t0 = time.perf_counter()
            try:
                wire = ''.join(json.dumps({k: v for k, v in m.items() if not k.startswith('_')}, separators=(',', ':')) + '\n'
                               for m, send in plan if send)
                writer = None
                if wire:
                    # Write on a helper thread while this thread reads the replies:
                    # a large batch must never fill both pipe buffers (deadlock).
                    proc = self.proc

                    def write():
                        try:
                            proc.stdin.write(wire)
                            proc.stdin.flush()
                        except OSError:
                            pass        # the reader sees EOF and recovers
                    writer = threading.Thread(target=write, daemon=True)
                    writer.start()
                reopen = []
                for msg, send in plan:
                    reply = None
                    if send:
                        line = self.proc.stdout.readline()
                        if not line:
                            raise BrokenPipeError('engine worker exited')
                        reply = json.loads(line)
                    with self.qlock:
                        self.queue.popleft()
                    if reply is not None:
                        self.answered += 1
                        self._handle(msg, reply, t0, reopen)
                    elif self.on_ack is not None and msg.get('_seq') is not None:
                        try:                       # duplicate of a candle the worker already holds: nothing to learn
                            self.on_ack(msg.get('key'), msg, {'op': 'duplicate'})
                        except Exception as exc:
                            self.last_error = f'on_ack: {type(exc).__name__}'
                if writer is not None:
                    writer.join()
            except (OSError, ValueError, BrokenPipeError) as exc:
                self.errors += 1
                self.last_error = f'{type(exc).__name__}: {exc}'[:200]
                if self.stopped.is_set():
                    return
                try:
                    self._recover()
                except Exception as exc2:      # worker cannot start: keep requests, retry later
                    self.last_error = f'restart failed: {exc2}'[:200]
                    self.stopped.wait(2.0)
                continue
            for key in reopen:                 # resynchronise from the authoritative candles, emitting differences
                got = self.history(key)
                if got:
                    with self.qlock:
                        self.queue.appendleft({'op': 'rebase', 'key': key, **self.meta[key],
                                               'candles': [_slim(c) for c in got[1]]})

    def _handle(self, msg: dict, reply: dict, t0: float, reopen: list) -> None:
        rt = (time.perf_counter() - msg.get('_enq', t0)) * 1000
        op, key = msg['op'], msg.get('key')
        if reply.get('op') == 'error':
            self.errors += 1
            self.last_error = f"{reply.get('code')} {key}"
            if reply.get('code') == 'NOT_NEXT' and self.history and key in self.meta and key not in reopen:
                reopen.append(key)
            return
        if op in ('open', 'rebase'):
            self.meta[key] = {k: v for k, v in msg.items() if k not in ('op', 'key', 'candles') and not k.startswith('_')}
            self.acked[key] = reply.get('count', 0)
            self.known[key] = [_pack(c) for c in msg['candles']]
            self.last_open[key] = msg['candles'][-1]['open_ms'] if msg['candles'] else -1
        elif op == 'append':
            self.acked[key] = reply.get('index', -1) + 1
            self.last_open[key] = msg['candle']['open_ms']
            self.known[key].append(_pack(msg['candle']))
            self.appended += 1
            self.latency.append((reply.get('engine_ms') or 0.0, rt))
        elif op == 'correct' and not reply.get('stale'):
            self.known[key][reply['index']] = _pack(msg['candle'])
        elif op == 'close':
            self.meta.pop(key, None)
            self.known.pop(key, None)
            self.acked.pop(key, None)
            self.last_open.pop(key, None)
        if reply.get('records'):
            try:
                self.on_records(key, reply['records'], reply)
            except Exception as exc:
                self.last_error = f'on_records: {type(exc).__name__}'
        if self.on_ack is not None and msg.get('_seq') is not None:
            try:
                self.on_ack(key, msg, reply)
            except Exception as exc:                 # the revision stays pending and is replayed after a restart
                self.last_error = f'on_ack: {type(exc).__name__}'


_FIELDS = ('open_ms', 'open', 'high', 'low', 'close', 'volume', 'revision')


def _pack(c: dict) -> tuple:
    return tuple(c.get(k) for k in _FIELDS)


def _unpack(t: tuple) -> dict:
    return dict(zip(_FIELDS, t))


def _slim(c: dict) -> dict:
    return {'open_ms': c['open_ms'], 'open': c['open'], 'high': c['high'], 'low': c['low'], 'close': c['close'],
            'volume': c.get('volume'), 'revision': c.get('revision', 1)}
