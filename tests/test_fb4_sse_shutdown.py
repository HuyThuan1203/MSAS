"""Feedback 4 lane D: an open event stream survives stop_services().

stop_services() clears the module global LIVE while SSE threads are still in their loop. The stream must keep the manager it
started with and end cleanly; before the fix it raised AttributeError and wrote a 500 reply inside the event stream.
"""
from __future__ import annotations

import queue
import socket
import sys
import threading
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app')]
import server  # noqa: E402


class FakeSeries:
    """A series that never stops by itself: only the manager's `stopped` flag may end the stream."""

    def __init__(self):
        self.stopped = threading.Event()
        self.listener = types.SimpleNamespace(overflow=False, queue=queue.Queue())
        self.left = threading.Event()

    def listen(self, after):
        return self.listener

    def unlisten(self, lst):
        self.left.set()


class StreamShutdown(unittest.TestCase):
    def test_open_stream_ends_cleanly_when_the_services_stop(self):
        series = FakeSeries()
        live = types.SimpleNamespace(stopped=threading.Event(), get=lambda key: series, stop=lambda: live.stopped.set())
        self.addCleanup(setattr, server, 'LIVE', server.LIVE)
        server.LIVE = live
        httpd = server.Server(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, kwargs={'poll_interval': .05}, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        port = httpd.server_address[1]
        with socket.create_connection(('127.0.0.1', port), timeout=10) as conn:
            conn.sendall(f'GET /api/live/events?subscription_id=x HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n\r\n'.encode())
            got = b''
            series.listener.queue.put({'id': 1, 'type': 'closed'})
            while b'"id": 1' not in got:              # the stream is inside its loop now
                got += conn.recv(65536)
            server.stop_services()                    # the real shutdown path: LIVE becomes None, then the manager stops
            self.assertIsNone(server.LIVE)
            series.listener.queue.put({'id': 2, 'type': 'closed'})   # wakes the loop; it may or may not still be sent
            while chunk := conn.recv(65536):
                got += chunk
        self.assertTrue(series.left.wait(5), 'the listener was not released')
        self.assertEqual(got.count(b'HTTP/1.0 '), 1, 'a second HTTP reply was written into the event stream')
        self.assertNotIn(b'500', got.split(b'\r\n\r\n', 1)[1])


if __name__ == '__main__':
    unittest.main()
