"""Supervisor of the persistent desktop engine session (G5, I16).

One child process (``msas_engine.exe``: QuickJS-NG bytecode of static/engine.js +
static/advanced_engine.js + engine_worker/desktop_session.js; or, for development and
tests only, ``node engine_worker/desktop_session.js``) serves every desktop page session.
Protocol: engine_worker/desktop_session.js (one JSON request line, two reply lines).

* HTTP threads call :meth:`NativeEngine.call`; one dispatcher thread talks to the child, in
  order. The queue is bounded: a full queue answers BUSY (the page retries), nothing blocks.
* Replaceable presentation requests (``analyze``) of the same session coalesce: a queued
  analyze is answered SUPERSEDED when a newer one of that session arrives. Mutations (open,
  append, rebase, close) are never coalesced or dropped.
* The supervisor keeps every session's acknowledged closed candles and revision. If the child
  exits, hangs or answers garbage it is restarted, every session is re-opened from those
  candles, and the interrupted request runs once more. A second failure is reported, never hidden.
* The analysis payload line is forwarded as bytes, never re-parsed.
"""
from __future__ import annotations

import collections
import json
import math
import subprocess
import sys
import threading
import time
from pathlib import Path

SESSION_JS = Path(__file__).with_name('desktop_session.js')
MUTATING = ('open', 'append', 'rebase', 'close')
MAX_CANDLES = 25000
DEFAULT_POLICY = {'deltaMin': 0.2, 'deltaMax': 0.4}   # Feedback 3 MSS pullback filter (static/advanced_engine.js DEFAULT_POLICY)
DELTA_LIMIT = 2


class EngineUnavailable(RuntimeError):
    pass


def normalize_policy(policy) -> dict:
    """None -> the default; {'deltaMin','deltaMax'} (fractions, 0 <= min < max <= 2) -> a validated copy. Raises ValueError.
    Unknown keys are refused rather than silently ignored (a typo must not fall back to the default)."""
    out = dict(DEFAULT_POLICY)
    if policy is not None:
        if not isinstance(policy, dict) or set(policy) - set(out):
            raise ValueError('structure policy must be an object with deltaMin / deltaMax')
        out.update(policy)
    a, b = out['deltaMin'], out['deltaMax']
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in (a, b)) or not 0 <= a < b <= DELTA_LIMIT:
        raise ValueError('structure policy: 0 <= deltaMin < deltaMax <= 2 required')
    return {'deltaMin': a, 'deltaMax': b}


def valid_candles(rows) -> bool:
    return isinstance(rows, list) and all(
        isinstance(c, dict) and all(type(c.get(k)) in (int, float) and math.isfinite(c[k])
                                    for k in ('open', 'high', 'low', 'close')) for c in rows)


class _Job:
    __slots__ = ('msg', 'done', 'header', 'payload', 'enq')

    def __init__(self, msg):
        self.msg, self.done, self.header, self.payload, self.enq = msg, threading.Event(), None, b'null', time.perf_counter()


