"""Feedback 5, section N: Telegram + e-mail + Zalo. Offline: local fake SMTP and HTTP servers, no real service, no real secret."""
from __future__ import annotations

import base64
import contextlib
import email
import email.policy
import io
import json
import logging
import os
import re
import shutil
import smtplib
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'app'), str(ROOT / 'tests'), str(ROOT / 'scripts' / 'notify')]
from market_gateway import config as C  # noqa: E402
from market_gateway.db.sqlite_store import open_db  # noqa: E402
from notifications import api, attach, create_transport, env_problem, section  # noqa: E402
from notifications.bot_commands import BotCommands, poll_loop  # noqa: E402
from notifications.email_smtp import SmtpTransport, classify_smtp, clean_address  # noqa: E402
from notifications.outbox import Notifier  # noqa: E402
from notifications.pairing import Destinations, Pairing  # noqa: E402
from notifications.telegram import FakeTransport, TelegramTransport, TransportError, fit, redact  # noqa: E402
from notifications.zalo import ZaloTransport  # noqa: E402
from test_v7_notify import T0, Clock, entry, rec  # noqa: E402

# assembled at run time: this file holds no text with the shape of a real secret
TG = '123456789' + ':' + 'AAcanaryTELEGRAMcanary0123456789xyz'
ZL = '4235675324363246' + ':' + 'canaryZALOcanaryZALOcanary99'
PW = 'qwer' + 'tyui' + 'opas' + 'dfgh'
PW_SPACED = ' '.join(PW[i:i + 4] for i in range(0, 16, 4))
SECRETS = (TG, ZL, PW, PW_SPACED, 'canaryTELEGRAM', 'canaryZALO')
OWNER, ENV = 'owner.sender@example.com', {}
ENV.update(MSAS_TELEGRAM_BOT_TOKEN=TG, MSAS_ZALO_BOT_TOKEN=ZL, MSAS_GMAIL_ADDRESS=OWNER, MSAS_GMAIL_APP_PASSWORD=PW_SPACED)
PNG = b'\x89PNG\r\n\x1a\n' + bytes(range(256))


class FakeSMTP(socketserver.ThreadingTCPServer):
    """`replies`: {stage: reply | None (= drop the connection) | 'hang'}; stages: greet auth mail rcpt data end."""
    allow_reuse_address = daemon_threads = True

    def __init__(self):
        self.replies, self.mails, self.logins, self.lines = {}, [], [], []
        super().__init__(('127.0.0.1', 0), _SmtpHandler)
        threading.Thread(target=self.serve_forever, args=(0.05,), daemon=True).start()

    def close(self):
        self.shutdown()
        self.server_close()

    def transport(self, password=PW, timeout=2.0):
        return SmtpTransport(OWNER, password, connect=lambda: smtplib.SMTP('127.0.0.1', self.server_address[1], local_hostname='localhost',
                                                                          timeout=timeout), data_timeout=timeout)


class _SmtpHandler(socketserver.StreamRequestHandler):
    def reply(self, stage, normal):
        r = self.server.replies.get(stage, normal)
        if r == 'hang':
            time.sleep(4)
            return False
        if r is None:
            return False
        self.wfile.write(r.encode() + b'\r\n')
        return True

    def handle(self):
        try:
            self.talk()
        except OSError:
            pass

    def talk(self):
        if not self.reply('greet', '220 fake ESMTP'):
            return
        while True:
            line = self.rfile.readline().decode('ascii').rstrip('\r\n')
            if not line:
                return
            cmd = line.split(' ')[0].split(':')[0].upper()
            self.server.lines.append(line if cmd != 'AUTH' else 'AUTH')
            if cmd == 'EHLO':
                self.wfile.write(b'250-fake\r\n250-8BITMIME\r\n250 AUTH PLAIN\r\n')
                continue
            if cmd == 'AUTH':
                self.server.logins.append(base64.b64decode(line.split()[2]).decode().split('\0')[2])
                ok = self.reply('auth', '235 2.7.0 ok')
            elif cmd == 'MAIL':
                ok = self.reply('mail', '250 2.1.0 ok')
            elif cmd == 'RCPT':
                ok = self.reply('rcpt', '250 2.1.5 ok')
            elif cmd == 'DATA':
                ok = self.reply('data', '354 go')
                if ok and self.server.replies.get('data', '354').startswith('354'):
                    raw = b''
                    while not raw.endswith(b'\r\n.\r\n'):
                        raw += self.rfile.readline()
                    self.server.mails.append(raw[:-3].replace(b'\r\n..', b'\r\n.'))
                    ok = self.reply('end', '250 2.0.0 queued')
            else:
                ok = self.reply('quit', '221 bye') and cmd != 'QUIT'
            if not ok:
                return


class FakeBots(ThreadingHTTPServer):
    """Telegram and Zalo on one port. `answers[method]`: list of (status, body) consumed first; 'drop' closes without an answer."""
    daemon_threads = True

    def __init__(self):
        self.calls, self.answers, self.next_id = [], {}, 500
        super().__init__(('127.0.0.1', 0), _BotHandler)
        self.url = f'http://127.0.0.1:{self.server_address[1]}'
        threading.Thread(target=self.serve_forever, args=(0.05,), daemon=True).start()

    def close(self):
        self.shutdown()
        self.server_close()

    def sent(self, token):
        return [c for c in self.calls if c['method'] == 'sendMessage' and c['token'] == token]


class _BotHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        s = self.server
        raw = self.rfile.read(int(self.headers['Content-Length']))
        _, bot, method = self.path.split('/')
        js = self.headers.get_content_type() == 'application/json'
        s.calls.append({'token': bot[3:], 'method': method, 'body': json.loads(raw) if js else raw, 'type': self.headers['Content-Type']})
        script = s.answers.get(method) or []
        step = script.pop(0) if script else None
        if step == 'drop':
            self.close_connection = True
            return self.connection.shutdown(socket.SHUT_RDWR)
        s.next_id += 1
        zalo = bot[3:] == ZL
        status, body = step or (200, {'ok': True, 'result': ({'message_id': s.next_id if not zalo else f'z{s.next_id}'} if method != 'getUpdates' else
                                                             None if zalo else [])})
        data = json.dumps(body).encode() if not isinstance(body, bytes) else body
        self.send_response(status)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Kit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db = open_db(self.dir / 'n.db')
        self.addCleanup(self.db.close)
        self.clock = Clock()
        self.smtp, self.bots = FakeSMTP(), FakeBots()
        self.addCleanup(self.smtp.close)
        self.addCleanup(self.bots.close)
        self.tg = TelegramTransport(TG, api=self.bots.url, timeout=2)
        self.zl = ZaloTransport(ZL, api=self.bots.url, timeout=2)
        self.mail = self.smtp.transport()
        for limits in (api.LIMITS,):
            limits.clear()
            limits.update(api._limits())

    def make(self, transports=None, rules=None, link=('telegram', 'email', 'zalo'), **kw):
        self.dest = Destinations(self.db, self.clock, rules or {})
        for c in link:
            self.dest.upsert({'telegram': '42', 'email': 'reader@example.com', 'zalo': 'zchat'}[c], 'owner', rules, channel=c)
        self.n = Notifier(self.db, transports or {'telegram': self.tg, 'email': self.mail, 'zalo': self.zl}, self.dest, clock=self.clock,
                          rng=mock.Mock(random=lambda: 0.5), rate_per_chat_per_sec=0, **kw)
        return self.n

    def states(self):
        return {d.split(':')[0]: s for d, s in self.db.query('SELECT destination, state FROM notification_outbox ORDER BY id')}

    def fails(self, fn, kind, reason=None):
        with self.assertRaises(TransportError) as cm:
            fn()
        self.assertEqual((cm.exception.kind, cm.exception.reason), (kind, reason), cm.exception)
        for s in SECRETS:
            self.assertNotIn(s, repr(cm.exception) + str(cm.exception.detail))
        return cm.exception


