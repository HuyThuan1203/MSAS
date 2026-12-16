"""G8 I27: localhost API security, negative tests against the real handler (offline, loopback only).

Host/Origin (DNS rebinding, CSRF), token fail-closed, no credentials in logs, upload bounds, path traversal,
bind policy, /api/health content, no trading routes, external sends default OFF."""
from __future__ import annotations

import http.client
import io
import json
import os
import re
import socket
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'app')]
import server  # noqa: E402

TOKEN = 'unit-test-token-not-a-secret-9f8e7d6c5b4a'


class Base(unittest.TestCase):
    token = ''

    def setUp(self):
        self.old = server.API_TOKEN
        server.API_TOKEN = self.token
        server._FAILS.clear()
        self.http = server.Server(('127.0.0.1', 0), server.Handler)
        self.port = self.http.server_address[1]
        threading.Thread(target=self.http.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True).start()
        self.err = io.StringIO()
        self.ctx = redirect_stderr(self.err)
        self.ctx.__enter__()

    def tearDown(self):
        self.ctx.__exit__(None, None, None)
        self.http.shutdown()
        self.http.server_close()
        server.API_TOKEN = self.old
        server._FAILS.clear()

    def req(self, method, path, headers=None, body=None, host='default'):
        h = dict(headers or {})
        if host == 'default':
            host = f'127.0.0.1:{self.port}'
        if host is not None:
            h['Host'] = host
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for k, v in h.items():
                c.putheader(k, v)
            if body is not None:
                c.putheader('Content-Length', str(len(body)))
            c.endheaders(body)
            r = c.getresponse()
            return r.status, dict(r.getheaders()), r.read()
        finally:
            c.close()


class HostAndOrigin(Base):
    def test_foreign_host_is_refused_dns_rebinding(self):
        for host in ('evil.example', f'evil.example:{self.port}', f'127.0.0.1.evil.example:{self.port}', 'localhost.evil.example',
                     '0x7f.1', '192.168.1.5:8080', '', None):
            for path in ('/api/health', '/api/datasets', '/'):
                st, _, body = self.req('GET', path, host=host)
                self.assertEqual(st, 403, (host, path))
                self.assertNotIn(b'candles', body)

    def test_loopback_hosts_are_accepted(self):
        for host in (f'127.0.0.1:{self.port}', f'localhost:{self.port}', 'localhost', '127.0.0.1', f'[::1]:{self.port}',
                     f'LOCALHOST:{self.port}'):
            self.assertEqual(self.req('GET', '/api/health', host=host)[0], 200, host)

    def test_cross_origin_state_changing_requests_are_refused(self):
        for origin in ('http://evil.example', 'null', f'http://127.0.0.1.evil.example:{self.port}', 'https://localhost:9999',
                       f'http://localhost:{self.port + 1}'):
            for method, path, body in (('POST', '/api/import?filename=a.csv', b'time,open,high,low,close\n'),
                                       ('POST', '/api/live/subscriptions', b'{}'),
                                       ('POST', '/api/desktop/analyze', b'{}'),
                                       ('DELETE', '/api/datasets/' + 'a' * 32, None),
                                       ('DELETE', '/api/live/subscriptions/x', None)):
                st, _, _ = self.req(method, path, {'Origin': origin, 'Content-Type': 'text/plain'}, body)
                self.assertEqual(st, 403, (origin, method, path))
        self.assertFalse([p for p in (server.DATA).glob('*.csv') if p.stat().st_size == 25])

    def test_sec_fetch_site_cross_site_is_refused_on_api(self):
        for site in ('cross-site', 'same-site'):
            self.assertEqual(self.req('GET', '/api/datasets', {'Sec-Fetch-Site': site})[0], 403, site)
            self.assertEqual(self.req('POST', '/api/import?filename=a.csv', {'Sec-Fetch-Site': site}, b'x')[0], 403, site)
        self.assertEqual(self.req('GET', '/api/datasets', {'Sec-Fetch-Site': 'same-origin'})[0], 200)

    def test_same_origin_and_non_browser_clients_still_work(self):
        self.assertEqual(self.req('GET', '/api/datasets', {'Origin': f'http://127.0.0.1:{self.port}'})[0], 200)
        st, _, _ = self.req('POST', '/api/import?filename=a.csv', {'Origin': f'http://localhost:{self.port}'}, b'not,a,table\n',
                            host=f'localhost:{self.port}')
        self.assertNotEqual(st, 403)
        self.assertNotEqual(self.req('POST', '/api/import?filename=a.csv', None, b'not,a,table\n')[0], 403)   # curl: no Origin


