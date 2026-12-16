"""PluginHost: bounded, isolated, non-blocking dispatch of gateway events to enabled plugins.

Producer side (`dispatch`) only snapshots the payload once and does a non-blocking deque append
per interested plugin. Everything else (copy per plugin, the plugin call, time budget, breaker)
runs on that plugin's own worker thread. Exceptions never reach the caller.

Limits (see docs/v7/PLUGIN_SDK.md): this is NOT a security sandbox. Python cannot stop an
in-process plugin from importing `socket` or `open()`; permissions are declarative and enforced
only for the capabilities the host hands out (Context.fetch / .path / .secret). Only bundled,
reviewed plugins load. A plugin that must be containable (heavy, crash/hang prone) declares
`isolation: "process"` and runs in a bounded child (plugins/isolated.py) with a real, killing
timeout; that is still not a security sandbox, so untrusted third-party code stays rejected.

Delivery: replaceable kinds (candle.partial, feed.status) may be dropped. Critical kinds (signal,
candle.closed, candle.corrected) are best-effort here: a drop is counted, the slot turns
`degraded` and delivery is labelled "lossy". The canonical copy is always durable elsewhere (event
log / derived ledger); `PluginHost.replay_missed` re-reads candle events from that log by cursor
(at-least-once: plugins dedupe on event_id). Signals are not replayed from here."""
from __future__ import annotations

import os
import re
import threading
import time
import urllib.parse
from collections import deque
from pathlib import Path

from .registry import EVENT_KINDS, PluginError, Registry, check_config

REPLACEABLE = frozenset(('candle.partial', 'feed.status'))
CRITICAL = frozenset(('signal', 'candle.closed', 'candle.corrected'))   # final / correction / internal signal
REPLAYABLE = frozenset(('candle.closed', 'candle.corrected'))             # carry an event_log cursor
DEFAULT_SUBSCRIBES = ('signal', 'candle.closed', 'candle.corrected')
_URL_QUERY = re.compile(r'([?&][^=\s&]+=)[^&\s]+')


class PermissionDenied(Exception):
    pass


def snapshot(obj):
    """Fast deep copy of JSON-like data (dict/list/tuple/scalars). Anything else becomes repr()."""
    t = type(obj)
    if t is dict:
        return {k: snapshot(v) for k, v in obj.items()}
    if t is list or t is tuple:
        return [snapshot(v) for v in obj]
    if obj is None or t in (str, int, float, bool):
        return obj
    return repr(obj)


class Context:
    """The only capabilities a plugin receives. Permissions come from its manifest."""

    def __init__(self, manifest: dict, config: dict, data_dir, env, fetch, log):
        self.id = manifest['id']
        self.config = config
        self._perm = manifest['permissions']
        self._env = env
        self._fetch = fetch
        self._log = log
        self._base = (Path(data_dir) / self.id) if data_dir is not None else None
        self._secrets_used: set[str] = set()

    def secret(self, name: str) -> str | None:
        if name not in self._perm['secrets']:
            raise PermissionDenied(f'{self.id}: secret {name} not declared in manifest')
        v = self._env.get(name)
        if v:
            self._secrets_used.add(v)
        return v

    def path(self, rel: str = '.') -> Path:
        """Resolve `rel` inside the plugin data directory; escapes (.., absolute, symlinks) are refused."""
        if self._perm['filesystem']['scope'] != 'plugin_data' or self._base is None:
            raise PermissionDenied(f'{self.id}: no filesystem permission')
        base = self._base.resolve()
        p = Path(rel)
        if p.is_absolute() or p.drive:
            raise PermissionDenied(f'{self.id}: absolute path refused')
        target = (base / p).resolve()
        try:
            target.relative_to(base)
        except ValueError:
            raise PermissionDenied(f'{self.id}: path escapes the plugin data directory') from None
        base.mkdir(parents=True, exist_ok=True)
        return target

    def fetch(self, url: str, timeout: float = 5.0, **kw):
        u = urllib.parse.urlsplit(url)
        if u.scheme != 'https' or (u.hostname or '').lower() not in self._perm['network']['hosts']:
            raise PermissionDenied(f'{self.id}: host {u.hostname!r} not in manifest allowlist')
        if self._fetch is None:
            raise PermissionDenied(f'{self.id}: no network transport injected')
        return self._fetch(url, timeout, **kw)

    def log(self, msg: str) -> None:
        text = _URL_QUERY.sub(r'\1[redacted]', str(msg))
        for s in self._secrets_used:
            text = text.replace(s, '[redacted]')
        self._log(f'[plugin:{self.id}] {text[:300]}')


