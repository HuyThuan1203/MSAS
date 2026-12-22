"""V7 G1 streaming tests (offline; no network).

* ws_client against a local stdlib WebSocket server: handshake check,
  fragmentation, ping/pong, close, a read timeout in the middle of a frame.
* Series dual path with a fake hub and the FakeExchange REST double:
  native final at the exact next index, duplicate, conflicting final, gap and
  reorder (REST repairs first, nothing is skipped), forming cache merge and
  coalescing, next candle held until the previous final, disconnect fallback
  to REST, REST correction after a native final, venues whose stream final is
  not trusted, and every emitted event against schemas/live_event.v7.
* StreamHub routing, reconnect with resubscription, broken sink isolation,
  heartbeat timeout.
"""
from __future__ import annotations

import base64
import hashlib
import json
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from market_gateway import config as C  # noqa: E402
from market_gateway import timeframes as T  # noqa: E402
from market_gateway.adapters import PROVIDERS, Bar, BinanceSpot  # noqa: E402
from market_gateway.manager import LiveManager  # noqa: E402
from market_gateway.streaming import StreamHub  # noqa: E402
from market_gateway.ws_client import GUID, WebSocket, WebSocketClosed, WebSocketError  # noqa: E402
from test_live_gateway import M1, T0, FakeExchange, drain  # noqa: E402
from test_v7_contract import validate  # noqa: E402

NATIVE_DEFAULTS = {k: PROVIDERS[k].ws_native_final for k in ('binance', 'binance_usdm', 'okx')}


# ---------------------------------------------------------------- ws server --
def frame(opcode, payload, fin=True):
    n = len(payload)
    head = bytes([(0x80 if fin else 0) | opcode])
    if n < 126:
        head += bytes([n])
    elif n < 65536:
        head += bytes([126]) + struct.pack('!H', n)
    else:
        head += bytes([127]) + struct.pack('!Q', n)
    return head + payload


def read_client_frame(conn):
    b1, b2 = conn.recv(2, socket.MSG_WAITALL)
    n = b2 & 0x7F
    if n == 126:
        n = struct.unpack('!H', conn.recv(2, socket.MSG_WAITALL))[0]
    mask = conn.recv(4, socket.MSG_WAITALL)
    data = conn.recv(n, socket.MSG_WAITALL) if n else b''
    return b1 & 0x0F, bytes(b ^ mask[i & 3] for i, b in enumerate(data)), bool(b2 & 0x80)