class NonLoopbackHostPolicy(Base):
    """The same handler as seen from a non-loopback bind (patched here: no real wildcard socket is opened)."""

    def setUp(self):
        super().setUp()
        p = mock.patch.object(server, '_loopback_bind', lambda h: False)
        p.start()
        self.addCleanup(p.stop)

    def test_tokenless_docker_style_bind_still_rejects_foreign_hosts(self):
        self.assertEqual(self.req('GET', '/api/health', host=f'127.0.0.1:{self.port}')[0], 200)      # healthcheck, published port
        self.assertEqual(self.req('GET', '/api/health', host=f'localhost:{self.port + 1000}')[0], 200)
        self.assertEqual(self.req('GET', '/api/health', host='192.168.1.5:8080')[0], 403)
        self.assertEqual(self.req('GET', '/api/health', host='attacker.example')[0], 403)

    def test_allowed_hosts_extends_the_list(self):
        with mock.patch.dict(os.environ, {'MSAS_ALLOWED_HOSTS': 'msas.lan, Other.lan'}):
            self.assertEqual(self.req('GET', '/api/health', host='msas.lan:8080')[0], 200)
            self.assertEqual(self.req('GET', '/api/health', host='other.lan')[0], 200)
            self.assertEqual(self.req('GET', '/api/health', host='evil.example')[0], 403)


class NonLoopbackWithToken(NonLoopbackHostPolicy):
    token = TOKEN

    def test_tokenless_docker_style_bind_still_rejects_foreign_hosts(self):
        # token configured: reverse-proxy host names are fine (auth protects the API), the token is still required
        self.assertEqual(self.req('GET', '/api/health', host='proxy.example')[0], 200)
        self.assertEqual(self.req('GET', '/api/datasets', host='proxy.example')[0], 401)
        self.assertEqual(self.req('GET', '/api/datasets', {'Authorization': 'Bearer ' + TOKEN}, host='proxy.example')[0], 200)

    def test_allowed_hosts_extends_the_list(self):
        with mock.patch.dict(os.environ, {'MSAS_ALLOWED_HOSTS': 'msas.lan'}):
            self.assertEqual(self.req('GET', '/api/health', host='msas.lan')[0], 200)
            self.assertEqual(self.req('GET', '/api/health', host='evil.example')[0], 403)