class _Slot:
    def __init__(self, host, manifest, plugin, ctx):
        b = manifest['budget']
        self.isolation = manifest.get('isolation', 'inprocess')
        self.host, self.m, self.plugin, self.ctx = host, manifest, plugin, ctx
        self.id = manifest['id']
        self.subs = frozenset(manifest.get('subscribes') or DEFAULT_SUBSCRIBES)
        self.max_queue, self.max_s = int(b['max_queue']), float(b['max_ms_per_call']) / 1000.0
        self.max_s += float(getattr(plugin, 'ipc_slack_s', 0.0))       # process mode: the pipe round trip is in the call
        self.max_rate = float(b['max_calls_per_sec'])
        self.q: deque = deque()
        self.cv = threading.Condition()
        self.busy = False
        self.stopped = False
        self.processed = self.failures = self.overruns = self.consec = 0
        self.dropped_replaceable = self.dropped_critical = self.throttled = self.breaker_opens = 0
        self.degraded = False
        self.degraded_reason = None
        self.gap_from_cursor = None       # lowest event_log cursor of a dropped candle event, minus 1 (replay start)
        self.unreplayable = 0             # dropped critical items that cannot be replayed from the log (signals)
        self.call_started = None          # perf_counter of the call in progress (stall detection)
        self.open_until = 0.0
        self.last_error = None
        self.last_ms = None
        self.recent: deque = deque(maxlen=200)
        self._win, self._win_n = 0, 0
        self.thread = threading.Thread(target=self.run, name=f'plugin-{self.id}', daemon=True)

    # producer side: never blocks beyond a short lock hold ------------------
    def offer(self, kind, snap, replaceable) -> None:
        with self.cv:
            if len(self.q) >= self.max_queue:
                if replaceable:
                    self.dropped_replaceable += 1
                    return
                for i, it in enumerate(self.q):      # make room by evicting the oldest replaceable item
                    if it[2]:
                        del self.q[i]
                        self.dropped_replaceable += 1
                        break
                else:
                    self._drop_critical('queue full', kind, snap)
                    return
            self.q.append((kind, snap, replaceable))
            self.cv.notify()

    def _drop_critical(self, why, kind=None, snap=None) -> None:   # lock held or worker-only; explicit, never silent
        self.dropped_critical += 1
        self.degraded, self.degraded_reason = True, why
        cur = snap.get('cursor') if isinstance(snap, dict) else None
        if kind in REPLAYABLE and isinstance(cur, int) and not isinstance(cur, bool):
            low = cur - 1
            self.gap_from_cursor = low if self.gap_from_cursor is None else min(self.gap_from_cursor, low)
        else:
            self.unreplayable += 1

    # worker side -------------------------------------------------------------
    def run(self) -> None:
        clock = self.host.clock
        while True:
            with self.cv:
                while not self.q and not self.stopped:
                    self.cv.wait(0.5)
                if self.stopped:
                    return
                kind, snap, repl = self.q.popleft()
                self.busy = True
            try:
                now = clock()
                sec = int(now)
                if sec != self._win:
                    self._win, self._win_n = sec, 0
                self._win_n += 1
                if now < self.open_until:
                    self._skip(repl, 'circuit open', kind, snap)
                elif self._win_n > self.max_rate:
                    self.throttled += 1
                    self._skip(repl, 'rate limit', kind, snap)
                else:
                    self._call(kind, snap)
            finally:
                with self.cv:
                    self.busy = False
                    self.cv.notify_all()

    def _skip(self, repl, why, kind=None, snap=None) -> None:
        with self.cv:
            if repl:
                self.dropped_replaceable += 1
            else:
                self._drop_critical(why, kind, snap)

    def _call(self, kind, snap) -> None:
        t0 = time.perf_counter()
        err = None
        self.call_started = t0
        try:
            self.plugin.handle(kind, snapshot(snap))    # each plugin mutates only its own copy
        except Exception as exc:                        # isolation: nothing escapes
            err = f'{type(exc).__name__}'
        self.call_started = None
        dt = time.perf_counter() - t0
        over = getattr(self.plugin, 'take_overhead_s', None)
        if over:
            dt = max(0.0, dt - over())                  # process mode: spawn/handshake is not the plugin's call time
        self.last_ms = round(dt * 1000, 3)
        self.recent.append(dt * 1000)
        if err is None and dt > self.max_s:
            err = 'budget overrun'
            self.overruns += 1
        if err is None:
            self.processed += 1
            self.consec = 0
            return
        self.failures += 1
        self.consec += 1
        self.last_error = err
        if self.consec >= self.host.breaker_failures:
            self.open_until = self.host.clock() + self.host.breaker_cooldown_s
            self.breaker_opens += 1
            self.consec = 0
            self.ctx.log(f'circuit opened for {self.host.breaker_cooldown_s}s ({err})')

    def stalled(self) -> bool:
        """A call has been running far beyond its budget. In process mode the child is killed at the budget, so
        this only shows for in-process plugins, which Python cannot pre-empt."""
        t = self.call_started
        return t is not None and (time.perf_counter() - t) > max(1.0, 10 * self.max_s)

    def health(self) -> dict:
        r = sorted(self.recent)
        p95 = round(r[min(len(r) - 1, int(0.95 * (len(r) - 1)))], 3) if r else None
        is_open = self.host.clock() < self.open_until
        stalled = self.stalled()
        extra = getattr(self.plugin, 'status', None)
        return {'id': self.id, 'version': self.m['version'], 'category': self.m['category'],
                'isolation': self.isolation, 'sandboxed': False,
                'delivery': 'lossy' if (self.dropped_critical or self.degraded) else 'best_effort',
                'critical_gap': {'dropped': self.dropped_critical, 'replay_from_cursor': self.gap_from_cursor,
                                 'unreplayable': self.unreplayable} if self.dropped_critical else None,
                'process': extra() if callable(extra) and self.isolation == 'process' else None,
                'state': 'stalled' if stalled else 'open' if is_open else ('degraded' if self.degraded else 'ok'),
                'queue': len(self.q), 'processed': self.processed, 'failures': self.failures,
                'overruns': self.overruns, 'throttled': self.throttled, 'breaker_opens': self.breaker_opens,
                'dropped_replaceable': self.dropped_replaceable, 'dropped_critical': self.dropped_critical,
                'degraded_reason': self.degraded_reason, 'last_error': self.last_error,
                'last_call_ms': self.last_ms, 'call_ms_p95': p95}


