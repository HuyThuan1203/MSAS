"""An early rejection (403/401) with an unread request body must still reach the client (no RST / WinError 10053)."""
import http.client
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
sys.path.insert(0, str(ROOT))
import server  # noqa: E402


class EarlyRejectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.http = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        cls.port = cls.http.server_port
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.http.server_close()

    def post(self, headers, size):
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            c.putrequest('POST', '/api/import', skip_host=True, skip_accept_encoding=True)
            for k, v in headers.items():
                c.putheader(k, v)
            c.putheader('Content-Length', str(size))
            c.endheaders(b'x' * size)
            r = c.getresponse()
            r.read()
            return r.status
        finally:
            c.close()

    def test_rejections_with_large_bodies_always_arrive(self):
        for size in (1, 4096, 300_000, 900_000):
            for i in range(25):
                self.assertEqual(self.post({'Host': f'127.0.0.1:{self.port}', 'Origin': 'http://evil.example'}, size), 403, (size, i))
                self.assertEqual(self.post({'Host': 'evil.example'}, size), 403, (size, i))


if __name__ == '__main__':
    unittest.main()
