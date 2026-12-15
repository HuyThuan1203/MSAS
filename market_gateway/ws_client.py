"""Minimal RFC 6455 WebSocket client on the standard library (V7 streaming).

The runtime is stdlib-only (requirements.txt), so this is a small blocking
client: TLS with certificate verification, the HTTP/1.1 upgrade with the
Sec-WebSocket-Accept check, masked client frames, fragmentation, ping/pong and
close. One instance belongs to one reader thread; ``send_*`` may be called from
another thread (sends are serialized by a lock).
"""
from __future__ import annotations

import base64
import hashlib
import os
import socket
import ssl
import struct
import threading
import urllib.parse

GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
MAX_MESSAGE = 4 * 1024 * 1024   # a kline/trade message is < 2 KB; refuse anything absurd


class WebSocketError(Exception):
    """``status`` = HTTP status of a refused upgrade (429, 403, 451 ...); ``retry_after`` seconds from its header."""

    def __init__(self, message: str = '', status: int | None = None, retry_after: float = 0.0):
        super().__init__(message)
        self.status, self.retry_after = status, retry_after


class WebSocketClosed(WebSocketError):
    def __init__(self, code: int | None = None, reason: str = ''):
        super().__init__(f'closed {code} {reason}'.strip())
        self.code, self.reason = code, reason


class WebSocket:
    def __init__(self, url: str, timeout: float = 10.0, connect=socket.create_connection,
                 ssl_context: ssl.SSLContext | None = None, headers: dict | None = None):
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ('ws', 'wss') or not parts.hostname:
            raise WebSocketError(f'unsupported URL scheme {parts.scheme!r}')
        secure = parts.scheme == 'wss'
        port = parts.port or (443 if secure else 80)
        path = (parts.path or '/') + (f'?{parts.query}' if parts.query else '')
        sock = connect((parts.hostname, port), timeout)
        try:
            if secure:
                ctx = ssl_context or ssl.create_default_context()
                sock = ctx.wrap_socket(sock, server_hostname=parts.hostname)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            key = base64.b64encode(os.urandom(16)).decode()
            host = parts.hostname if parts.port is None else f'{parts.hostname}:{port}'
            lines = [f'GET {path} HTTP/1.1', f'Host: {host}', 'Upgrade: websocket', 'Connection: Upgrade',
                     f'Sec-WebSocket-Key: {key}', 'Sec-WebSocket-Version: 13',
                     'User-Agent: msas-market-gateway/7']
            lines += [f'{k}: {v}' for k, v in (headers or {}).items()]
            sock.sendall(('\r\n'.join(lines) + '\r\n\r\n').encode())
            self._sock = sock
            self._buf = b''
            status, head = self._read_head()
            if status != 101:
                try:
                    wait = max(0.0, float(head.get('retry-after', 0)))
                except ValueError:
                    wait = 0.0
                raise WebSocketError(f'handshake HTTP {status}', status=status, retry_after=wait)
            expect = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
            if head.get('sec-websocket-accept') != expect:
                raise WebSocketError('bad Sec-WebSocket-Accept')
        except BaseException:
            sock.close()
            raise
        self._send_lock = threading.Lock()
        self.closed = False

    # ---- low level ----------------------------------------------------------
    def _read_head(self):
        while b'\r\n\r\n' not in self._buf:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise WebSocketError('connection closed during handshake')
            self._buf += chunk
            if len(self._buf) > 65536:
                raise WebSocketError('handshake header too large')
        raw, self._buf = self._buf.split(b'\r\n\r\n', 1)
        lines = raw.decode('latin-1').split('\r\n')
        try:
            status = int(lines[0].split()[1])
        except (IndexError, ValueError):
            raise WebSocketError('bad handshake status line') from None
        head = {}
        for line in lines[1:]:
            k, _, v = line.partition(':')
            head[k.strip().lower()] = v.strip()
        return status, head

    def _fill(self, n: int) -> None:
        """Ensure ``n`` buffered bytes WITHOUT consuming them, so a read timeout
        in the middle of a frame never desynchronizes the stream."""
        while len(self._buf) < n:
            chunk = self._sock.recv(max(65536, n - len(self._buf)))
            if not chunk:
                raise WebSocketClosed(None, 'EOF')
            self._buf += chunk

    def _frame(self):
        self._fill(2)
        b1, b2 = self._buf[0], self._buf[1]
        fin, opcode = b1 & 0x80, b1 & 0x0F
        if b2 & 0x80:
            raise WebSocketError('server frames must not be masked')
        n, head = b2 & 0x7F, 2
        if n == 126:
            self._fill(4)
            n, head = struct.unpack('!H', self._buf[2:4])[0], 4
        elif n == 127:
            self._fill(10)
            n, head = struct.unpack('!Q', self._buf[2:10])[0], 10
        if n > MAX_MESSAGE:
            raise WebSocketError('frame too large')
        self._fill(head + n)
        data, self._buf = self._buf[head:head + n], self._buf[head + n:]
        return bool(fin), opcode, data

    def _send(self, opcode: int, payload: bytes) -> None:
        mask = os.urandom(4)
        n = len(payload)
        head = bytes([0x80 | opcode])
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack('!H', n)
        else:
            head += bytes([0x80 | 127]) + struct.pack('!Q', n)
        body = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        with self._send_lock:
            self._sock.sendall(head + mask + body)

    # ---- public ---------------------------------------------------------------
    def settimeout(self, seconds: float | None) -> None:
        self._sock.settimeout(seconds)

    def send_text(self, text: str) -> None:
        self._send(0x1, text.encode('utf-8'))

    def ping(self, payload: bytes = b'') -> None:
        self._send(0x9, payload)

    def recv(self) -> str | bytes:
        """Next complete data message. Answers pings; raises WebSocketClosed on close.
        ``socket.timeout`` propagates so the caller can run its heartbeat."""
        parts, kind = [], None
        while True:
            fin, opcode, data = self._frame()
            if opcode == 0x9:
                self._send(0xA, data)
                continue
            if opcode == 0xA:
                continue
            if opcode == 0x8:
                code = struct.unpack('!H', data[:2])[0] if len(data) >= 2 else None
                try:
                    self._send(0x8, data[:2])
                except OSError:
                    pass
                self.close()
                raise WebSocketClosed(code, data[2:].decode('utf-8', 'replace'))
            if opcode in (0x1, 0x2):
                if kind is not None:
                    raise WebSocketError('new message inside a fragmented one')
                kind = opcode
            elif opcode != 0x0 or kind is None:
                raise WebSocketError(f'unexpected opcode {opcode}')
            parts.append(data)
            if sum(map(len, parts)) > MAX_MESSAGE:
                raise WebSocketError('message too large')
            if fin:
                msg = b''.join(parts)
                return msg.decode('utf-8') if kind == 0x1 else msg

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            try:
                self._sock.close()
            except OSError:
                pass
