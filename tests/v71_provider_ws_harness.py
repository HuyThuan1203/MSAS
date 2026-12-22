"""Shared offline harness for the V7.1 provider WebSocket adapter tests (I23). No network, no credentials.

* ``FakeVenue``: a local multi-connection RFC 6455 server. Each accepted connection runs the next script
  (``script(conn, rec)``); an ``int`` script refuses the upgrade with that HTTP status (429/403/451 ...).
  ``rec['got']`` holds the text messages the client sent (subscribe, ping, ...).
* ``local(cls, venue)``: the real adapter class pointed at the fake venue (only ``ws_url`` changes).
* ``Collector``: a StreamHub sink recording what the hub routes.
Recorded frames used by the tests are documented public message shapes (venue doc URL + date in
docs/v7/PROVIDER_MATRIX.md) or small public market-data frames captured with the gateway's own client.
"""
from __future__ import annotations

import base64
import hashlib
import socket
import struct
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from market_gateway.ws_client import GUID  # noqa: E402
from test_v7_stream import frame, read_client_frame  # noqa: E402


def text(conn, data: str) -> None:
    conn.sendall(frame(1, data.encode()))


class FakeVenue:
    def __init__(self, scripts):
        self.sock = socket.socket()
        self.sock.bind(('127.0.0.1', 0))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        self.scripts = list(scripts)
        self.conns: list[dict] = []
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._accept, daemon=True)
        self.thread.start()

    def url(self, path='/') -> str:
        return f'ws://127.0.0.1:{self.port}{path}'

    def close(self) -> None:
        """End the accept thread BEFORE closing the listener: a thread still entering ``accept`` on a closed descriptor can get
        the same number reused by the next test's server and steal its connection (seen on Linux under load). A local
        connection is the portable wake-up; ``stop`` keeps it out of ``conns``."""
        self.stop.set()
        try:
            socket.create_connection(('127.0.0.1', self.port), timeout=2).close()
        except OSError:
            pass
        self.thread.join(5)
        self.sock.close()

    def _accept(self):
        while not self.stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            if self.stop.is_set():
                conn.close()
                return
            rec = {'path': None, 'got': [], 'closed': threading.Event(), 'at': time.monotonic()}
            self.conns.append(rec)
            script = self.scripts[len(self.conns) - 1] if len(self.conns) <= len(self.scripts) else self.hold
            threading.Thread(target=self._one, args=(conn, rec, script), daemon=True).start()

    @staticmethod
    def hold(conn, rec):
        rec['closed'].wait(30)

    @staticmethod
    def drop(conn, rec):
        """Abrupt TCP EOF (FIN, no WebSocket close frame). ``shutdown`` is what sends the FIN: on Linux a plain
        ``close()`` from this thread does NOT, while the reader thread is blocked in ``recv`` on the same socket
        (the kernel keeps the connection open until that call returns), so the client would see a silent open
        connection instead of an EOF."""
        conn.shutdown(socket.SHUT_RDWR)

    @staticmethod
    def reset(conn, rec):
        """Abrupt TCP RST (SO_LINGER 0) instead of a FIN."""
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('ii', 1, 0))
        conn.shutdown(socket.SHUT_RD)             # wakes the reader without sending anything; close() then resets
        conn.close()

    def _one(self, conn, rec, script):
        with conn:
            raw = b''
            try:
                while b'\r\n\r\n' not in raw:
                    chunk = conn.recv(4096)
                    if not chunk:
                        return
                    raw += chunk
            except OSError:
                return
            req = raw.decode('latin-1')
            rec['path'] = req.split(' ')[1]
            if isinstance(script, int):
                conn.sendall(f'HTTP/1.1 {script} Refused\r\nRetry-After: 7\r\nContent-Length: 0\r\n\r\n'.encode())
                return
            key = [ln.split(':', 1)[1].strip() for ln in req.split('\r\n') if ln.lower().startswith('sec-websocket-key')][0]
            accept = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
            conn.sendall(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                          f'Sec-WebSocket-Accept: {accept}\r\n\r\n').encode())
            threading.Thread(target=self._reader, args=(conn, rec), daemon=True).start()
            try:
                script(conn, rec)
            except OSError:
                pass
            try:                                  # deterministic end of connection: wakes the reader, sends the FIN
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            rec['closed'].set()

    @staticmethod
    def _reader(conn, rec):
        try:
            while True:
                opcode, data, _masked = read_client_frame(conn)
                if opcode == 1:
                    rec['got'].append(data.decode())
                elif opcode == 0x8:
                    rec['closed'].set()
                    return
        except (OSError, ValueError, TypeError):
            rec['closed'].set()


def wait_for(cond, timeout=10.0, step=0.02):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(step)
    return cond()


def local(cls, venue, path='/'):
    """The REAL adapter, instance-pointed at the fake venue."""
    prov = cls()
    prov.ws_url = venue.url(path)
    prov.ws_min_reconnect_s = 0.0
    return prov


class Collector:
    def __init__(self):
        self.msgs, self.states = [], []

    def on_stream(self, stream, kind, payload, receive_ms):
        self.msgs.append((stream, kind, payload))

    def on_stream_state(self, up, detail):
        self.states.append(up)


def series_with_real_hub(provider_id, symbol, tf, tmp):
    """A real Series on the real StreamHub whose connect() always fails (no thread-visible network):
    returns (manager, series, hub). REST answers come from the shared offline ``Venue`` of test_v6_providers."""
    from market_gateway import config as C
    from market_gateway.manager import LiveManager
    from market_gateway.streaming import StreamHub
    from market_gateway.adapters import PROVIDERS
    from test_v6_providers import Venue

    def refuse(url, timeout):
        raise OSError('offline test')
    extra = [] if provider_id in ('binance', 'bybit') else [provider_id]
    cfg = C.load(Path(tmp) / 'none.json',
                 {'realtime': {'enabled': True, 'autostart': [], 'history_limit': 50, 'additional_providers': extra,
                               'finality_settle_ms': {p: 0 for p in PROVIDERS}},
                  'storage': {'data_dir': str(Path(tmp) / 'md')}}, env={})
    mgr = LiveManager(cfg, fetch=Venue(), start_threads=False,
                      hub_factory=lambda fresh: StreamHub(fresh, connect=refuse))
    s = mgr.subscribe(provider_id, symbol, tf)
    s.step()
    if s.provider.ws_url not in mgr.hubs:      # the shared offline Venue serves M1-spaced rows: a non-M1 REST
        s._attach_stream()                     # bootstrap fails there, so attach exactly as bootstrap would
    return mgr, s, mgr.hubs[s.provider.ws_url]
