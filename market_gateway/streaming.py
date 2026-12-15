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
"""
from __future__ import annotations

import random
import socket
import threading
import time
import urllib.parse

from .adapters import ProviderError
from .ws_client import WebSocket, WebSocketError

ROTATE_SECONDS = 23 * 3600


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

    # ---- subscriptions ------------------------------------------------------
    def add(self, streams: list[str], sink) -> None:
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

    def _send(self, ws, text: str) -> None:
        try:
            ws.send_text(text)
        except OSError:
            pass   # the reader thread notices the broken connection and reconnects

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
                    'last_error': self.last_error}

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

    def run(self) -> None:
        failures = 0
        while not self.stopped.is_set():
            with self.lock:
                streams = sorted(self.routes)
            if not streams:
                self.stopped.wait(0.5)
                continue
            try:
                ws = self.connect(self._url(streams), timeout=10)
            except (OSError, WebSocketError) as exc:
                failures += 1
                self._failed(exc)
                self.stopped.wait(min(30.0, 2.0 ** min(failures, 5)) * random.uniform(0.8, 1.2))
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
            try:
                self._read(ws, started)
                failures = 0
            except (OSError, WebSocketError, ProviderError) as exc:
                failures += 1
                self._failed(exc)
            finally:
                ws.close()
                with self.lock:
                    self.ws = None
                if not self.stopped.is_set():
                    self._broadcast(False, 'stream reconnecting')
            if failures and not self.stopped.is_set():
                self.stopped.wait(min(30.0, 2.0 ** min(failures, 5)) * random.uniform(0.8, 1.2))

    def _failed(self, exc) -> None:
        with self.lock:
            self.errors += 1
            self.last_error = f'{type(exc).__name__}: {exc}'[:200]

    def _read(self, ws, started: float) -> None:
        ws.settimeout(self.idle)
        pinged = False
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
            parsed = self.provider.ws_parse(text)
            if parsed is None:
                continue
            stream, kind, payload = parsed
            with self.lock:
                self.messages += 1
                sinks = list(self.routes.get(stream, ()))
            for sink in sinks:
                try:
                    sink.on_stream(stream, kind, payload, receive_ms)
                except Exception:
                    pass   # one broken sink never stops the shared connection