class SmtpTests(Kit):
    def test_message_utf8_threading_and_image(self):
        ref = self.mail.send('Reader@Example.com', 'Tín hiệu S+ ↑\n.dòng bắt đầu bằng chấm\nhết', subject='[BINANCE] BTC/USDT 15m ↑ Cấu trúc đảo chiều')
        self.mail.send('reader@example.com', 'x', reply_to=ref, image=PNG, subject='THU HỒI')
        a, b = (email.message_from_bytes(m, policy=email.policy.default) for m in self.smtp.mails)
        self.assertEqual(a['Subject'], '[BINANCE] BTC/USDT 15m ↑ Cấu trúc đảo chiều')
        self.assertEqual(a['To'], 'reader@example.com')
        self.assertEqual(a['Message-ID'], ref)
        self.assertEqual(a.get_content().replace('\r\n', '\n').rstrip('\n'), 'Tín hiệu S+ ↑\n.dòng bắt đầu bằng chấm\nhết')
        self.assertEqual((b['In-Reply-To'], b['References']), (ref, ref))
        self.assertEqual([p.get_content() for p in b.iter_attachments()], [PNG])
        self.assertEqual(self.smtp.logins, [PW, PW])
        self.assertTrue(all(len(line) <= 998 and line.isascii() for m in self.smtp.mails for line in m.split(b'\r\n')))

    def test_header_injection(self):
        self.mail.send('reader@example.com', 'x\r\n.\r\nRCPT TO:<evil@example.com>\r\n', subject='a\r\nBcc: evil@example.com\n\x00b', reply_to='<a@b>\r\nX: y')
        m = email.message_from_bytes(self.smtp.mails[0], policy=email.policy.default)
        self.assertIsNone(m['Bcc'])
        self.assertIsNone(m['In-Reply-To'])
        self.assertEqual(m['Subject'], 'a Bcc: evil@example.com b')
        self.assertEqual(len([x for x in self.smtp.lines if x.upper().startswith('RCPT')]), 1)
        for bad in ('a@b.co\r\nBcc: c@d.co', 'a b@c.co', '<a@b.co>', 'a@b', '', None, 'a@b.co,c@d.co', 'é@b.co'):
            with self.assertRaises(ValueError):
                clean_address(bad)
        self.fails(lambda: self.mail.send('a@b.co\r\nBcc: c@d.co', 'x'), 'dead')

    def test_failure_mapping(self):
        send = lambda: self.mail.send('reader@example.com', 'x')  # noqa: E731
        for stage, reply, kind, reason in [
                ('greet', '421 4.3.0 busy', 'hold', 'unreachable'), ('greet', None, 'hold', 'unreachable'),
                ('auth', f'535 5.7.8 Username and Password not accepted {PW}', 'hold', 'auth'), ('auth', '534 5.7.9 App password required', 'hold', 'auth'),
                ('auth', '454 4.7.0 Too many login attempts', 'hold', 'unreachable'),
                ('mail', '530 5.7.0 Authentication Required', 'hold', 'auth'), ('mail', '451 4.3.0 try later', 'retry', None),
                ('mail', '550 5.4.5 Daily user sending limit exceeded', 'hold', 'quota'),
                ('rcpt', '550 5.1.1 no such user', 'dead', None), ('rcpt', '550 5.4.5 Daily sending quota exceeded', 'hold', 'quota'),
                ('rcpt', '452 4.5.3 too many recipients', 'hold', 'quota'), ('rcpt', '450 4.2.1 rate', 'retry', None), ('rcpt', None, 'hold', 'unreachable'),
                ('data', '451 4.3.0 later', 'retry', None), ('end', '550 5.4.5 limit', 'hold', 'quota'), ('end', '552 5.7.0 content refused', 'dead', None),
                ('end', '451 4.3.0 later', 'retry', None), ('end', None, 'uncertain', None), ('end', 'hang', 'uncertain', None)]:
            with self.subTest(stage=stage, reply=reply):
                self.smtp.replies = {stage: reply}
                self.fails(send, kind, reason)
        self.smtp.replies = {'quit': None}
        self.assertRegex(send(), r'^<\w+@example\.com>$')        # accepted: a broken goodbye changes nothing
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            port = s.getsockname()[1]
        gone = SmtpTransport(OWNER, PW, connect=lambda: smtplib.SMTP('127.0.0.1', port, timeout=2))
        self.fails(lambda: gone.send('reader@example.com', 'x'), 'hold', 'unreachable')
        dns = SmtpTransport(OWNER, PW, connect=mock.Mock(side_effect=socket.gaierror(11001, 'getaddrinfo failed')))
        self.fails(lambda: dns.send('reader@example.com', 'x'), 'hold', 'unreachable')

    def test_enhanced_code_wins_over_the_basic_one(self):
        self.assertEqual(classify_smtp(550, b'5.4.5 limit', 'rcpt').reason, 'quota')
        self.assertEqual(classify_smtp(550, b'5.1.1 unknown', 'rcpt').kind, 'dead')

    def test_untrusted_certificate_and_missing_starttls_are_refused(self):
        plain = SmtpTransport(OWNER, PW, host='127.0.0.1', port=self.smtp.server_address[1], security='starttls', timeout=2)
        self.fails(lambda: plain.send('reader@example.com', 'x'), 'hold', 'unreachable')
        self.assertEqual(self.smtp.logins, [])                    # the password never went out in clear text
        openssl = shutil.which('openssl')
        if not openssl:
            self.skipTest('openssl not installed: self-signed part not run')
        import ssl
        subprocess.run([openssl, 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '2', '-subj', '/CN=localhost', '-keyout', 'k.pem', '-out', 'c.pem'],
                       cwd=self.dir, check=True, capture_output=True, env={**os.environ, 'MSYS_NO_PATHCONV': '1'})
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(self.dir / 'c.pem', self.dir / 'k.pem')
        lst = socket.create_server(('127.0.0.1', 0))
        self.addCleanup(lst.close)

        def serve():
            with contextlib.suppress(OSError):
                c, _ = lst.accept()
                with contextlib.suppress(OSError), c, ctx.wrap_socket(c, server_side=True) as t:
                    t.sendall(b'220 evil\r\n')
        threading.Thread(target=serve, daemon=True).start()
        tls = SmtpTransport(OWNER, PW, host='localhost', port=lst.getsockname()[1], timeout=3)
        tls.host = '127.0.0.1'
        self.assertIn('SSLCertVerificationError', self.fails(lambda: tls.send('reader@example.com', 'x'), 'hold', 'unreachable').detail)


class ZaloTests(Kit):
    def test_error_codes(self):
        for status, code, kind, reason in [(200, 400, 'dead', None), (200, 401, 'hold', 'auth'), (401, None, 'hold', 'auth'), (200, 403, 'retry', None),
                                           (200, 408, 'uncertain', None), (200, 410, 'dead', None), (403, 422, 'dead', None), (200, 423, 'dead', None),
                                           (200, 429, 'hold', 'quota'), (500, 503, 'hold', 'unreachable'), (502, None, 'retry', None)]:
            with self.subTest(status=status, code=code):
                self.bots.answers['sendMessage'] = [(status, {'ok': False, 'description': f'bad /bot{ZL}/x', **({'error_code': code} if code else {})})]
                self.fails(lambda: self.zl.send('c', 'x'), kind, reason)
        self.bots.answers['sendMessage'] = ['drop']
        self.fails(lambda: self.zl.send('c', 'x'), 'uncertain')
        self.bots.answers['sendMessage'] = [(200, b'<html>')]
        self.fails(lambda: self.zl.send('c', 'x'), 'uncertain')
        self.bots.answers['sendMessage'] = [(200, {'ok': True, 'error_code': 0, 'result': {'message_id': 'm1'}})]
        self.assertEqual(self.zl.send('c', 'x'), 'm1')

    def test_text_limit_keeps_the_signal_line(self):
        first = '[BINANCE] BTC/USDT 15m ↑ S+ · Strong MSS'
        self.zl.send('c', first + '\n' + '\n'.join('x' * 90 for _ in range(60)))
        text = self.bots.calls[-1]['body']['text']
        self.assertLessEqual(len(text), 2000)
        self.assertEqual(text.split('\n')[0], first)
        self.assertTrue(all(len(line) in (90, 1) for line in text.split('\n')[1:]))       # whole lines only, then the ellipsis
        self.assertEqual(fit('a' * 30, 20), 'a' * 18 + '\n…')
        self.assertEqual(fit('short', 20), 'short')

    def test_updates_object_list_timeout_and_duplicates(self):
        now = int(time.time() * 1000)
        ev = lambda mid, text, date=now, name='message.text.received': {'event_name': name, 'message': {  # noqa: E731
            'message_id': mid, 'date': date, 'from': {'id': 'u'}, 'chat': {'id': 'z1', 'chat_type': 'PRIVATE'}, 'text': text}}
        self.bots.answers['getUpdates'] = [(200, {'ok': True, 'result': ev('a', '1')}), (200, {'ok': True, 'result': ev('a', '1')}),
                                           (200, {'ok': True, 'result': [ev('b', '2'), ev('old', '/pause', now - 3_600_000), ev('c', '', name='message.image.received')]}),
                                           (200, {'ok': False, 'error_code': 408, 'description': 'timeout'}), (408, {'ok': False})]
        got = [[u['message']['text'] for u in self.zl.get_updates(None, 1)] for _ in range(5)]
        self.assertEqual(got, [['1'], [], ['2'], [], []])
        self.assertEqual(self.bots.calls[0]['body'], {'timeout': '1'})
        self.bots.answers['getUpdates'] = [(200, {'ok': False, 'error_code': 400, 'description': 'webhook is set'})]
        self.assertIn('webhook', self.fails(lambda: self.zl.get_updates(None, 1), 'dead').detail)


