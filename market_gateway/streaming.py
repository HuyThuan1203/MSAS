"""V7 streaming hub: one WebSocket per provider endpoint, many series.

The hub thread only parses and routes. Each subscribed sink (a ``Series``)
receives ``on_stream(kind, payload, receive_ms)`` for its own stream names and
``on_stream_state(up, detail)`` when the connection goes up or down. Sinks must
return quickly: they update a latest-value cache or append to their own inbox
and wake their own worker; storage and SSE run on the series thread.

Supervision: exponential backoff with jitter (1 s .. 30 s), a heartbeat ping
after ``idle`` seconds without data and a reconnect after a second silent
interval, planned rotation before the venue's 24 h connection limit, and
resubscription of every stream on reconnect.

Venue limits (V7.1 / I23): a provider may declare ``ws_min_reconnect_s`` (floor between connects),
``ws_max_connects_per_10min`` (rolling connect budget) and ``ws_ping_text``. A refused upgrade with HTTP 429/418 or a
close with a policy code (1008/1013) starts a long escalating cooldown (60 s .. 5 min, ``Retry-After`` honoured); a
region/WAF refusal (403/451) is retried only every 5 min. The failure counter is reset by a connection that lived
``STABLE_SECONDS`` and delivered data, so one hiccup no longer pins the delay at 30 s. A frame the adapter cannot parse
is counted and dropped; ``MALFORMED_LIMIT`` consecutive ones reconnect. A stream list that is empty (a timeframe the
venue has no channel for) registers nothing: the series stays on REST and is never marked as stream-owned.
"""
from __future__ import annotations

import random
import socket
import threading
import time
import urllib.parse

from .adapters import ProviderError
from .ws_client import WebSocket, WebSocketClosed, WebSocketError

ROTATE_SECONDS = 23 * 3600
STABLE_SECONDS = 60.0         # a connection this old that delivered data resets the failure counter
MALFORMED_LIMIT = 5           # consecutive unparsable frames before the connection is considered broken
LIMITED_STATUS = (418, 429)   # HTTP refusals that mean "you are going too fast"
BLOCKED_STATUS = (403, 451)   # WAF / region refusal: retrying fast only makes it worse
POLICY_CLOSE = (1008, 1013)   # policy violation / try again later