class WsServer:
    """One-connection server running ``script(conn)`` after the handshake."""

    def __init__(self, script, bad_accept=False):
        self.sock = socket.socket()
        self.sock.bind(('127.0.0.1', 0))
        self.sock.listen(1)
        self.port = self.sock.getsockname()[1]
        self.script, self.bad_accept, self.got = script, bad_accept, []
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        conn, _ = self.sock.accept()
        with conn:
            raw = b''
            while b'\r\n\r\n' not in raw:
                raw += conn.recv(4096)
            self.request = raw.decode()
            key = [ln.split(':', 1)[1].strip() for ln in self.request.split('\r\n') if ln.lower().startswith('sec-websocket-key')][0]
            accept = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
            if self.bad_accept:
                accept = ('y' if accept[0] == 'x' else 'x') + accept[1:]   # always differs
            conn.sendall(f'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                         f'Sec-WebSocket-Accept: {accept}\r\n\r\n'.encode())
            try:
                self.script(conn, self)
            except OSError:
                pass


class TestWsClient(unittest.TestCase):
    def test_messages_fragments_ping_close(self):
        def script(conn, srv):
            conn.sendall(frame(1, b'hello'))
            conn.sendall(frame(1, b'he', fin=False) + frame(0x9, b'p1') + frame(0, b'llo', fin=False) + frame(0, b'!'))
            srv.got.append(read_client_frame(conn))            # pong for p1
            conn.sendall(frame(2, b'\x00\x01'))
            conn.sendall(frame(1, b'x' * 70000))
            conn.sendall(frame(8, struct.pack('!H', 1000) + b'bye'))
            srv.got.append(read_client_frame(conn))            # close echo
        srv = WsServer(script)
        ws = WebSocket(f'ws://127.0.0.1:{srv.port}/stream?streams=a', timeout=5)
        ws.settimeout(5)
        self.assertEqual(ws.recv(), 'hello')
        self.assertEqual(ws.recv(), 'hello!')
        self.assertEqual(ws.recv(), b'\x00\x01')
        self.assertEqual(len(ws.recv()), 70000)
        with self.assertRaises(WebSocketClosed) as cm:
            ws.recv()
        self.assertEqual(cm.exception.code, 1000)
        time.sleep(0.1)
        self.assertEqual(srv.got[0][:2], (0xA, b'p1'))
        self.assertTrue(srv.got[0][2], 'client frames must be masked')
        self.assertEqual(srv.got[1][0], 8)
        self.assertIn('GET /stream?streams=a HTTP/1.1', srv.request)

    def test_timeout_mid_frame_keeps_stream_in_sync(self):
        def script(conn, srv):
            data = frame(1, b'abcdef')
            conn.sendall(data[:3])
            time.sleep(0.5)
            conn.sendall(data[3:] + frame(1, b'next'))
            time.sleep(0.5)
        srv = WsServer(script)
        ws = WebSocket(f'ws://127.0.0.1:{srv.port}/', timeout=5)
        ws.settimeout(0.2)
        with self.assertRaises(socket.timeout):
            ws.recv()
        ws.settimeout(5)
        self.assertEqual(ws.recv(), 'abcdef')
        self.assertEqual(ws.recv(), 'next')

    def test_bad_accept_and_masked_server_frame_rejected(self):
        srv = WsServer(lambda conn, s: time.sleep(0.3), bad_accept=True)
        with self.assertRaises(WebSocketError):
            WebSocket(f'ws://127.0.0.1:{srv.port}/', timeout=5)

        def script(conn, s):
            conn.sendall(bytes([0x81, 0x80 | 1]) + b'\0\0\0\0' + b'a')
            time.sleep(0.3)
        srv = WsServer(script)
        ws = WebSocket(f'ws://127.0.0.1:{srv.port}/', timeout=5)
        with self.assertRaises(WebSocketError):
            ws.recv()

    def test_rejects_non_ws_scheme(self):
        with self.assertRaises(WebSocketError):
            WebSocket('https://example.invalid/')


# ------------------------------------------------------------- series path --
class FakeHub:
    def __init__(self, provider):
        self.provider, self.sinks, self.added = provider, [], []

    def add(self, streams, sink):
        self.added.append(list(streams))
        self.sinks.append(sink)

    def remove(self, sink):
        if sink in self.sinks:
            self.sinks.remove(sink)

    def stop(self):
        pass

    def status(self):
        return {'provider': self.provider.id, 'up': True}


def kbar(i, o, h, l, c, v=1.0, closed=False):
    return Bar(T0 + i * M1, o, h, l, c, v, closed)


class FapiExchange(FakeExchange):
    """USD-M REST paths answered with the same documented kline payloads."""

    def __call__(self, url, timeout):
        return super().__call__(url.replace('/fapi/v1/', '/api/v3/'), timeout)


class StreamCase(unittest.TestCase):
    provider = 'binance'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.fake = FapiExchange()
        for i in range(5):
            self.fake.add(i, 100 + i, 101 + i, 99 + i, 100.5 + i, 2.0)
        self.fake.now = T0 + 5 * M1                    # candles 0..4 closed
        extra = [] if self.provider == 'binance' else [self.provider]
        cfg = C.load(Path(self.tmp.name) / 'none.json',
                     {'realtime': {'enabled': True, 'autostart': [], 'history_limit': 50, 'additional_providers': extra,
                                   'finality_settle_ms': {p: 0 for p in PROVIDERS}},
                      'storage': {'data_dir': str(Path(self.tmp.name) / 'md')}}, env={})
        self.mgr = LiveManager(cfg, fetch=self.fake, start_threads=False, hub_factory=FakeHub)
        self.s = self.mgr.subscribe(self.provider, 'BTCUSDT', 'M1')
        self.q = self.s.listen(None).queue
        self.s.step()                                   # REST bootstrap + attach stream
        self.hub = self.mgr.hubs[self.s.provider.ws_url]
        self.s.on_stream_state(True, 'stream connected')
        self.s.pump()
        self.events = []

    def tearDown(self):
        self.tmp.cleanup()

    def take(self):
        evs = drain(self.q)
        for e in evs:
            self.assertEqual(validate(e), [], e)
        self.events += evs
        return evs

    def stream(self, kind, payload):
        self.s.on_stream('x', kind, payload, time.time_ns() // 1_000_000)

    def final(self, i, o, h, l, c, v=1.0):
        self.stream('kline', (kbar(i, o, h, l, c, v, closed=True), T0 + (i + 1) * M1 + 5))

    def types(self, evs):
        return [e['type'] for e in evs]


class TestSeriesStream(StreamCase):
    def test_attach_and_native_final_exact_next(self):
        self.assertEqual(self.hub.added, [['btcusdt@kline_1m', 'btcusdt@aggTrade']])
        self.assertTrue(self.s.ws_up)
        self.take()
        self.final(5, 105, 106, 104, 105.5, 3.0)
        self.s.pump()
        evs = [e for e in self.take() if e['type'] == 'candle.closed']
        self.assertEqual(len(evs), 1)
        e = evs[0]
        self.assertEqual((e['finality'], e['transport'], e['candle']['index'], e['candle']['close']),
                         ('final_native', 'ws', 5, 105.5))
        self.assertEqual(e['event_id'], f"{self.s.series_key}|{T0 + 5 * M1}|r1")
        self.assertIsNotNone(e['trace']['commit_ms'])
        self.assertEqual(self.s.store.load()[-1]['close'], 105.5)       # durable before the event
        # duplicate: nothing
        self.final(5, 105, 106, 104, 105.5, 3.0)
        self.s.pump()
        self.assertEqual([e for e in self.take() if e['type'].startswith('candle.c')], [])

    def test_conflicting_final_defers_to_rest(self):
        self.final(5, 105, 106, 104, 105.5)
        self.s.pump()
        self.take()
        self.s.next_due = time.monotonic() + 100
        self.final(5, 105, 107, 104, 105.5)               # different high for a closed candle
        self.s.pump()
        self.assertEqual([e for e in self.take() if e['type'].startswith('candle.c')], [])
        self.assertLessEqual(self.s.next_due, time.monotonic(), 'REST reconcile scheduled now')
        self.assertEqual(self.s.candles[-1]['high'], 106)

    def test_gap_and_reorder_are_repaired_before_continuing(self):
        self.take()
        self.final(6, 106, 107, 105, 106.5)                # 5 is missing
        self.s.pump()
        self.assertEqual([e for e in self.take() if e['type'] == 'candle.closed'], [])
        self.assertEqual(len(self.s.candles), 5)
        # REST has 5 and 6 settled
        self.fake.add(5, 105, 106, 104, 105.5)
        self.fake.add(6, 106, 107, 105, 106.5, 1.0)
        self.fake.now = T0 + 7 * M1
        self.s.step()
        self.s.pump()
        closed = [e for e in self.take() if e['type'] == 'candle.closed']
        self.assertEqual([e['candle']['index'] for e in closed], [5, 6])
        self.assertEqual(self.s._pending_finals, {})
        self.assertEqual(self.s.gaps, 0)
        # reorder: 8 before 7
        self.final(8, 108, 109, 107, 108.5)
        self.final(7, 107, 108, 106, 107.5)
        self.s.pump()
        closed = [e for e in self.take() if e['type'] == 'candle.closed']
        self.assertEqual([(e['candle']['index'], e['finality']) for e in closed],
                         [(7, 'final_native'), (8, 'final_native')])
        opens = [r['open_ms'] for r in self.s.candles]
        self.assertEqual(opens, sorted(opens))
        self.assertEqual(len(set(opens)), len(opens))

    def test_forming_merge_coalescing_and_hold(self):
        self.take()
        self.stream('trade', (T0 + 5 * M1 + 10, 200.0, T0 + 5 * M1 + 11))      # before any snapshot: ignored
        self.assertIsNone(self.s._form)
        self.stream('kline', (kbar(5, 105, 106, 104, 105.5, 3.0), T0 + 5 * M1 + 1000))
        self.stream('trade', (T0 + 5 * M1 + 1500, 107.0, T0 + 5 * M1 + 1501))
        self.stream('trade', (T0 + 5 * M1 + 1600, 103.5, T0 + 5 * M1 + 1601))
        self.s._last_partial_mono = 0
        self.assertIsNone(self.s.pump())
        p = [e for e in self.take() if e['type'] == 'candle.partial'][-1]
        self.assertEqual((p['candle']['open'], p['candle']['high'], p['candle']['low'], p['candle']['close']),
                         (105, 107.0, 103.5, 103.5))
        self.assertEqual((p['finality'], p['closed'], p['transport']), ('forming', False, 'ws'))
        self.assertEqual(p['source_event_ms'], T0 + 5 * M1 + 1601)
        # coalescing: a second update inside 50 ms is held, not dropped
        self.stream('trade', (T0 + 5 * M1 + 1700, 104.0, T0 + 5 * M1 + 1701))
        wait = self.s.pump()
        self.assertIsNotNone(wait)
        self.assertGreater(wait, 0)
        self.assertEqual([e for e in self.take() if e['type'] == 'candle.partial'], [])
        time.sleep(wait + 0.01)
        self.s.pump()
        self.assertEqual([e['candle']['close'] for e in self.take() if e['type'] == 'candle.partial'], [104.0])
        # an older kline snapshot does not overwrite a newer trade close
        self.stream('kline', (kbar(5, 105, 106, 104, 105.0, 3.5), T0 + 5 * M1 + 1650))
        self.assertEqual(self.s._form['close'], 104.0)
        # trade of the NEXT candle while 5 is not final: held (never drawn one slot early)
        self.stream('trade', (T0 + 6 * M1 + 5, 110.0, T0 + 6 * M1 + 6))
        self.s._last_partial_mono = 0
        self.s.pump()
        self.assertEqual([e for e in self.take() if e['type'] == 'candle.partial'], [])
        self.final(5, 105, 107, 103.5, 104.0)
        self.s._last_partial_mono = 0
        self.s.pump()
        evs = self.take()
        self.assertEqual(self.types([e for e in evs if e['type'].startswith('candle')]),
                         ['candle.closed', 'candle.partial'])
        self.assertEqual(evs[-1]['candle']['open_ms'], T0 + 6 * M1)
        # partial never enters the analysed candles
        self.assertEqual([r['open_ms'] for r in self.s.candles][-1], T0 + 5 * M1)

    def test_disconnect_falls_back_to_rest_partial(self):
        self.take()
        self.s.on_stream_state(False, 'stream reconnecting')
        self.s.pump()
        st = [e for e in self.take() if e['type'] == 'feed.status']
        self.assertTrue(st and 'REST' in st[-1]['detail'])
        self.assertFalse(self.s.ws_up)
        self.assertIsNone(self.s._form)
        self.fake.candles[T0 + 5 * M1] = (105, 106, 104, 105.2, 1.0)        # forming on REST
        self.fake.now = T0 + 5 * M1 + 30_000
        self.s.step()
        parts = [e for e in self.take() if e['type'] == 'candle.partial']
        self.assertEqual((parts[-1]['transport'], parts[-1]['candle']['close']), ('rest', 105.2))
        # stream finals while down are still accepted once it is back
        self.s.on_stream_state(True, 'stream connected')
        self.final(5, 105, 106, 104, 105.3)
        self.s.pump()
        self.assertIn('candle.closed', self.types(self.take()))

    def test_rest_correction_after_native_final(self):
        self.final(5, 105, 106, 104, 105.5)
        self.s.pump()
        self.take()
        self.fake.add(5, 105, 106, 104, 105.6)                # venue revised the bar
        self.fake.add(6, 106, 107, 105, 106.5)
        self.fake.now = T0 + 6 * M1 + 1
        self.s.step()
        corr = [e for e in self.take() if e['type'] == 'candle.corrected']
        self.assertEqual(len(corr), 1)
        self.assertEqual((corr[0]['revision'], corr[0]['finality'], corr[0]['candle']['close']), (2, 'corrected', 105.6))
        self.assertEqual(corr[0]['event_id'], f"{self.s.series_key}|{T0 + 5 * M1}|r2")

    def test_rest_partial_ignored_while_stream_owns_forming(self):
        self.take()
        self.stream('kline', (kbar(5, 105, 106, 104, 105.5, 3.0), T0 + 5 * M1 + 1000))
        self.s._last_partial_mono = 0
        self.s.pump()
        self.take()
        self.fake.candles[T0 + 5 * M1] = (105, 106, 104, 104.9, 1.0)
        self.fake.now = T0 + 5 * M1 + 500
        self.s.step()
        self.assertEqual([e for e in self.take() if e['type'] == 'candle.partial'], [])
        self.assertEqual(self.s.partial['close'], 105.5)

    def test_reconcile_cadence_when_stream_up(self):
        self.s.step()
        self.assertTrue(self.s.ws_up)
        view = self.s.status_view()
        self.assertEqual(view['transport'], 'ws')
        self.assertIn('freshness_ms', view)


class TestUntrustedStreamFinal(StreamCase):
    provider = 'binance_usdm'

    def setUp(self):
        patcher = mock.patch.object(PROVIDERS['binance_usdm'], 'ws_native_final', False)
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()

    def test_native_final_defaults(self):
        self.assertEqual(NATIVE_DEFAULTS, {'binance': True, 'binance_usdm': True, 'okx': False})

    def test_usdm_final_comes_from_rest_settle(self):
        self.assertFalse(PROVIDERS['binance_usdm'].ws_native_final)
        self.take()
        self.final(5, 105, 106, 104, 105.5)
        self.s.pump()
        self.assertEqual([e for e in self.take() if e['type'] == 'candle.closed'], [])
        self.fake.add(5, 105, 106, 104, 105.5)
        self.fake.now = T0 + 6 * M1
        self.s.step()
        closed = [e for e in self.take() if e['type'] == 'candle.closed']
        self.assertEqual([(e['finality'], e['transport']) for e in closed], [('final_settled', 'rest')])


class TestRestRollback(unittest.TestCase):
    def test_transport_rest_and_no_threads_mean_v6_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = C.load(Path(tmp) / 'none.json', {'realtime': {'enabled': True, 'autostart': [], 'transport': 'rest'},
                                                   'storage': {'data_dir': tmp}}, env={})
            mgr = LiveManager(cfg, fetch=FakeExchange(), start_threads=False, hub_factory=FakeHub)
            self.assertEqual(mgr.transport_for(BinanceSpot()), 'rest')
            cfg['realtime']['transport'] = 'auto'
            self.assertEqual(LiveManager(cfg, fetch=FakeExchange(), start_threads=False).transport_for(BinanceSpot()),
                             'rest')
            with self.assertRaises(ValueError):
                C.load(Path(tmp) / 'none.json', {'realtime': {'transport': 'udp'}}, env={})


# ------------------------------------------------------------------- hub --
class ScriptedWs:
    """Fake WebSocket: yields scripted items; Exception items are raised."""

    def __init__(self, items, sent):
        self.items, self.sent, self.closed = list(items), sent, False

    def settimeout(self, s):
        pass

    def recv(self):
        if not self.items:
            time.sleep(0.05)
            raise socket.timeout()
        item = self.items.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def send_text(self, t):
        self.sent.append(t)

    def ping(self, p=b''):
        self.sent.append('PING')

    def close(self):
        self.closed = True


class Sink:
    def __init__(self, fail=False):
        self.msgs, self.states, self.fail = [], [], fail

    def on_stream(self, stream, kind, payload, receive_ms):
        if self.fail:
            raise RuntimeError('broken sink')
        self.msgs.append((stream, kind, payload))

    def on_stream_state(self, up, detail):
        self.states.append(up)


def kline_msg(stream, i, closed):
    return json.dumps({'stream': stream, 'data': {'e': 'kline', 'E': T0 + i * M1 + 7,
                                                  'k': {'t': T0 + i * M1, 'T': T0 + (i + 1) * M1 - 1, 'o': '1', 'h': '2',
                                                        'l': '0.5', 'c': '1.5', 'v': '3', 'x': closed}}})


class TestStreamHub(unittest.TestCase):
    def test_route_reconnect_resubscribe_and_isolation(self):
        urls, sent = [], []
        scripts = [
            [kline_msg('btcusdt@kline_1m', 1, False), json.dumps({'result': None, 'id': 1}),
             json.dumps({'stream': 'btcusdt@aggTrade', 'data': {'e': 'aggTrade', 'T': 5, 'p': '1.25', 'E': 6}}),
             OSError('reset')],
            [kline_msg('btcusdt@kline_1m', 2, True)],
        ]

        both_added = threading.Event()       # the first add() starts the reader thread: hold it until the second sink is routed

        def connect(url, timeout):
            both_added.wait(10)
            urls.append(url)
            return ScriptedWs(scripts.pop(0) if scripts else [], sent)
        hub = StreamHub(BinanceSpot(), connect=connect, idle=0.2)
        good, bad = Sink(), Sink(fail=True)
        hub.add(['btcusdt@kline_1m', 'btcusdt@aggTrade'], bad)
        hub.add(['btcusdt@kline_1m', 'btcusdt@aggTrade'], good)
        both_added.set()
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and len(good.msgs) < 3:
            time.sleep(0.05)
        hub.stop()
        self.assertEqual([m[1] for m in good.msgs], ['kline', 'trade', 'kline'])
        self.assertTrue(good.msgs[2][2][0].closed)
        self.assertEqual(good.msgs[1][2], (5, 1.25, 6))
        self.assertGreaterEqual(len(urls), 2, 'reconnected after the error')
        for url in urls[:2]:
            self.assertIn('btcusdt@kline_1m', url)
            self.assertIn('btcusdt@aggTrade', url)
        self.assertIn(False, good.states)
        self.assertIn(True, good.states)
        self.assertGreaterEqual(hub.status()['errors'], 1)

    def test_heartbeat_timeout_reconnects(self):
        urls, sent = [], []

        def connect(url, timeout):
            urls.append(url)
            return ScriptedWs([], sent)
        hub = StreamHub(BinanceSpot(), connect=connect, idle=0.05)
        hub.add(['btcusdt@aggTrade'], Sink())
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and len(urls) < 2:
            time.sleep(0.05)
        hub.stop()
        self.assertIn('PING', sent)
        self.assertGreaterEqual(len(urls), 2)

    def test_parse_rejects_malformed(self):
        from market_gateway.adapters import ProviderError
        p = BinanceSpot()
        self.assertIsNone(p.ws_parse('{"result":null,"id":3}'))
        with self.assertRaises(ProviderError):
            p.ws_parse('{"stream":"s","data":{"e":"kline","E":1,"k":{"t":"x"}}}')


if __name__ == '__main__':
    unittest.main()


class TestDurableBackends(unittest.TestCase):
    """storage.backend shadow/sqlite through the real gateway: same events, durable cursors."""

    def run_backend(self, backend):
        with tempfile.TemporaryDirectory() as tmp:
            fake = FakeExchange()
            for i in range(5):
                fake.add(i, 100 + i, 101 + i, 99 + i, 100.5 + i, 2.0)
            fake.now = T0 + 5 * M1
            cfg = C.load(Path(tmp) / 'none.json',
                         {'realtime': {'enabled': True, 'autostart': [], 'history_limit': 50,
                                       'finality_settle_ms': {p: 0 for p in PROVIDERS}},
                          'storage': {'data_dir': str(Path(tmp) / 'md'), 'backend': backend}}, env={})
            mgr = LiveManager(cfg, fetch=fake, start_threads=False, hub_factory=FakeHub)
            s = mgr.subscribe('binance', 'BTCUSDT', 'M1')
            q = s.listen(None).queue
            s.step()
            s.on_stream_state(True, 'up')
            s.on_stream('x', 'kline', (kbar(5, 105, 106, 104, 105.5, 3.0, closed=True), T0 + 6 * M1), 1)
            s.pump()
            fake.add(5, 105, 106, 104, 105.7, 3.0)               # REST correction
            fake.add(6, 106, 107, 105, 106.5, 1.0)
            fake.now = T0 + 7 * M1
            s.step()
            evs = [e for e in drain(q) if e['type'] in ('candle.closed', 'candle.corrected')]
            for e in evs:
                self.assertEqual(validate(e), [], e)
            rows = s.store.load()
            stats = None if not hasattr(s.store, 'mismatches') else s.store.mismatches + s.store.errors
            if mgr.db is not None:
                mgr.db.close()
            return [(e['type'], e['candle']['open_ms'], e['revision']) for e in evs], [e['cursor'] for e in evs], rows, stats

    def test_csv_shadow_sqlite_agree(self):
        base, cursors, rows, _ = self.run_backend('csv')
        self.assertTrue(all(c is None for c in cursors))
        for backend in ('shadow', 'sqlite'):
            evs, cursors, rows2, stats = self.run_backend(backend)
            self.assertEqual(evs, base, backend)
            self.assertEqual(rows2, rows, backend)
            self.assertTrue(all(isinstance(c, int) for c in cursors), backend)
            self.assertEqual(cursors, sorted(cursors), backend)
            if backend == 'shadow':
                self.assertIn(stats, (0, None))