class NativeEngine:
    def __init__(self, cmd: list[str], *, timeout: float = 30.0, max_queue: int = 64, max_sessions: int = 8):
        self.cmd = [str(c) for c in cmd]
        self.timeout, self.max_queue, self.max_sessions = timeout, max_queue, max_sessions
        self.queue: collections.deque[_Job] = collections.deque()
        self.cv = threading.Condition()
        self.proc: subprocess.Popen | None = None
        self.sessions: collections.OrderedDict[str, dict] = collections.OrderedDict()   # acked state (replay)
        self.thread: threading.Thread | None = None
        self.current: _Job | None = None      # the job being exchanged with the child (never coalesced)
        self.stopped = False
        self.next_id = 0
        self.restarts = 0
        self.errors = 0
        self.superseded = 0
        self.busy = 0
        self.last_error = ''
        self.protocol = None
        self.timings = collections.deque(maxlen=4000)   # (op, queue_ms, native_ms, roundtrip_ms, payload_bytes)

    # ---- lifecycle -------------------------------------------------------------
    def start(self) -> 'NativeEngine':
        if self.thread is not None:
            raise RuntimeError('native engine already started')
        self._spawn()
        self.thread = threading.Thread(target=self._run, name='native-engine', daemon=True)
        self.thread.start()
        return self

    def stop(self) -> None:
        with self.cv:
            self.stopped = True
            while self.queue:
                job = self.queue.popleft()
                job.header = {'ok': False, 'code': 'STOPPED'}
                job.done.set()
            self.cv.notify_all()
        if self.thread is not None:
            self.thread.join(timeout=5)
        self._kill()

    def pid(self) -> int | None:
        return self.proc.pid if self.proc and self.proc.poll() is None else None

    # ---- public API (any thread) ----------------------------------------------------
    def call(self, msg: dict, timeout: float | None = None) -> tuple[dict, bytes]:
        """Run one request; returns (header, payload bytes). Never raises for engine-level errors."""
        job = _Job(dict(msg))
        with self.cv:
            if self.stopped:
                return {'ok': False, 'code': 'STOPPED'}, b'null'
            if job.msg.get('op') == 'analyze':
                for old in self.queue:              # replaceable presentation request: newest wins
                    if old is not self.current and old.msg.get('op') == 'analyze' \
                            and old.msg.get('session') == job.msg.get('session') and not old.done.is_set():
                        old.header = {'ok': False, 'code': 'SUPERSEDED', 'session': old.msg.get('session')}
                        old.done.set()
                        self.superseded += 1
                self.queue = collections.deque(j for j in self.queue if not j.done.is_set())
            if len(self.queue) >= self.max_queue:
                self.busy += 1
                return {'ok': False, 'code': 'BUSY'}, b'null'
            self.queue.append(job)
            self.cv.notify_all()
        if not job.done.wait(timeout or self.timeout * 2 + 5):
            return {'ok': False, 'code': 'TIMEOUT'}, b'null'
        return job.header, job.payload

    def status(self) -> dict:
        rows = list(self.timings)
        def pct(vals, q):
            vals = sorted(vals)
            return round(vals[min(len(vals) - 1, int(q * (len(vals) - 1)))], 3) if vals else None
        analyze = [r for r in rows if r[0] == 'analyze']
        return {'running': self.pid() is not None, 'pid': self.pid(), 'protocol': self.protocol,
                'sessions': len(self.sessions), 'queued': len(self.queue), 'restarts': self.restarts,
                'errors': self.errors, 'superseded': self.superseded, 'busy': self.busy, 'last_error': self.last_error,
                'analyze': len(analyze), 'native_ms_p50': pct([r[2] for r in analyze], .5),
                'native_ms_p95': pct([r[2] for r in analyze], .95),
                'roundtrip_ms_p50': pct([r[3] for r in analyze], .5), 'roundtrip_ms_p95': pct([r[3] for r in analyze], .95),
                'payload_bytes_p95': pct([r[4] for r in analyze], .95)}

    # ---- internals --------------------------------------------------------------------
    def _spawn(self) -> None:
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if sys.platform == 'win32' else 0
        self.proc = subprocess.Popen(self.cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     creationflags=flags)
        hdr, _ = self._exchange({'op': 'ping'})
        if not hdr.get('ok') or not str(hdr.get('protocol', '')).startswith('msas-native-session/'):
            raise EngineUnavailable('native engine did not answer ping')
        self.protocol = hdr['protocol']

    def _kill(self) -> None:
        p, self.proc = self.proc, None
        if p is None:
            return
        try:
            p.stdin.close()
        except OSError:
            pass
        try:
            p.wait(timeout=3)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(timeout=3)
        try:
            p.stdout.close()
        except OSError:
            pass

    def _exchange(self, msg: dict) -> tuple[dict, bytes]:
        """Write one request, read its two reply lines. Raises on a dead or hung child."""
        self.next_id += 1
        msg = {**msg, 'id': self.next_id}
        proc = self.proc
        if proc is None or proc.poll() is not None:
            raise BrokenPipeError('native engine not running')
        line = json.dumps(msg, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8') + b'\n'
        result: list = []

        def io():
            try:
                proc.stdin.write(line)
                proc.stdin.flush()
                result.append(proc.stdout.readline())
                result.append(proc.stdout.readline())
            except (OSError, ValueError) as exc:
                result.append(exc)
        t = threading.Thread(target=io, daemon=True)      # bounded wait: a hung child is killed
        t.start()
        t.join(self.timeout)
        if t.is_alive():
            proc.kill()
            t.join(5)
            raise TimeoutError('native engine did not answer in time')
        if len(result) != 2 or not all(isinstance(x, bytes) and x for x in result):
            raise BrokenPipeError('native engine exited')
        header = json.loads(result[0])
        if header.get('id') != self.next_id:
            raise ValueError('native engine reply out of order')
        return header, result[1].rstrip(b'\r\n')

    def _recover(self) -> None:
        self.restarts += 1
        self._kill()
        self._spawn()
        for sid, s in list(self.sessions.items()):
            hdr, _ = self._exchange({'op': 'open', 'session': sid, 'lineage': s['lineage'],
                                     'revision': s['revision'], 'candles': s['candles'], 'policy': s.get('policy')})
            if not hdr.get('ok'):
                raise EngineUnavailable(f"reopen failed: {hdr.get('code')}")

    def _remember(self, msg: dict, header: dict) -> None:
        """Mirror an acknowledged mutation, so a restarted child can be rebuilt exactly."""
        op, sid = msg['op'], msg.get('session')
        if op == 'open':
            self.sessions[sid] = {'lineage': msg.get('lineage', ''), 'revision': msg['revision'],
                                  'candles': list(msg['candles']), 'policy': msg.get('policy')}
            while len(self.sessions) > self.max_sessions:
                old, _ = self.sessions.popitem(last=False)
                try:
                    self._exchange({'op': 'close', 'session': old})
                except Exception:
                    pass
        elif op == 'close':
            self.sessions.pop(sid, None)
        elif sid in self.sessions:
            s = self.sessions[sid]
            if op == 'rebase':
                del s['candles'][msg['from']:]
            s['candles'].extend(msg['candles'])
            s['revision'] = msg['revision']
        if sid in self.sessions:
            self.sessions.move_to_end(sid)

    def _run(self) -> None:
        while True:
            with self.cv:
                while not self.queue and not self.stopped:
                    self.cv.wait()
                if self.stopped:
                    return
                job = self.current = self.queue[0]
            t0 = time.perf_counter()
            header, payload = None, b'null'
            for attempt in (1, 2):
                try:
                    if self.proc is None or self.proc.poll() is not None:
                        self._recover()
                    header, payload = self._exchange(job.msg)
                    break
                except (OSError, ValueError, TimeoutError, EngineUnavailable) as exc:
                    self.errors += 1
                    self.last_error = f'{type(exc).__name__}: {exc}'[:200]
                    try:
                        self._recover()
                    except Exception as exc2:
                        self.last_error = f'restart failed: {type(exc2).__name__}: {exc2}'[:200]
                        self._kill()
            if header is None:
                header = {'ok': False, 'code': 'ENGINE_UNAVAILABLE', 'error': self.last_error}
            elif header.get('ok') and job.msg.get('op') in MUTATING:
                self._remember(job.msg, header)
            t1 = time.perf_counter()
            self.timings.append((job.msg.get('op'), (t0 - job.enq) * 1000, float(header.get('ms') or 0),
                                 (t1 - job.enq) * 1000, len(payload)))
            with self.cv:
                if self.queue and self.queue[0] is job:
                    self.queue.popleft()
                job.header, job.payload = header, payload
                self.current = None
                job.done.set()


def node_command(node: str | None = None) -> list[str]:
    """Development/test command running the SAME session file under Node (never used by a desktop build)."""
    import shutil
    node = node or shutil.which('node')
    if not node:
        raise EngineUnavailable('node not found')
    return [node, str(SESSION_JS)]


def handle_request(engine: NativeEngine, body: dict) -> tuple[int, bytes]:
    """/api/desktop/analyze: optional sync step (open | append | rebase), then an analyze. Returns (status, json bytes)."""
    if not isinstance(body, dict):
        return 422, b'{"ok":false,"code":"BAD_REQUEST"}'
    sid, rid = body.get('session'), body.get('request_id')
    if not isinstance(sid, str) or not 0 < len(sid) <= 120 or type(body.get('revision')) is not int:
        return 422, b'{"ok":false,"code":"BAD_REQUEST"}'
    out = {'request_id': rid, 'session': sid, 'revision': body['revision'], 'ok': True}
    try:       # the pullback policy of this request: a bad one is refused here, before the engine sees anything
        policy = normalize_policy(body.get('policy'))
    except ValueError:
        return 422, b'{"ok":false,"code":"BAD_POLICY"}'
    out['policy'] = policy
    sync = body.get('sync')
    if sync is not None:
        if not isinstance(sync, dict) or sync.get('op') not in ('open', 'append', 'rebase') \
                or not valid_candles(sync.get('candles')) or len(sync['candles']) > MAX_CANDLES:
            return 422, b'{"ok":false,"code":"BAD_CANDLE"}'
        msg = {'op': sync['op'], 'session': sid, 'lineage': str(body.get('lineage') or '')[:200],
               'revision': body['revision'], 'candles': sync['candles']}
        if sync['op'] == 'open':
            msg['policy'] = policy
        if sync['op'] == 'append':
            msg['base'] = sync.get('base')
        elif sync['op'] == 'rebase':
            msg['from'] = sync.get('from')
        hdr, _ = engine.call(msg)
        if not hdr.get('ok'):
            return _err(out, hdr)
        out['count'] = hdr.get('count')
    req = body.get('analyze')
    entries = b'[]'
    if req is not None:
        if not isinstance(req, dict):
            return 422, b'{"ok":false,"code":"BAD_REQUEST"}'
        msg = {'op': 'analyze', 'session': sid, 'revision': body['revision'], 'index': req.get('index'),
               'count': req.get('count', 1), 'view': 'full' if req.get('view') == 'full' else 'ui', 'policy': policy}
        base = req.get('base')
        if isinstance(base, dict) and type(base.get('index')) is int and isinstance(base.get('lens'), dict):
            msg['base'] = {'index': base['index'], 'lens': {str(k): v for k, v in base['lens'].items() if type(v) is int}}
        hdr, entries = engine.call(msg)
        if not hdr.get('ok'):
            return _err(out, hdr)
        out.update(count=hdr.get('count'), native_ms=hdr.get('ms'), ser_ms=hdr.get('ser_ms'))
    head = json.dumps(out, separators=(',', ':')).encode('utf-8')
    return 200, head[:-1] + b',"entries":' + entries + b'}'


def _err(out: dict, hdr: dict) -> tuple[int, bytes]:
    code = hdr.get('code') or 'ENGINE_ERROR'
    out.update(ok=False, code=code)
    status = {'BUSY': 503, 'ENGINE_UNAVAILABLE': 503, 'TIMEOUT': 503, 'STOPPED': 503, 'SUPERSEDED': 200}.get(code, 409)
    if code in ('BAD_CANDLE', 'BAD_REQUEST', 'BAD_POLICY', 'TOO_LARGE', 'BAD_INDEX', 'UNKNOWN_OP'):
        status = 422
    return status, json.dumps(out, separators=(',', ':')).encode('utf-8')