class PluginHost:
    def __init__(self, registry: Registry | None = None, enabled=(), config: dict | None = None, data_dir=None,
                 env=None, fetch=None, log=print, clock=time.monotonic, breaker_failures: int = 5,
                 breaker_cooldown_s: float = 30.0, event_log=None, child_sys_path=(), entry_prefixes=('plugins.builtin.',)):
        """`config` maps plugin id -> its config dict. `enabled` is the plugins.enabled list (id@version).
        `event_log` (market_gateway.db EventLog) is the durable source for `replay_missed`. `child_sys_path` and
        `entry_prefixes` exist for tests of process isolation; production leaves them at their defaults."""
        self.clock = clock
        self.event_log = event_log
        self.breaker_failures, self.breaker_cooldown_s = int(breaker_failures), float(breaker_cooldown_s)
        self.registry = registry or Registry().discover()
        self.slots: dict[str, _Slot] = {}
        self.refused: dict[str, str] = {}
        env = os.environ if env is None else env
        for m in self.registry.resolve(enabled):          # a bad entry raises PluginError: fail closed at start-up
            try:
                if m['category'] == 'provider_adapter':
                    raise PluginError('provider adapters are not dispatched; they are wired by the integrator')
                cfg = check_config(m, (config or {}).get(m['id']))
                ctx = Context(m, cfg, data_dir, env, fetch, log)
                if m.get('isolation') == 'process':
                    from .isolated import ProcessPlugin      # lazy: the child is only spawned on the first event
                    plugin = ProcessPlugin(m, cfg, data_dir, entry_prefixes=entry_prefixes, sys_path=child_sys_path, log=ctx.log)
                else:
                    plugin = self.registry.load(m)(ctx)
                if not callable(getattr(plugin, 'handle', None)):
                    raise PluginError('plugin has no handle(kind, payload)')
            except PluginError as exc:
                self.refused[m['id']] = str(exc)
                continue
            except Exception as exc:                        # a factory crash must not stop the gateway
                self.refused[m['id']] = f'factory failed: {type(exc).__name__}'
                continue
            self.slots[m['id']] = _Slot(self, m, plugin, ctx)
        self._by_kind = {k: tuple(s for s in self.slots.values() if k in s.subs) for k in EVENT_KINDS}
        for s in self.slots.values():
            s.thread.start()

    def dispatch(self, kind: str, payload) -> int:
        """Non-blocking, never raises. Returns the number of plugins that were offered the item."""
        try:
            slots = self._by_kind.get(kind)
            if not slots:
                return 0
            snap = snapshot(payload)
            repl = kind in REPLACEABLE
            for s in slots:
                s.offer(kind, snap, repl)
            return len(slots)
        except Exception:
            return 0

    def on_signal(self, entry) -> None:
        """Drop-in for LiveManager.signal_listeners."""
        self.dispatch('signal', entry)

    def on_event(self, ev) -> None:
        """Drop-in for Series events: forwards candle.closed/corrected/partial and feed.status."""
        self.dispatch(ev.get('type') if isinstance(ev, dict) else '', ev)

    def health(self) -> list[dict]:
        return [s.health() for s in self.slots.values()] + \
               [{'id': k, 'state': 'refused', 'reason': v} for k, v in self.refused.items()]

    def output(self, plugin_id: str):
        """Read-only copy of a plugin's presentation output (e.g. overlay series), or None."""
        s = self.slots.get(plugin_id)
        fn = getattr(s.plugin, 'snapshot', None) if s else None
        try:
            return snapshot(fn()) if fn else None
        except Exception:
            return None

    def reset(self, plugin_id: str) -> None:
        """Operator action: clear degraded flag, the recorded gap and close the breaker."""
        s = self.slots.get(plugin_id)
        if s:
            s.degraded, s.degraded_reason, s.open_until, s.consec = False, None, 0.0, 0
            s.gap_from_cursor, s.unreplayable = None, 0

    def replay_missed(self, plugin_id: str, event_log=None, limit: int = 1000) -> dict:
        """Re-deliver candle.closed / candle.corrected that this plugin missed, from the DURABLE event log.

        Starts at the cursor recorded when the first critical item was dropped. At-least-once: items after the
        gap that were delivered already come again, so a plugin must dedupe on `event_id`. Bounded: stops (and
        keeps the gap) as soon as the plugin queue is full. Signals are never replayed from here; a gap that
        contains dropped signals keeps the slot `degraded` ('unreplayable'). Returns a small report."""
        s, log = self.slots.get(plugin_id), event_log or self.event_log
        if s is None or log is None:
            return {'replayed': 0, 'complete': False, 'reason': 'no such plugin' if s is None else 'no event log'}
        with s.cv:
            start = s.gap_from_cursor
        if start is None:
            return {'replayed': 0, 'complete': s.unreplayable == 0, 'reason': 'no replayable gap'}
        offered, cursor = 0, start
        while True:
            rows = log.read_after(cursor, limit=min(int(limit), 1000))
            if not rows:
                break
            for r in rows:
                cursor = r['cursor']
                if r['type'] not in s.subs or r['type'] not in REPLAYABLE:
                    continue
                with s.cv:
                    if len(s.q) >= s.max_queue:
                        s.gap_from_cursor = cursor - 1
                        return {'replayed': offered, 'complete': False, 'reason': 'queue full', 'resume_cursor': cursor - 1}
                    ev = dict(r['payload'])
                    ev.setdefault('cursor', r['cursor'])
                    s.q.append((r['type'], snapshot(ev), False))
                    s.cv.notify()
                offered += 1
            limit = max(0, int(limit) - len(rows))
            if limit <= 0:
                s.gap_from_cursor = cursor
                return {'replayed': offered, 'complete': False, 'reason': 'limit', 'resume_cursor': cursor}
        with s.cv:
            s.gap_from_cursor = None
            if s.unreplayable == 0:
                s.degraded, s.degraded_reason = False, None
        return {'replayed': offered, 'complete': s.unreplayable == 0}

    def flush(self, timeout: float = 5.0) -> bool:
        end = time.monotonic() + timeout
        for s in self.slots.values():
            with s.cv:
                while (s.q or s.busy) and time.monotonic() < end:
                    s.cv.wait(0.05)
        return all(not s.q and not s.busy for s in self.slots.values())

    def stop(self) -> None:
        for s in self.slots.values():
            with s.cv:
                s.stopped = True
                s.cv.notify_all()
        for s in self.slots.values():
            s.thread.join(timeout=2)
            close = getattr(s.plugin, 'close', None)
            if close:
                try:
                    close()
                except Exception:
                    pass
