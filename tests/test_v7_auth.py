"""G3 private API: token auth, cookie login, rate limit, log redaction (offline)."""
from __future__ import annotations

import http.client
import io
import json
import sys
import threading
import unittest
from contextlib import redirect_stderr
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
import server  # noqa: E402

TOKEN = 'test-token-not-a-secret-0123456789'


class TestAuth(unittest.TestCase):
    def setUp(self):
        self.old = server.API_TOKEN
        server.API_TOKEN = TOKEN
        server._FAILS.clear()
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()
        server.API_TOKEN = self.old
        server._FAILS.clear()

    def get(self, path, headers=None):
        c = http.client.HTTPConnection('127.0.0.1', self.http.server_port, timeout=10)
        c.request('GET', path, headers=headers or {})
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, dict(r.getheaders()), body

    def test_health_open_api_closed(self):
        with redirect_stderr(io.StringIO()):
            self.assertEqual(self.get('/api/health')[0], 200)
            self.assertEqual(self.get('/api/datasets')[0], 401)
            self.assertEqual(self.get('/api/datasets', {'Authorization': 'Bearer wrong'})[0], 401)
            self.assertEqual(self.get('/api/datasets', {'Authorization': f'Bearer {TOKEN}'})[0], 200)
            self.assertEqual(self.get(f'/api/datasets?token={TOKEN}')[0], 200)
            self.assertEqual(self.get('/')[0], 200)            # the page itself loads; its API calls need the cookie

    def test_login_redirect_cannot_inject_headers(self):
        with redirect_stderr(io.StringIO()):
            status, headers, _ = self.get(f'/?token={TOKEN}&x=%0d%0aX-Injected:%20yes&lang=vi')
        self.assertEqual(status, 303)
        self.assertNotIn('X-Injected', headers)
        self.assertEqual(headers['Location'], '/?x=%0D%0AX-Injected%3A+yes&lang=vi')

    def test_cookie_login_hides_token(self):
        with redirect_stderr(io.StringIO()) as err:
            status, headers, _ = self.get(f'/?token={TOKEN}&lang=vi')
            self.assertEqual(status, 303)
            self.assertEqual(headers['Location'], '/?lang=vi')
            cookie = headers['Set-Cookie']
            self.assertIn('HttpOnly', cookie)
            self.assertIn('SameSite=Strict', cookie)
            self.assertEqual(self.get('/api/datasets', {'Cookie': cookie.split(';')[0]})[0], 200)
        self.assertNotIn(TOKEN, err.getvalue(), 'token must never reach the request log')
        self.assertIn('token=***', err.getvalue())

    def test_rate_limit_after_failures(self):
        with redirect_stderr(io.StringIO()):
            for _ in range(server.FAIL_LIMIT):
                self.assertEqual(self.get('/api/datasets', {'Authorization': 'Bearer nope'})[0], 401)
            status, _, body = self.get('/api/datasets', {'Authorization': f'Bearer {TOKEN}'})
        self.assertEqual(status, 429)
        self.assertEqual(json.loads(body)['code'], 'AUTH_RATE_LIMIT')

    def test_no_token_configured_is_v6_behaviour(self):
        server.API_TOKEN = ''
        with redirect_stderr(io.StringIO()):
            self.assertEqual(self.get('/api/datasets')[0], 200)


if __name__ == '__main__':
    unittest.main()