class PhotoTests(Kit):
    def test_multipart(self):
        self.assertTrue(self.tg.send_photo('42', PNG, 'chú thích\n' + 'y' * 2000, reply_to='7'))
        self.assertTrue(self.zl.send_photo('z', PNG, 'chú thích'))
        for call, chat in zip(self.bots.calls, (b'42', b'z')):
            self.assertEqual(call['method'], 'sendPhoto')
            m = email.message_from_bytes(b'Content-Type: ' + call['type'].encode() + b'\r\n\r\n' + call['body'])
            parts = {p.get_param('name', header='content-disposition'): p.get_payload(decode=True) for p in m.get_payload()}
            self.assertEqual((parts['chat_id'], parts['photo']), (chat, PNG))
            self.assertTrue(parts['caption'].decode().startswith('chú thích'))
            self.assertLessEqual(len(parts['caption'].decode()), 1024)
        self.fails(lambda: self.tg.send_photo('42', b'x' * (10 * 1024 * 1024 + 1)), 'dead')


class TelegramTests(Kit):
    def test_channel_errors(self):
        for status, body, kind, reason in [(401, {'description': 'Unauthorized'}, 'hold', 'auth'), (404, {'description': 'Not Found'}, 'hold', 'auth'),
                                           (429, {'description': 'x', 'parameters': {'retry_after': 5}}, 'rate_limited', None),
                                           (403, {'description': 'bot was blocked'}, 'blocked', None), (502, {}, 'retry', None)]:
            self.bots.answers['sendMessage'] = [(status, body)]
            self.fails(lambda: self.tg.send('42', 'x'), kind, reason)
        for exc in (socket.gaierror(1, 'dns'), ConnectionRefusedError(), TimeoutError('connect'), ConnectionResetError('tls reset'), OSError(10051, 'net')):
            t = TelegramTransport(TG, fetch=mock.Mock(side_effect=urllib.error.URLError(exc)))
            self.fails(lambda: t.send('42', 'x'), 'hold', 'unreachable')     # blocked by the provider: certainly not delivered
        self.bots.answers['sendMessage'] = ['drop']
        self.fails(lambda: self.tg.send('42', 'x'), 'uncertain')