class TokenFailClosed(Base):
    token = TOKEN

    def test_missing_wrong_empty_and_malformed_credentials_are_401(self):
        bad = [None, {'Authorization': ''}, {'Authorization': 'Bearer '}, {'Authorization': 'Bearer'}, {'Authorization': 'Basic ' + TOKEN},
               {'Authorization': 'Bearer ' + TOKEN[:-1]}, {'Authorization': 'Bearer ' + TOKEN + 'x'},
               {'Authorization': 'Bearer ' + TOKEN.upper()}, {'Authorization': 'bearer ' + TOKEN},
               {'Authorization': 'Bearer  ' + TOKEN}, {'Cookie': 'msas_token='}, {'Cookie': 'msas_token=wrong'},
               {'Cookie': 'other=' + TOKEN}, {'Cookie': 'msas_token=' + TOKEN[:-1]}]
        for h in bad:
            server._FAILS.clear()
            self.assertEqual(self.req('GET', '/api/datasets', h)[0], 401, h)
        for q in ('', '?token=', '?token=wrong', '?token=' + TOKEN[:-1], '?tokens=' + TOKEN, '?token=%00'):
            server._FAILS.clear()
            self.assertEqual(self.req('GET', '/api/datasets' + q)[0], 401, q)

    def test_all_state_changing_routes_need_the_token(self):
        for method, path, body in (('POST', '/api/import?filename=a.csv', b'x'), ('POST', '/api/live/subscriptions', b'{}'),
                                   ('POST', '/api/desktop/analyze', b'{}'), ('DELETE', '/api/datasets/' + 'a' * 32, None),
                                   ('GET', '/api/diagnostics/snapshot', None), ('GET', '/api/live/signals', None)):
            server._FAILS.clear()
            self.assertEqual(self.req(method, path, {}, body)[0], 401, (method, path))

    def test_health_is_public_and_correct_token_works(self):
        self.assertEqual(self.req('GET', '/api/health')[0], 200)
        self.assertEqual(self.req('GET', '/api/datasets', {'Authorization': 'Bearer ' + TOKEN})[0], 200)

    def test_token_comparison_is_constant_time_and_never_empty_equal(self):
        src = (ROOT / 'app' / 'server.py').read_text('utf-8')
        self.assertIn('hmac.compare_digest', src)
        self.assertFalse(server.token_ok(''))
        server.API_TOKEN = ''
        self.assertFalse(server.token_ok(''))         # empty configured token never matches an empty credential
        self.assertFalse(server.token_ok('anything'))

    def test_failed_auth_table_is_bounded(self):
        for i in range(server.FAIL_TABLE_MAX + 50):
            server._FAILS[f'10.0.{i // 256}.{i % 256}'] = (1, 0.0)
        self.req('GET', '/api/datasets', {'Authorization': 'Bearer nope'})
        self.assertLessEqual(len(server._FAILS), server.FAIL_TABLE_MAX + 1)

    def test_cookie_is_httponly_samesite_and_wrong_login_sets_nothing(self):
        st, h, _ = self.req('GET', f'/?token={TOKEN}')
        self.assertEqual(st, 303)
        self.assertIn('HttpOnly', h['Set-Cookie'])
        self.assertIn('SameSite=Strict', h['Set-Cookie'])
        self.assertNotIn('token=', h['Location'])
        st, h, _ = self.req('GET', '/?token=wrong')
        self.assertEqual(st, 200)
        self.assertNotIn('Set-Cookie', h)

    def test_credentials_never_reach_the_log(self):
        secrets_ = [TOKEN, 'qk-AAAAAAAAAAAAAAAA', 'ck-BBBBBBBBBBBBBBBB']
        self.req('GET', f'/api/datasets?token={secrets_[0]}')
        self.req('GET', f'/api/datasets?access_token={secrets_[1]}&api_key={secrets_[2]}')
        self.req('GET', f'/?token={secrets_[0]}&x=1')
        self.req('GET', '/api/datasets', {'Authorization': 'Bearer ' + TOKEN, 'Cookie': 'msas_token=' + TOKEN})
        self.req('GET', f'/api/nothing?secret={secrets_[1]}&password={secrets_[2]}&signature={secrets_[2]}')
        log = self.err.getvalue()
        self.assertTrue(log)
        for s in secrets_:
            self.assertNotIn(s, log)

    def test_error_bodies_do_not_echo_the_credential_or_paths(self):
        for q in (f'/api/datasets?token={TOKEN}x', '/api/datasets/' + 'f' * 32):
            st, _, body = self.req('GET', q, {'Authorization': 'Bearer ' + TOKEN})
            text = body.decode('utf-8', 'replace')
            self.assertNotIn(TOKEN, text)
            self.assertNotIn(str(ROOT), text)