class StreamHub:
    def __init__(self, provider, connect=WebSocket, idle: float = 15.0, clock=time.monotonic):
        self.provider = provider              # adapter instance: ws_url, ws_parse, ws_subscribe
        self.connect = connect
        self.idle = idle
        self.clock = clock
        self.lock = threading.Lock()
        self.routes: dict[str, set] = {}      # stream name -> sinks
        self.ws = None
        self.up = False
        self.stopped = threading.Event()
        self.thread: threading.Thread | None = None
        self.req_id = 0
        self.connects = 0
        self.messages = 0
        self.errors = 0
        self.last_error = ''
        self.malformed = 0
        self._conn_messages = 0
        self.limit_hits = 0                   # consecutive rate-limit/policy refusals (escalates the cooldown)
        self.connect_log: list[float] = []    # monotonic times of recent connection attempts
        self.last_delay = 0.0

    # ---- subscriptions ------------------------------------------------------
    def add(self, streams: list[str], sink) -> None:
        if not streams:
            return        # no channel for this series on this venue: REST owns it, the sink is never told "stream up"
        new = []
        with self.lock:
            for s in streams:
                if s not in self.routes:
                    self.routes[s] = set()
                    new.append(s)
                self.routes[s].add(sink)
            ws, up = self.ws, self.up
        if new and ws is not None and up:
            self._send(ws, self.provider.ws_subscribe(new, self._next_id()))
        if up:
            sink.on_stream_state(True, 'stream connected')
        self.start()

    def remove(self, sink) -> None:
        gone = []
        with self.lock:
            for s, sinks in list(self.routes.items()):
                sinks.discard(sink)
                if not sinks:
                    del self.routes[s]
                    gone.append(s)
            ws, up = self.ws, self.up
        if gone and ws is not None and up:
            self._send(ws, self.provider.ws_unsubscribe(gone, self._next_id()))

    def _next_id(self) -> int:
        with self.lock:
            self.req_id += 1
            return self.req_id

    def _send(self, ws, text) -> None:
        """``text``: one message or a list (venues limit the arguments of one subscribe request)."""
        for one in ([text] if isinstance(text, str) else text):
            try:
                ws.send_text(one)
            except OSError:
                return   # the reader thread notices the broken connection and reconnects

    def start(self) -> None:
        with self.lock:
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self.run, name=f'stream-{self.provider.id}', daemon=True)
                self.thread.start()

    def stop(self) -> None:
        self.stopped.set()
        ws = self.ws
        if ws is not None:
            ws.close()

    def status(self) -> dict:
        with self.lock:
            return {'provider': self.provider.id, 'up': self.up, 'streams': len(self.routes),
                    'connects': self.connects, 'messages': self.messages, 'errors': self.errors,
                    'last_error': self.last_error, 'malformed': self.malformed, 'limit_hits': self.limit_hits,
                    'last_delay_s': round(self.last_delay, 1), 'venue': dict(getattr(self.provider, 'ws_stats', {}))}

    # ---- connection loop ------------------------------------------------------
    def _url(self, streams) -> str:
        custom = getattr(self.provider, 'ws_open_url', None)
        if custom:
            return custom(streams)
        return self.provider.ws_url + '?streams=' + '/'.join(urllib.parse.quote(s, safe='@_') for s in streams)

    def _broadcast(self, up: bool, detail: str) -> None:
        with self.lock:
            self.up = up
            sinks = {s for group in self.routes.values() for s in group}
        for sink in sinks:
            try:
                sink.on_stream_state(up, detail)
            except Exception:
                pass

    def _delay(self, failures: int, exc=None) -> float:
        """Seconds to wait before the next connection attempt (bounded exponential backoff + jitter + venue limits)."""
        base = min(30.0, 2.0 ** min(max(failures, 1), 5))
        status = getattr(exc, 'status', None)
        limited = (status in LIMITED_STATUS or
                   (isinstance(exc, WebSocketClosed) and exc.code in POLICY_CLOSE) or
                   (isinstance(exc, ProviderError) and exc.status in LIMITED_STATUS))
        blocked = status in BLOCKED_STATUS
        if limited:
            self.limit_hits += 1
            base = max(base, min(300.0, 60.0 * 2 ** (self.limit_hits - 1)))
        elif blocked:
            base = max(base, 300.0)
        retry = min(600.0, float(getattr(exc, 'retry_after', 0) or 0))      # the venue's own Retry-After
        delay = max(base * random.uniform(0.8, 1.2), retry,
                    float(getattr(self.provider, 'ws_min_reconnect_s', 0) or 0))
        self.last_delay = delay
        return delay

    def _budget_wait(self) -> float:
        """Seconds until the rolling 10-minute connect budget of the venue allows another attempt (0 = go)."""
        cap = int(getattr(self.provider, 'ws_max_connects_per_10min', 0) or 0)
        now = self.clock()
        self.connect_log = [t for t in self.connect_log if now - t < 600.0]
        if not cap or len(self.connect_log) < cap:
            return 0.0
        return 600.0 - (now - self.connect_log[0]) + 1.0

    def run(self) -> None:
        failures = 0
        while not self.stopped.is_set():
            with self.lock:
                streams = sorted(self.routes)
            if not streams:
                self.stopped.wait(0.5)
                continue
            wait = self._budget_wait()
            if wait:
                self._failed(WebSocketError('venue connect budget used up; waiting'))
                self.stopped.wait(wait)
                continue
            self.connect_log.append(self.clock())
            try:
                ws = self.connect(self._url(streams), timeout=10)
            except (OSError, WebSocketError) as exc:
                failures += 1
                self._failed(exc)
                self.stopped.wait(self._delay(failures, exc))
                continue
            with self.lock:
                self.ws = ws
                self.connects += 1
                late = sorted(set(self.routes) - set(streams))   # added while connecting
            initial = getattr(self.provider, 'ws_initial', None)
            if initial:                     # venues that subscribe by message, not by URL
                self._send(ws, initial(streams, self._next_id()))
            if late:
                self._send(ws, self.provider.ws_subscribe(late, self._next_id()))
            self._broadcast(True, 'stream connected')
            started = self.clock()
            self._conn_messages = 0
            error = None
            try:
                self._read(ws, started)
                failures = 0
                self.limit_hits = 0
            except (OSError, WebSocketError, ProviderError) as exc:
                error = exc
                if self._conn_messages and self.clock() - started >= STABLE_SECONDS:
                    failures = 0          # a long, productive connection is not part of a failure streak
                    self.limit_hits = 0
                failures += 1
                self._failed(exc)
            finally:
                ws.close()
                with self.lock:
                    self.ws = None
                if not self.stopped.is_set():
                    self._broadcast(False, 'stream reconnecting')
            if failures and not self.stopped.is_set():
                self.stopped.wait(self._delay(failures, error))

    def _failed(self, exc) -> None:
        with self.lock:
            self.errors += 1
            self.last_error = f'{type(exc).__name__}: {exc}'[:200]

    def _read(self, ws, started: float) -> None:
        ws.settimeout(self.idle)
        pinged = False
        bad = 0
        while not self.stopped.is_set():
            if self.clock() - started > ROTATE_SECONDS:
                return                                  # planned rotation
            try:
                text = ws.recv()
            except socket.timeout:
                if pinged:
                    raise WebSocketError('heartbeat timeout')
                text_ping = getattr(self.provider, 'ws_ping_text', None)
                if text_ping:
                    ws.send_text(text_ping)
                else:
                    ws.ping(b'msas')
                pinged = True
                continue
            pinged = False
            receive_ms = time.time_ns() // 1_000_000
            if not isinstance(text, str):
                continue
            try:
                parsed = self.provider.ws_parse(text)
            except ProviderError:
                with self.lock:
                    self.malformed += 1
                bad += 1
                if bad >= MALFORMED_LIMIT:
                    raise
                continue          # one bad frame is dropped and counted; the series stays on its last good state
            bad = 0
            self._conn_messages += 1
            if parsed is None:
                continue
            for stream, kind, payload in (parsed if isinstance(parsed, list) else [parsed]):   # a frame may carry several products
                with self.lock:
                    self.messages += 1
                    sinks = list(self.routes.get(stream, ()))
                for sink in sinks:
                    try:
                        sink.on_stream(stream, kind, payload, receive_ms)
                    except Exception:
                        pass   # one broken sink never stops the shared connection