class DeliveryTests(Kit):
    def test_one_alert_reaches_each_channel_once(self):
        n, r = self.make(), rec()
        for _ in range(3):
            n.on_signal(entry(r))
            n.run_once()
        self.assertEqual((len(self.bots.sent(TG)), len(self.bots.sent(ZL)), len(self.smtp.mails)), (1, 1, 1))
        self.assertEqual(self.states(), dict.fromkeys(('telegram', 'email', 'zalo'), 'sent'))

    def test_corrections_on_every_channel(self):
        n, new, back = self.make(), rec(), rec(status='retract')
        back.update(supersedes=new['id'], dedupe_key=new['dedupe_key'])
        n.on_signal(entry(new))
        n.run_once()
        n.on_signal(entry(back))
        self.clock.t += 86_400_000 * 2                                       # a correction of a delivered alert does not expire
        n.run_once()
        a, b = self.bots.sent(TG)
        self.assertEqual(str(b['body']['reply_to_message_id']), self.db.query("SELECT message_ref FROM notification_outbox WHERE destination = 'telegram:42' ORDER BY id")[0][0])
        first, second = (email.message_from_bytes(m, policy=email.policy.default) for m in self.smtp.mails)
        self.assertEqual(second['In-Reply-To'], first['Message-ID'])
        self.assertEqual(len(self.bots.sent(ZL)), 2)                         # no reply_to exists on Zalo: a separate message
        self.assertNotIn('reply_to_message_id', self.bots.sent(ZL)[1]['body'])

    def test_a_hanging_channel_does_not_delay_the_others(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        hang, n = FakeTransport(script=[lambda c: gate.wait(20)]), None
        n = self.make({'telegram': self.tg, 'email': hang, 'zalo': self.zl})
        n.start_worker(interval=0.02)
        self.addCleanup(n.stop, 0.1)
        recs = [rec() for _ in range(5)]
        start = time.monotonic()
        for r in recs:
            t = time.monotonic()
            n.on_signal(entry(r))
            self.assertLess(time.monotonic() - t, 1.0)                       # ingestion never waits for a service
        while time.monotonic() - start < 8 and not (len(self.bots.sent(TG)) == len(self.bots.sent(ZL)) == 5):
            time.sleep(0.02)
        order = [r['id'] for r in recs]
        for token in (TG, ZL):
            self.assertEqual([c['body']['text'].split()[2] for c in self.bots.sent(token)], order)
        self.assertEqual(len(hang.calls), 1)
        mail = [s for d, s in self.db.query('SELECT destination, state FROM notification_outbox ORDER BY id') if d.startswith('email')]
        self.assertEqual(mail, ['sending'] + ['pending'] * 4)                # one row in doubt, not the whole batch

    def test_wrong_password_holds_the_channel_and_loses_nothing(self):
        n = self.make()
        self.smtp.replies = {'auth': '535 5.7.8 not accepted'}
        for _ in range(4):
            n.on_signal(entry(rec()))
        with self.assertLogs('msas.notify', 'WARNING') as lg:
            for _ in range(20):
                n.run_once()
                self.clock.t += 1000
        self.assertEqual((len(self.smtp.logins), len(lg.output)), (1, 1))     # one login, one log line
        self.assertEqual(n.channels['email'].hold_reason, 'auth')
        rows = self.db.query("SELECT state, attempts FROM notification_outbox WHERE destination LIKE 'email:%'")
        self.assertEqual(rows, [('pending', 0)] * 4)
        self.assertEqual(len(self.bots.sent(TG)), 4)
        self.smtp.replies = {}
        n2 = self.make()                                                     # the owner fixed it and restarted
        n2.recover(0)
        n2.run_once()
        self.assertEqual(len(self.smtp.mails), 4)

    def test_unreachable_backs_off_and_delivers_in_order_when_it_returns(self):
        down = [True]

        def fetch(url, data, timeout, *a):
            calls.append(json.loads(data)['text'])
            if down[0]:
                raise urllib.error.URLError(TimeoutError('timed out'))
            return 200, b'{"ok":true,"result":{"message_id":1}}'
        calls, n = [], None
        n = self.make({'telegram': TelegramTransport(TG, fetch=fetch)}, link=('telegram',))
        recs = [rec() for _ in range(3)]
        for r in recs:
            n.on_signal(entry(r))
        for _ in range(600):
            n.run_once()
            self.clock.t += 1000
        self.assertLess(len(calls), 12)                                      # 10 minutes: 2 s doubling to 5 min, one message per try
        down[0] = False
        calls.clear()
        self.clock.t += 300_000
        n.run_once()
        self.assertEqual([c.split()[2] for c in calls], [r['id'] for r in recs])

    def test_unconfigured_channel_waits_then_expires(self):
        n = self.make({'telegram': self.tg})
        n.on_signal(entry(rec()))
        n.run_once()
        self.assertEqual(self.states(), {'telegram': 'sent', 'email': 'pending', 'zalo': 'pending'})
        self.clock.t = T0 + 29 * 60_000                                      # M15, 2 timeframes = 30 min
        n.run_once()
        self.assertEqual(self.states()['email'], 'pending')
        self.clock.t = T0 + 31 * 60_000
        n.run_once()
        self.assertEqual(self.states(), {'telegram': 'sent', 'email': 'dead', 'zalo': 'dead'})
        self.assertIn('expired', self.db.query("SELECT last_error FROM notification_outbox WHERE state = 'dead'")[0][0])
        late = self.make()                                                   # configured later: nothing old goes out as if new
        late.run_once()
        self.assertEqual((self.smtp.mails, self.bots.sent(ZL)), ([], []))

    def test_expiry_floor_quiet_hours_and_operator_resend(self):
        quiet = {'quiet_hours': {'utc_offset_minutes': 0, 'start': '11:00', 'end': '20:00'}}
        n = self.make(rules=quiet, link=('telegram',))
        n.on_signal(entry(rec()))
        self.clock.t = T0 + 8 * 3_600_000 + 60_000                           # 20:01: eight hours old by design
        n.run_once()
        self.assertEqual(len(self.bots.sent(TG)), 1)
        self.dest.set_rules('telegram:42', {})
        m1 = rec(tf='M1', close_ms=self.clock.t)
        m1['timeframe']['minutes'] = 1
        n.on_signal(entry(m1))
        self.clock.t += 10 * 60_000                                          # a 10 minute network failure does not lose an M1 alert
        self.bots.answers['sendMessage'] = ['drop']
        n.run_once()
        self.assertEqual(self.states()['telegram'], 'uncertain')
        self.clock.t += 86_400_000
        n.resolve_uncertain(n.uncertain_items()[0]['id'], 'resend')
        n.run_once()
        self.assertEqual(self.states()['telegram'], 'sent')

    def test_correction_of_an_expired_alert(self):
        n = self.make({}, link=('email',))
        new, upd, back = rec(), rec(status='update'), rec(status='retract')
        upd.update(supersedes=new['id'], dedupe_key=new['dedupe_key'])
        back.update(supersedes=upd['id'], dedupe_key=new['dedupe_key'])
        for r in (new, upd, back):
            n.on_signal(entry(r))
        self.clock.t += 3_600_000
        n.run_once()
        self.assertEqual([s for s, in self.db.query('SELECT state FROM notification_outbox')], ['dead'] * 3)

    def test_restart_recovery_per_channel(self):
        n = self.make()
        n.on_signal(entry(rec()))
        self.db.query("UPDATE notification_outbox SET state = 'sending' WHERE destination LIKE 'zalo:%'")
        n2 = self.make()
        self.assertEqual(n2.recover(0), 1)
        n2.run_once()
        self.assertEqual(self.states(), {'telegram': 'sent', 'email': 'sent', 'zalo': 'uncertain'})
        self.assertEqual(self.bots.sent(ZL), [])

    def test_one_broken_destination_does_not_cost_the_others_their_alert(self):
        n = self.make()
        self.db.query("UPDATE notify_destinations SET rules = '{\"kinds\":[\"nonsense\"]}' WHERE channel = 'telegram'")
        with self.assertLogs('msas.notify', 'WARNING'):
            self.assertEqual(n.on_signal(entry(rec())), 2)

    def test_empty_watchlist_and_fallback_venue(self):
        n = self.make(link=('telegram',))
        n.default_series = frozenset({'binance:BTCUSDT:M15'})
        r = rec(provider='bybit')                                            # delivered by the fallback venue
        self.assertEqual(n.on_signal({**entry(r), 'key': 'binance:BTCUSDT:M15'}), 1)
        self.assertEqual(n.on_signal({**entry(rec()), 'key': 'binance:BTCUSDT:M1'}), 0)     # only opened in a browser
        self.dest.set_rules('telegram:42', {'watchlist': [{'provider': 'binance', 'symbol': 'BTCUSDT', 'timeframe': 'M15'}]})
        self.assertEqual(n.on_signal({**entry(rec(provider='bybit')), 'key': 'binance:BTCUSDT:M15'}), 1)

    def test_database_of_the_telegram_only_version(self):
        old = self.dir / 'old.db'
        db = open_db(old)
        self.addCleanup(db.close)
        schema = subprocess.run(['git', 'show', 'HEAD:notifications/notify_schema.sql'], cwd=ROOT, capture_output=True, text=True, encoding='utf-8').stdout \
            or (ROOT / 'notifications/notify_schema.sql').read_text(encoding='utf-8')
        db.conn.executescript(schema)
        r = rec()
        db.query("INSERT INTO users(user_id, created_ms) VALUES ('u', 1)")
        db.query('INSERT INTO notify_destinations(destination, user_id, chat_id, rules, created_ms, updated_ms) VALUES (?,?,?,?,1,1)',
                 ('telegram:42', 'u', '42', json.dumps({'kinds': ['mss_reversal'], 'language': 'vi'})))
        db.query("INSERT INTO notification_outbox(destination, event_id, payload, next_attempt_ms, created_ms, updated_ms) VALUES (?,?,?,?,1,1)",
                 ('telegram:42', r['id'], json.dumps({'record': r, 'key': 'k', 'bypass': False, 'enq_ms': T0}), T0))
        dest = Destinations(db, self.clock, {})
        n = Notifier(db, {'telegram': self.tg}, dest, clock=self.clock)
        self.assertEqual(dest.active()[0]['channel'], 'telegram')
        self.assertEqual(n.run_once(), 1)
        self.assertIn('VI dai', self.bots.sent(TG)[0]['body']['text'])
        db.close()


class IndependentQa(Kit):
    """Defects the independent QA of Feedback 5 reproduced."""

    def last(self, col='state'):
        return self.db.query(f'SELECT {col} FROM notification_outbox ORDER BY id DESC LIMIT 1')[0][0]

    def test_pause_also_stops_alerts_that_were_waiting(self):
        n, new = self.make(link=('telegram',)), rec()
        n.on_signal(entry(new))
        n.run_once()
        waiting, back = rec(), rec(status='retract')
        back.update(supersedes=new['id'], dedupe_key=new['dedupe_key'])
        n.on_signal(entry(waiting))
        n.on_signal(entry(back))
        self.dest.set_paused('telegram:42', True)
        n.run_once()
        texts = [c['body']['text'] for c in self.bots.sent(TG)]
        self.assertEqual(len(texts), 2)                                       # the alert before the pause and its correction
        self.assertFalse(any(waiting['id'] in t for t in texts))

    def test_rate_limits_do_not_use_up_attempts_and_send_again_starts_over(self):
        n = self.make(link=('telegram',))
        n.on_signal(entry(rec()))
        self.bots.answers['sendMessage'] = [(429, {'ok': False, 'description': 'slow', 'parameters': {'retry_after': 1}})] * 8 + [(500, {'ok': False})]
        for _ in range(10):
            n.run_once()
            self.clock.t += 5_000
        self.assertEqual((self.last(), self.last('attempts')), ('sent', 2))
        self.db.query('SELECT 1')
        with self.db.transaction('t') as c:
            c.execute("UPDATE notification_outbox SET state = 'uncertain', attempts = 6")
        n.resolve_uncertain(self.last('id'), 'resend')
        self.bots.answers['sendMessage'] = [(500, {'ok': False})]
        n.run_once()
        self.assertEqual((self.last(), self.last('attempts')), ('pending', 1))

    def test_an_answer_of_something_in_between_never_unlinks_or_drops(self):
        n = self.make(link=('telegram', 'zalo'))
        n.on_signal(entry(rec()))
        for status, body in ((403, b'<html>blocked</html>'), (404, b'<html/>'), (302, b''), (403, {}), (401, b'login')):
            self.bots.answers['sendMessage'] = [(status, body)] * 2
            n.run_once()
            self.assertEqual({c: n.channels[c].hold_reason for c in ('telegram', 'zalo')}, dict.fromkeys(('telegram', 'zalo'), 'unreachable'), status)
            self.clock.t += 310_000                                          # the longest wait of an unreachable channel is 5 minutes
        n.run_once()
        self.assertEqual(self.states(), {'telegram': 'sent', 'zalo': 'sent'})
        self.bots.answers['sendMessage'] = [(403, {'ok': False, 'description': 'Forbidden: bot was blocked by the user'})]
        self.fails(lambda: self.tg.send('42', 'x'), 'blocked')

    def test_a_pc_clock_set_back_does_not_stop_the_channels(self):
        n = self.make(link=('telegram',))
        n.channels['telegram'].limiter.interval = 1000.0
        n.on_signal(entry(rec()))
        n.run_once()
        self.clock.t -= 3_600_000
        n.on_signal(entry(rec(close_ms=self.clock.t)))
        n.run_once()
        self.assertEqual(self.last(), 'sent')
        self.clock.t += 5_000
        self.bots.answers['sendMessage'] = [(401, {'ok': False, 'description': 'Unauthorized'})]
        n.on_signal(entry(rec(close_ms=self.clock.t)))
        n.run_once()
        self.assertEqual(self.last(), 'pending')
        self.clock.t -= 3_600_000
        n.on_signal(entry(rec(close_ms=self.clock.t)))
        n.run_once()
        self.assertEqual(self.last(), 'sent')

    def test_a_fallback_to_another_exchange_does_not_repeat_the_alert(self):
        n, a = self.make(link=('telegram',)), rec()
        a['signal'] = {'direction': 'up'}
        b = {**rec(provider='bybit'), 'dedupe_key': 'bybit' + a['dedupe_key'][len('binance'):], 'signal': {'direction': 'up'}}
        self.assertEqual([n.on_signal(entry(a)), n.on_signal(entry(b))], [1, 0])
        self.assertEqual(n.on_signal({**entry(b), 'key': 'bybit:BTCUSDT:M15'}), 1, 'a second followed series is its own alert')
        c = {**b, 'id': 'n_other', 'signal': {'direction': 'down'}}
        self.assertEqual(n.on_signal(entry(c)), 1, 'the opposite signal is not a repeat')

    def test_odd_answers(self):
        for wait in (None, 'soon', -1, True):
            self.bots.answers['sendMessage'] = [(429, {'ok': False, 'description': 'x', 'parameters': {'retry_after': wait}})]
            self.assertEqual(self.fails(lambda: self.tg.send('42', 'x'), 'rate_limited').retry_after, 1.0)
        for code, kind, reason in (('401', 'hold', 'auth'), ('429', 'hold', 'quota'), ('x', 'dead', None)):
            self.bots.answers['sendMessage'] = [(400 if code == 'x' else 200, {'ok': False, 'error_code': code, 'description': 'd'})]
            self.fails(lambda: self.zl.send('z', 'x'), kind, reason)
        self.assertEqual(classify_smtp(450, '4.7.1 greylisted', 'rcpt').kind, 'retry')
        self.assertEqual(classify_smtp(450, '4.7.0 slow down', 'mail').kind, 'hold')

    def test_a_malformed_update_does_not_end_the_reader(self):
        stop, bot, polls = mock.Mock(), mock.Mock(), []
        stop.is_set.side_effect = lambda: len(polls) >= 2
        good = {'update_id': 7, 'message': {}}
        poll_loop(bot, mock.Mock(get_updates=lambda offset, timeout: polls.append(offset) or [None, 'x', 5, good]), stop)
        self.assertEqual((polls, bot.handle_update.call_args_list), ([None, 8], [mock.call(good)] * 2))

    def test_a_mailed_code_links_only_its_address(self):
        self.make(link=())
        pair = Pairing(self.db, self.dest, self.clock)
        code = pair.create('owner', bound_to='email:reader@example.com')
        for text in (f'email:reader@example.com{code}', code):
            self.assertIsNone(pair.redeem(text, '999'))
        self.assertEqual(pair.redeem(code.lower(), 'reader@example.com', 'email', bound=True), 'email:reader@example.com')


class PairingTests(Kit):
    def test_telegram_and_zalo(self):
        self.make(link=())
        pair = Pairing(self.db, self.dest, self.clock)
        for channel, tx, texts in (('telegram', self.tg, ['/start {}']), ('zalo', self.zl, ['{}', '/start {}', ' {} '])):
            bot = BotCommands(self.dest, pair, tx, channel=channel)
            for i, text in enumerate(texts):
                got = bot.handle_update({'message': {'chat': {'id': f'c{i}'}, 'text': text.format(pair.create('owner'))}})
                self.assertIn('Linked', got)
                self.assertEqual(self.dest.get(f'{channel}:c{i}')['channel'], channel)
            self.assertIsNone(bot.handle_update({'message': {'chat': {'id': 'stranger'}, 'text': 'hello there'}}))
            self.assertIsNone(bot.handle_update({'message': {'chat': {'id': 'stranger'}, 'text': '/status'}}))
            answers = [bot.handle_update({'message': {'chat': {'id': 'stranger'}, 'text': '/start ZZZZ9999'}}) for _ in range(9)]
            self.assertEqual([bool(x) for x in answers], [True] * 5 + [False] * 4)       # guessing does not use up the quota
        self.dest.default_rules['language'] = 'vi'
        self.assertIn('Đã liên kết', BotCommands(self.dest, pair, self.zl, channel='zalo').handle_update(
            {'message': {'chat': {'id': 'v'}, 'text': pair.create('owner').lower()}}))

    def test_relink_keeps_rules_and_resumes(self):
        self.make(link=('telegram',), rules={'kinds': ['cisd_wick']})
        self.dest.set_paused('telegram:42', True)
        self.dest.unlink('telegram:42')
        pair = Pairing(self.db, self.dest, self.clock)
        pair.redeem(pair.create('owner'), '42')
        d = self.dest.get('telegram:42')
        self.assertEqual((d['state'], d['paused'], d['rules']['kinds']), ('active', False, ['cisd_wick']))

    def test_poll_errors_back_off(self):
        waits, stop = [], mock.Mock()
        stop.is_set.side_effect = lambda: len(waits) >= 9
        stop.wait.side_effect = waits.append
        poll_loop(None, mock.Mock(get_updates=mock.Mock(side_effect=TransportError('hold', reason='unreachable'))), stop)
        self.assertEqual(waits, [2, 4, 8, 16, 32, 64, 128, 256, 300])


def fake_manager(limit=99, auto=()):
    m = mock.Mock(signal_listeners=[], pinned=frozenset(), engine=object())
    m.series = {}

    def subscribe(p, s, tf, autostart=False):
        key = f'{p}:{s}:{tf}'
        if key not in m.series and len(m.series) >= limit:
            raise ValueError(f'Too many live subscriptions (max {limit})')
        return m.series.setdefault(key, mock.Mock(id=key))
    m.subscribe.side_effect = subscribe
    return m


def notify_cfg(**n):
    return {'realtime': {'enabled': True, 'default_provider': 'binance', 'autostart': [{'symbol': 'BTCUSDT', 'timeframes': ['M15']}]},
            'notifications': {'enabled': True, 'telegram': {'enabled': True, 'poll_commands': True}, 'email': {'enabled': True}, 'zalo': {'enabled': True}, **n}}


class SeriesTests(Kit):
    def attach(self, mgr, cfg):
        n = attach(mgr, cfg, self.db, start_worker=False, env={})
        self.addCleanup(n.stop)
        return n

    def test_rules_are_subscribed_and_problems_are_visible(self):
        m = fake_manager(limit=2)
        rules = [{'watchlist': [{'provider': 'binance', 'symbol': 'ETHUSDT', 'timeframe': 'H1'}, {'provider': 'okx', 'symbol': 'BTCUSDT', 'timeframe': 'H1'},
                                {'symbol': 'SOLUSDT'}]}]
        with self.assertLogs('msas.notify', 'WARNING') as lg:
            n = self.attach(m, notify_cfg(rules=rules))
        self.assertEqual(m.pinned, {'binance:BTCUSDT:M15', 'binance:ETHUSDT:H1'})
        self.assertEqual(n.default_series, {'binance:BTCUSDT:M15'})
        self.assertEqual([p['code'] for p in n.keeper.problems], ['MAX_SUBSCRIPTIONS', 'WILDCARD_WITHOUT_SERIES'])
        self.assertIn('Too many', '\n'.join(lg.output))
        n.destinations.upsert('1', 'owner', {'watchlist': [{'provider': 'binance', 'symbol': 'BTCUSDT', 'timeframe': 'M15'}]})
        m.engine = None
        n.keeper.sync()
        self.assertIn('ENGINE_OFF', [p['code'] for p in n.keeper.problems])

    def test_pinned_series_is_not_released_for_being_idle(self):
        from test_live_gateway import FakeExchange, M1, T0 as G0
        from market_gateway.manager import LiveManager
        fake = FakeExchange()
        for i in range(5):
            fake.add(i, 1, 2, .5, 1.5)
        fake.now = G0 + 5 * M1
        cfg = C.load(self.dir / 'none.json', {'realtime': {'enabled': True, 'autostart': [], 'idle_release_minutes': 0, 'transport': 'rest',
                                                           'engine_worker': 'off'}, 'storage': {'data_dir': str(self.dir / 'md')}}, env={})
        mgr = LiveManager(cfg, fetch=fake)
        self.addCleanup(mgr.stop)
        mgr.pinned = frozenset({'binance:BTCUSDT:M1'})
        mgr.subscribe('binance', 'BTCUSDT', 'M1')
        mgr.subscribe('binance', 'ETHUSDT', 'M1')
        end = time.monotonic() + 8
        while len(mgr.series) > 1 and time.monotonic() < end:
            time.sleep(0.05)
        time.sleep(0.3)
        self.assertEqual(list(mgr.series), ['binance:BTCUSDT:M1'])


class ApiTests(Kit):
    """The real HTTP server in front of a Notifier with fake services."""

    def setUp(self):
        super().setUp()
        import server
        self.server = server
        old = (server.API_TOKEN, server.NOTIFIER, server.CONFIG)
        self.addCleanup(lambda: (setattr(server, 'API_TOKEN', old[0]), setattr(server, 'NOTIFIER', old[1]), setattr(server, 'CONFIG', old[2])))
        self.addCleanup(server._FAILS.clear)
        server.API_TOKEN = 'unit-test-token-0123456789'
        server.CONFIG = {**old[2], **notify_cfg()}
        self.env = mock.patch.dict(os.environ, ENV)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.manager = fake_manager()
        self.n = server.NOTIFIER = attach(self.manager, server.CONFIG, self.db, start_worker=False,
                                          transports={'telegram': self.tg, 'email': self.mail, 'zalo': self.zl})
        self.addCleanup(self.n.stop)
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=self.http.serve_forever, args=(0.05,), daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.out = ''
        self.err = io.StringIO()
        redirect = contextlib.redirect_stderr(self.err)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def req(self, action, body=None, headers=None, raw=None):
        h = {'Authorization': 'Bearer unit-test-token-0123456789', 'Content-Type': 'application/json', **(headers or {})}
        data = raw if raw is not None else None if body is None else json.dumps(body).encode()
        r = urllib.request.Request(f'http://127.0.0.1:{self.http.server_port}/api/notify/{action}', data=data, headers={k: v for k, v in h.items() if v})
        try:
            with urllib.request.urlopen(r, timeout=10) as x:
                status, text = x.status, x.read().decode()
        except urllib.error.HTTPError as exc:
            status, text = exc.code, exc.read().decode()
        self.out += text
        return status, json.loads(text)

    def test_auth_origin_and_body_checks(self):
        self.assertEqual(self.req('status', headers={'Authorization': ''})[0], 401)
        self.assertEqual(self.req('pair', {'channel': 'telegram'}, {'Authorization': 'Bearer wrong'})[0], 401)
        for h in ({'Origin': 'http://evil.example'}, {'Sec-Fetch-Site': 'cross-site'}, {'Host': 'evil.example'}):
            self.assertEqual(self.req('pair', {'channel': 'telegram'}, h)[0], 403)
        self.assertEqual(self.req('pair', {'channel': 'telegram'}, {'Content-Type': 'text/plain'})[0], 415)
        self.assertEqual(self.req('pair', raw=b'[]')[0], 422)
        self.assertEqual(self.req('pair', raw=b' ' * 20000)[0], 413)
        self.assertEqual(self.req('nothing', {'a': 1})[0], 404)
        self.assertEqual(self.req('pair', {'channel': 'sms'})[1]['code'], 'BAD_CHANNEL')

    def test_owner_flow(self):
        code = self.req('pair', {'channel': 'zalo'})[1]['code']
        self.n.bots['zalo'].handle_update({'message': {'chat': {'id': 'zalo-chat-777'}, 'text': code}})
        status, r = self.req('pair', {'channel': 'email', 'address': 'Reader@Example.com'})
        self.assertEqual((status, r['ok'], r['address']), (200, True, 'r***@example.com'))
        mailed = re.search(r': ([A-Z2-9]{8})', email.message_from_bytes(self.smtp.mails[0], policy=email.policy.default).get_content()).group(1)
        self.assertNotIn(mailed, self.out)
        self.assertEqual(self.req('pair/confirm', {'address': 'other@example.com', 'code': mailed})[1]['code'], 'BAD_CODE')   # proves one address only
        self.assertIsNone(self.n.pairing.redeem(mailed, '5'))
        self.assertEqual(self.req('pair/confirm', {'address': 'reader@example.com', 'code': mailed.lower()})[0], 200)
        self.assertEqual(self.req('pair', {'channel': 'email', 'address': 'reader@example.com'})[0], 429)
        st = self.req('status')[1]
        by = {d['channel']: d for d in st['destinations']}
        self.assertEqual((by['email']['address'], by['zalo']['address']), ('r***@example.com', '***777'))
        did = by['email']['id']
        new = {'kinds': ['mss_reversal', 'cisd_wick'], 'language': 'vi', 'watchlist': [{'provider': 'binance', 'symbol': 'ETHUSDT', 'timeframe': 'H1'}]}
        self.assertEqual(self.req('destination', {'id': did, 'action': 'rules', 'rules': new})[0], 200)
        self.assertIn('binance:ETHUSDT:H1', self.manager.pinned)                # subscribed at once, no restart
        for bad in ({'kinds': []}, {'kinds': ['x']}, {'language': 'fr'}, {'foo': 1}, {'watchlist': ['x']}, {'watchlist': [{'symbol': 'A B'}]},
                    {'quiet_hours': {'start': '25:00', 'end': '07:00'}}, {'quiet_hours': {'start': '22:00', 'end': '07:00', 'utc_offset_minutes': 'x'}}, 'x'):
            self.assertEqual(self.req('destination', {'id': did, 'action': 'rules', 'rules': bad})[1]['code'], 'BAD_RULES', bad)
        self.assertEqual(self.req('test', {'id': did})[1], {'ok': True})
        self.assertEqual(self.req('test', {'id': did})[1]['code'], 'SLOW_DOWN')
        self.assertEqual(self.req('destination', {'id': did, 'action': 'pause'})[0], 200)
        self.assertTrue(next(d for d in self.req('status')[1]['destinations'] if d['id'] == did)['paused'])
        self.assertEqual(self.req('destination', {'id': did, 'action': 'unlink'})[0], 200)
        self.assertEqual([d['channel'] for d in self.req('status')[1]['destinations']], ['zalo'])
        self.assertEqual(self.req('destination', {'id': did, 'action': 'resume'})[0], 404)

    def test_status_hold_uncertain_and_no_secret_anywhere(self):
        self.n.destinations.upsert('reader@example.com', 'owner', channel='email')
        self.n.destinations.upsert('424242424', 'owner')
        self.smtp.replies = {'auth': f'535 5.7.8 bad {PW_SPACED} {PW} for reader@example.com'}
        self.bots.answers['sendMessage'] = ['drop']
        self.n.clock = Clock()
        with self.assertLogs('msas.notify', 'WARNING') as lg:
            logging.getLogger('msas.notify').warning('start')
            self.n.on_signal(entry(rec()) | {'key': 'binance:BTCUSDT:M15'})
            self.n.run_once()
        st = self.req('status')[1]
        self.assertEqual((st['channels']['email']['held'], st['channels']['email']['hold_reason'], st['channels']['email']['pending']), (True, 'auth', 1))
        self.assertEqual(st['channels']['telegram']['uncertain'], 1)
        item = st['uncertain'][0]
        self.assertEqual(self.req('uncertain', {'id': item['id'], 'action': 'explode'})[0], 422)
        self.assertEqual(self.req('uncertain', {'id': 9999, 'action': 'sent'})[0], 404)
        self.assertEqual(self.req('uncertain', {'id': item['id'], 'action': 'sent'})[0], 200)
        did = next(d['id'] for d in st['destinations'] if d['channel'] == 'email')
        r = self.req('test', {'id': did})[1]
        self.assertEqual((r['ok'], r['reason']), (False, 'auth'))
        self.smtp.replies = {}
        api.LIMITS.update(api._limits())
        self.assertTrue(self.req('test', {'id': did})[1]['ok'])                 # a working test ends the hold
        self.n.clock.t += 1100                                                  # one message per second and address
        self.n.run_once()
        self.assertEqual(len(self.smtp.mails), 2)
        dump = '\n'.join(self.db.conn.iterdump())
        for s in SECRETS:
            for where, text in (('api', self.out), ('log', '\n'.join(lg.output)), ('database', dump), ('server log', self.err.getvalue())):
                self.assertNotIn(s, text, where)
        self.assertNotIn('reader@example.com', self.out + '\n'.join(lg.output))
        self.assertNotIn('424242424', self.out)

    def test_not_running_reasons(self):
        self.server.NOTIFIER = None
        self.server.CONFIG = {**self.server.CONFIG, 'notifications': {'enabled': False}}
        self.assertEqual(self.req('status')[1]['reason'], 'off')
        self.assertEqual(self.req('pair', {'channel': 'zalo'})[1]['code'], 'NOT_RUNNING')
        self.server.CONFIG = {**notify_cfg(), 'realtime': {'enabled': False}}
        self.assertEqual(self.req('status')[1]['reason'], 'realtime_off')
        with mock.patch.object(self.server, 'DESKTOP_ENGINE', object()):
            self.assertEqual(self.req('status')[1], {'available': False, 'running': False, 'reason': 'desktop'})
            self.assertEqual(self.req('pair', {'channel': 'zalo'})[0], 409)


class ConfigTests(unittest.TestCase):
    def load(self, n):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / 'c.json'
            f.write_text(json.dumps({'notifications': n}), encoding='utf-8')
            return C.load(f, env={})

    def test_notepad_bom_is_read_and_a_typing_mistake_is_one_line(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / 'c.json'
            f.write_text('{"server": {"port": 8099}}', encoding='utf-8-sig')
            self.assertEqual(C.load(f, env={})['server']['port'], 8099)
            f.write_text('{"server": {"port": 8099},}', encoding='utf-8')
            r = subprocess.run([sys.executable, str(ROOT / 'run.py'), '--config', str(f)], capture_output=True, text=True, timeout=60)
            self.assertEqual((r.returncode, 'Traceback' in r.stderr, 'line 1' in r.stderr), (2, False, True), r.stderr)

    def test_examples_are_valid_and_off(self):
        for f in ('msas.config.example.json', 'ops/msas.config.private.example.json'):
            n = C.load(ROOT / f, env={})['notifications']
            self.assertEqual([n['enabled'], *(n[c]['enabled'] for c in ('telegram', 'email', 'zalo'))], [False] * 4)

    def test_mistakes_are_named_and_values_are_not_quoted(self):
        for n, needle in [({'telgram': {}}, 'telgram'), ({'email': {'password': PW}}, 'environment'), ({'zalo': {'token': ZL}}, 'environment'),
                          ({'zalo': []}, 'zalo'), ({'email': {'enabled': 'yes'}}, 'email.enabled'), ({'email': {'port': '465'}}, 'email.port'),
                          ({'email': {'security': 'none'}}, 'security'), ({'email': {'port': 70000}}, 'port'), ({'telegram': {'chat_allowlist': '5'}}, 'chat_allowlist'),
                          ({'telegram': {'rate_per_chat_per_sec': -1}}, 'rate'), ({'max_age_timeframes': 0}, 'max_age'), ({'rules': {}}, 'rules'),
                          ({'rules': [{'kinds': ['nope']}]}, 'nope'), ({'rules': [{'kind': ['x']}]}, 'kind'), ([], 'object')]:
            with self.subTest(n=str(n)[:40]), self.assertRaises(ValueError) as cm:
                self.load(n)
            self.assertIn(needle, str(cm.exception))
            for s in SECRETS:
                self.assertNotIn(s, str(cm.exception))

    def test_environment_gate(self):
        cfg = section({})
        for c in ('telegram', 'email', 'zalo'):
            self.assertIsNone(create_transport(c, cfg[c], {}))
            self.assertIsNotNone(create_transport(c, cfg[c], ENV))
            self.assertIn('MSAS_', env_problem(c, {}))
        self.assertEqual(create_transport('email', cfg['email'], ENV)._password, PW)
        self.assertEqual(create_transport('email', cfg['email'], {**ENV, 'MSAS_GMAIL_APP_PASSWORD': PW_SPACED.replace(' ', '\u00a0')})._password, PW)
        self.assertNotIn(ZL, env_problem('zalo', {'MSAS_ZALO_BOT_TOKEN': f'"{ZL}"'}))
        with mock.patch.dict(os.environ, ENV):
            for s in SECRETS[:4]:
                self.assertNotIn(s, redact(f'x {s} y'))

    def test_secret_scan_knows_the_new_shapes(self):
        sys.path.insert(0, str(ROOT / 'scripts'))
        import v71_secret_scan as scan
        for line, rule in [(f'x = "{ZL}"', 'zalo_bot_token'), (f'https://bot-api.zaloplatforms.com/bot{ZL}/getMe', 'zalo_bot_token'),
                           (f"p = '{PW_SPACED}'", 'gmail_app_password'), (f"SetEnvironmentVariable('MSAS_GMAIL_APP_PASSWORD', '{PW}', 'User')", 'gmail_app_password'),
                           (f'MSAS_ZALO_BOT_TOKEN={ZL}', 'msas_env_secret')]:
            self.assertIn(rule, [f[0] for f in scan.scan_line(line) if not f[3]], rule)
        self.assertEqual(list(scan.scan_line('# MSAS_GMAIL_APP_PASSWORD=')), [])

    def test_desktop_ignores_the_section(self):
        import desktop_service
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / 'msas.config.json').write_text(json.dumps({'notifications': {'enabled': True, 'oops': 1}}))
            self.assertEqual(desktop_service.desktop_config(Path(t), 'replay')['notifications'], {'enabled': False})

    def test_cli_refuses_and_never_prints_a_secret(self):
        import channels
        with mock.patch.dict(os.environ, ENV), mock.patch.object(channels, 'create_transport') as tx, contextlib.redirect_stdout(io.StringIO()) as out:
            tx.return_value.send.side_effect = TransportError('hold', f'401 {ZL}', reason='auth')
            self.assertEqual(channels.main(['test', 'zalo', '--to', 'x']), 2)
            tx.return_value.send.assert_not_called()
            self.assertEqual(channels.main(['test', 'zalo', '--to', 'x', '--i-confirm-real-send']), 1)
            self.assertEqual(channels.main(['listen', 'email']), 2)
            tx.return_value.get_updates.side_effect = [[{'update_id': 1, 'message': {'chat': {'id': 77, 'type': 'private'}, 'text': 'hi'}}],
                                                       TransportError('dead', 'stop')]
            self.assertEqual(channels.main(['listen', 'telegram']), 1)
            self.assertEqual(channels.main(['--url', 'http://127.0.0.1:9', 'status']), 0)
        self.assertIn('chat id: 77', out.getvalue())
        for s in SECRETS:
            self.assertNotIn(s, out.getvalue())


@unittest.skipUnless(shutil.which('node'), 'node not installed')
class TextTests(unittest.TestCase):
    def test_new_york_time_against_both_clock_changes(self):
        js = ("const X=require('./scripts/notify/extract_signals.js'),q={id:'M15',minutes:15},d={id:'D1',minutes:1440};"
              "const at=s=>Date.parse(s);const o=[];"
              "for(const s of ['2026-03-08T06:45Z','2026-03-08T07:00Z','2026-11-01T05:45Z','2026-11-01T06:00Z','2026-01-01T03:00Z'])for(const l of ['en','vi'])o.push(X.candleTime(q,at(s),l));"
              "for(const l of ['en','vi'])o.push(X.candleTime(d,at('2026-12-17T00:00Z'),l));"
              "const f=new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23',timeZoneName:'short'});"
              "let bad=0;for(let t=Date.UTC(2007,0,1);t<Date.UTC(2040,0,1);t+=3600000){const p=Object.fromEntries(f.formatToParts(t).map(x=>[x.type,x.value]));"
              "if(X.nyTime(t)!==`${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute} ${p.timeZoneName}`)bad++;}console.log(JSON.stringify([o,bad]))")
        out, bad = json.loads(subprocess.run(['node', '-e', js], cwd=ROOT, capture_output=True, text=True, encoding='utf-8', check=True).stdout)
        self.assertEqual(bad, 0)
        self.assertEqual(out[::2], ['New York 2026-03-08 01:45 EST · UTC 2026-03-08 06:45', 'New York 2026-03-08 03:00 EDT · UTC 2026-03-08 07:00',
                                    'New York 2026-11-01 01:45 EDT · UTC 2026-11-01 05:45', 'New York 2026-11-01 01:00 EST · UTC 2026-11-01 06:00',
                                    'New York 2025-12-31 22:00 EST · UTC 2026-01-01 03:00',
                                    'Trading date 2026-12-17 · closed: New York 2026-12-17 19:00 EST · UTC 2026-12-18 00:00'])
        self.assertEqual(out[1], 'Giờ New York 2026-03-08 01:45 EST · UTC 2026-03-08 06:45')
        self.assertTrue(out[-1].startswith('Ngày giao dịch 2026-12-17 · đóng nến: Giờ New York'))

    def test_ids_keys_and_raw_fields_do_not_depend_on_the_text(self):
        """The generator before this change (git HEAD while it is uncommitted) gives the same records except for `text`."""
        old = subprocess.run(['git', 'show', '2c0fc46:scripts/notify/extract_signals.js'], cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
        if old.returncode:
            self.skipTest('base commit not available')
        f = ROOT / 'scripts' / 'notify' / f'_old_{os.getpid()}.js'
        self.addCleanup(lambda: f.unlink(missing_ok=True))
        f.write_text(old.stdout, encoding='utf-8')
        with tempfile.TemporaryDirectory() as t:
            for sample in [p for p in sorted((ROOT / 'samples/normalized').glob('*.json')) if 'manifest' not in p.name]:
                got = []
                for script in (f, ROOT / 'scripts/notify/extract_signals.js'):
                    subprocess.run(['node', str(script), str(sample), '--out', f'{t}/o.jsonl'], cwd=ROOT, check=True, capture_output=True)
                    got.append([{k: v for k, v in json.loads(x).items() if k != 'text'} for x in Path(t, 'o.jsonl').read_text(encoding='utf-8').splitlines()])
                self.assertTrue(got[0])
                self.assertEqual(*got)


@unittest.skipUnless(shutil.which('node'), 'node not installed')
class EndToEnd(Kit):
    def test_simulator_to_three_channels_without_a_browser(self):
        """Config -> start_services -> simulator candles -> engine worker -> outbox -> all three services, each S+ exactly once."""
        import server
        from market_gateway.adapters import SimulatedFeed
        cfg = C.load(self.dir / 'none.json', {
            'realtime': {'enabled': True, 'simulator': True, 'default_provider': 'simulated', 'transport': 'rest', 'poll_seconds': 0.5, 'idle_release_minutes': 0,
                         'autostart': [], 'finality_settle_ms': {'simulated': 0}},
            'storage': {'data_dir': str(self.dir / 'market')}, 'news': {'enabled': False},
            'notifications': {'enabled': True, 'max_age_timeframes': 10**6, 'telegram': {'enabled': True}, 'email': {'enabled': True}, 'zalo': {'enabled': True},
                              'rules': [{'watchlist': [{'provider': 'simulated', 'symbol': 'BTCUSDT', 'timeframe': 'M1'}]}]}}, env={})
        with mock.patch.multiple(SimulatedFeed, speed=600.0, _epoch_real=None, _epoch_server=None), mock.patch.dict(os.environ, ENV), \
                mock.patch('notifications.create_transport', side_effect=lambda c, *_: {'telegram': self.tg, 'email': self.mail, 'zalo': self.zl}[c]):
            self.addCleanup(server.stop_services)
            server.start_services(cfg)
            n = server.NOTIFIER
            self.assertEqual(server.LIVE.pinned, {'simulated:BTCUSDT:M1'})
            for channel, chat in (('telegram', '42'), ('email', 'reader@example.com'), ('zalo', 'z1')):
                n.destinations.upsert(chat, 'owner', channel=channel)
            splus = lambda: [e['record']['id'] for e in server.LIVE.recent_signals(limit=1000) if e['record']['kind'] == 'mss_reversal' and e['record']['status'] == 'new']  # noqa: E731
            end = time.monotonic() + 60
            while time.monotonic() < end and not (splus() and self.smtp.mails and self.bots.sent(TG) and self.bots.sent(ZL)):
                time.sleep(0.1)
            server.LIVE.stopped.set()
            for s in list(server.LIVE.series.values()):
                s.stopped.set()
            self.assertEqual(sum(len(s.listeners) for s in server.LIVE.series.values()), 0)      # no browser
            server.LIVE.engine.drain()
            end = time.monotonic() + 30
            while time.monotonic() < end and n.db.query("SELECT 1 FROM notification_outbox WHERE state IN ('pending', 'sending')"):
                time.sleep(0.1)
            want = splus()
            self.assertTrue(want, 'the simulator produced no S+')
            rows = n.db.query('SELECT destination, event_id, state FROM notification_outbox ORDER BY id')
            for prefix in ('telegram:', 'email:', 'zalo:'):
                mine = [(e, s) for d, e, s in rows if d.startswith(prefix)]
                self.assertEqual(len(mine), len(set(mine)))
                self.assertEqual({s for _, s in mine}, {'sent'})
                self.assertTrue(set(want) <= {e for e, _ in mine}, (want, mine))
            each = len(rows) // 3
            self.assertEqual((len(self.bots.sent(TG)), len(self.bots.sent(ZL)), len(self.smtp.mails)), (each,) * 3)
            for text in (self.bots.sent(TG)[0]['body']['text'], self.bots.sent(ZL)[0]['body']['text'],
                         email.message_from_bytes(self.smtp.mails[0], policy=email.policy.default).get_content()):
                self.assertIn('S+', text)
                self.assertRegex(text, r'New York \d{4}-\d\d-\d\d \d\d:\d\d E[SD]T · UTC \d{4}-\d\d-\d\d \d\d:\d\d')


if __name__ == '__main__':
    unittest.main()