class Bounds(Base):
    def test_upload_limits(self):
        big = server.MAX_UPLOAD_BYTES + 1
        for headers in ({'Content-Length': str(big)}, {'Content-Length': '-5'}, {'Content-Length': 'abc'}, {}):
            c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
            c.putrequest('POST', '/api/import?filename=a.csv', skip_host=True)
            c.putheader('Host', f'127.0.0.1:{self.port}')
            for k, v in headers.items():
                c.putheader(k, v)
            c.endheaders()
            r = c.getresponse()
            self.assertIn(r.status, (400, 413, 422), headers)
            self.assertNotEqual(r.status, 200)
            c.close()
        self.req('POST', '/api/import?filename=../../evil.csv', None, b'time,open,high,low,close\n1,1,1,1,1\n')
        self.assertFalse((server.DATA.parent / 'evil.csv').exists())
        self.assertFalse((server.DATA / '..' / 'evil.csv').resolve().exists())

    def test_subscription_body_is_bounded(self):
        st, _, _ = self.req('POST', '/api/live/subscriptions', {'Content-Type': 'application/json'}, b'{"x":"' + b'a' * 5000 + b'"}')
        self.assertIn(st, (422, 503))

    def test_slow_client_timeout_is_set(self):
        self.assertIsNotNone(server.Handler.timeout)
        self.assertLessEqual(server.Handler.timeout, 120)

    def test_response_hardening_headers(self):
        _, h, _ = self.req('GET', '/api/health')
        self.assertEqual(h.get('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(h.get('Referrer-Policy'), 'no-referrer')
        self.assertEqual(h.get('Cache-Control'), 'no-store')
        self.assertNotIn('Access-Control-Allow-Origin', h)           # no CORS: cross-origin pages cannot read responses


class PathTraversal(Base):
    TRICKS = ['/../app/server.py', '/..%2fapp/server.py', '/%2e%2e/app/server.py', '/%2e%2e%2fapp%2fserver.py', '/static/../app/server.py',
              '/..\\app\\server.py', '/%5c..%5capp%5cserver.py', '/..%5capp%5cserver.py', '/%252e%252e/app/server.py',
              '/....//app/server.py', '//app/server.py', '/./../app/server.py', '/index.html/../../app/server.py',
              '/C:/Windows/win.ini', '/C:\\Windows\\win.ini', '/studio.js%00.txt', '/%00', '/..%c0%afapp/server.py',
              '/.git/config', '/../.git/HEAD', '/../VERSION', '/../msas.config.example.json', '/../ops/env.private.example',
              '/api/../app/server.py', '/api/datasets/../../app/server.py', '/api/datasets/..%2f..%2fapp%2fserver.py',
              '/api/datasets/%2e%2e%2f%2e%2e%2fapp%2fserver.py', '/api/datasets/' + '..\\' * 3 + 'server', '/api/datasets/btcusd-sample/..',
              '/api/datasets/' + 'a' * 31, '/api/datasets/' + 'A' * 32, '/api/datasets/x%00']

    def test_static_and_dataset_routes_never_leave_their_roots(self):
        for p in self.TRICKS:
            try:
                st, _, body = self.req('GET', p)
            except (http.client.HTTPException, OSError):
                continue                                         # a refused/closed connection is also safe
            self.assertNotIn(b'class Handler', body, p)
            self.assertNotIn(b'MSAS_API_TOKEN', body, p)
            self.assertNotIn(b'[core]', body, p)
            self.assertNotIn(b'for 16-bit app support', body, p)
            self.assertIn(st, (200, 303, 400, 403, 404, 422), (p, st))
            if p.startswith(('/..', '//', '/%', '/C:', '/.git', '/static/', '/api/')) and st == 200:
                self.assertTrue(body.lstrip().startswith(b'{') or b'<html' in body[:200].lower(), p)

    def test_delete_with_traversal_cannot_remove_files(self):
        victim = server.DATA.parent / 'g8-victim.txt'
        victim.write_text('keep', encoding='utf-8')
        self.addCleanup(lambda: victim.unlink(missing_ok=True))
        for p in ('/api/datasets/../g8-victim.txt', '/api/datasets/..%2fg8-victim.txt', '/api/datasets/..\\g8-victim.txt',
                  '/api/datasets/%2e%2e/g8-victim'):
            self.assertIn(self.req('DELETE', p)[0], (403, 404), p)
        self.assertTrue(victim.exists())

    def test_builtin_samples_cannot_be_deleted(self):
        self.assertEqual(self.req('DELETE', '/api/datasets/btcusd-sample')[0], 403)


class BindPolicy(unittest.TestCase):
    def test_non_loopback_without_token_is_refused(self):
        for host in ('0.0.0.0', '::', '192.168.1.10', 'example.com', ''):
            with self.assertRaises(SystemExit, msg=host):
                server.check_bind(host, '', {})

    def test_non_loopback_with_token_or_explicit_opt_in_is_allowed(self):
        server.check_bind('0.0.0.0', TOKEN, {})
        server.check_bind('0.0.0.0', '', {'MSAS_ALLOW_INSECURE_BIND': '1'})
        for host in ('127.0.0.1', 'localhost', '::1'):
            server.check_bind(host, '', {})

    def test_require_token_flag_still_fails_closed(self):
        with self.assertRaises(SystemExit):
            server.check_bind('127.0.0.1', '', {'MSAS_REQUIRE_TOKEN': '1'})

    def test_serve_refuses_before_binding(self):
        from market_gateway import config as C
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
            cfg = C.load(Path(t) / 'none.json', {'server': {'host': '0.0.0.0', 'port': 0}, 'storage': {'data_dir': t}}, env={})
            old = (server.API_TOKEN, server.CONFIG)
            server.API_TOKEN = ''
            try:
                with mock.patch.dict(os.environ, {}), mock.patch.object(server, 'Server') as srv:
                    os.environ.pop('MSAS_ALLOW_INSECURE_BIND', None)
                    with self.assertRaises(SystemExit):
                        server.serve(cfg)
                    srv.assert_not_called()
            finally:
                server.API_TOKEN = old[0]
                server.configure(old[1])

    def test_default_config_binds_loopback(self):
        from market_gateway import config as C
        self.assertEqual(C.load(Path('none.json'), {}, env={})['server']['host'], '127.0.0.1')


class HealthAndSurface(Base):
    def test_health_leaks_nothing_sensitive(self):
        st, _, body = self.req('GET', '/api/health')
        data = json.loads(body)
        self.assertEqual(set(data), {'ok', 'service', 'version', 'schema_version', 'datasets', 'realtime', 'live_series'})
        text = body.decode()
        for needle in (str(ROOT), str(Path.home()), os.environ.get('USERNAME', '\0'), 'token', 'secret', 'password'):
            self.assertNotIn(needle.lower(), text.lower(), needle)

    def test_no_trading_or_broker_routes_exist(self):
        src = (ROOT / 'app' / 'server.py').read_text('utf-8')
        paths = set(re.findall(r"'(/api/[A-Za-z0-9_/.-]*)'", src))
        self.assertTrue(paths)
        for p in paths:
            self.assertIsNone(re.search(r'order|trade|trading|broker|position|withdraw|transfer|wallet|account|buy|sell', p, re.I), p)
        for p in ('/api/order', '/api/trade', '/api/trade/x', '/api/broker', '/api/withdraw'):
            for m in ('GET', 'POST', 'DELETE'):
                self.assertEqual(self.req(m, p, {}, b'{}' if m == 'POST' else None)[0], 404, (m, p))

    def test_unsupported_methods_are_not_served(self):
        for m in ('PUT', 'PATCH', 'OPTIONS', 'TRACE'):
            st = self.req(m, '/api/datasets')[0]
            self.assertIn(st, (501, 405), m)


class ExternalSendsOff(unittest.TestCase):
    def test_defaults_send_nothing(self):
        from market_gateway import config as C
        import notifications as N
        cfg = C.load(Path('none.json'), {}, env={})
        self.assertFalse(cfg['notifications']['enabled'])
        self.assertIsNone(N.attach(mock.Mock(signal_listeners=[]), cfg, None))
        self.assertIsNone(N.build_transport({'enabled': False}, {'MSAS_TELEGRAM_BOT_TOKEN': '123456:' + 'A' * 30}))
        self.assertIsNone(N.build_transport({'enabled': True}, {}))                      # enabled but no token: no transport
        self.assertEqual(cfg['plugins']['enabled'], [])

    def test_bot_commands_have_no_trading_surface(self):
        src = (ROOT / 'notifications' / 'bot_commands.py').read_text('utf-8')
        cmds = set(re.findall(r"'(/[a-z]+)'", src))
        self.assertTrue(cmds and cmds <= {'/start', '/status', '/watchlist', '/pause', '/resume'}, cmds)

    def test_telegram_errors_redact_the_bot_token(self):
        from notifications.telegram import TelegramTransport, TransportError
        tok = '123456789:' + 'Ab_' * 10
        for exc in (OSError('failed https://api.telegram.org/bot' + tok + '/sendMessage'),
                    ConnectionError('bot' + tok)):
            def fetch(url, data, timeout, _e=exc):
                raise _e
            with self.assertRaises(TransportError) as cm:
                TelegramTransport(tok, fetch=fetch).send(1, 'x')
            self.assertNotIn(tok, str(cm.exception))
            self.assertNotIn(tok, cm.exception.detail)

    def test_desktop_forces_notifications_off(self):
        import desktop_service as D
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
            home = Path(t)
            (home / 'msas.config.json').write_text(json.dumps({'notifications': {'enabled': True, 'telegram': {'enabled': True}},
                                                               'server': {'host': '0.0.0.0'}}), encoding='utf-8')
            cfg = D.desktop_config(home, 'gui')
            self.assertFalse(cfg['notifications']['enabled'])
            self.assertEqual(cfg['server']['host'], '127.0.0.1')


if __name__ == '__main__':
    unittest.main()
