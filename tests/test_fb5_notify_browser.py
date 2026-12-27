"""Feedback 5, section N: the Notifications panel in a real browser, against the real server code with fake services."""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'app'), str(ROOT / 'tests')]
from market_gateway.db.sqlite_store import open_db  # noqa: E402
from notifications import api, attach  # noqa: E402
from notifications.telegram import FakeTransport, TransportError  # noqa: E402
from test_fb5_notify_channels import ENV, SECRETS, fake_manager, notify_cfg  # noqa: E402
from v71_ui_harness import require_browser  # noqa: E402

PW = BROWSER = None


def setUpModule():
    global PW, BROWSER
    PW, BROWSER = require_browser()


def tearDownModule():
    if BROWSER:
        BROWSER.close()
        PW.stop()


class MailBox(FakeTransport):
    wants_subject = True

    def send(self, chat_id, text, reply_to=None, parse_mode=None, subject=''):
        return super().send(chat_id, text)


class Panel(unittest.TestCase):
    def setUp(self):
        import server
        self.server = server
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        old = (server.API_TOKEN, server.NOTIFIER, server.CONFIG, server.DESKTOP_ENGINE)
        self.addCleanup(lambda: [setattr(server, k, v) for k, v in zip(('API_TOKEN', 'NOTIFIER', 'CONFIG', 'DESKTOP_ENGINE'), old)])
        server.API_TOKEN, server.CONFIG = '', {**old[2], **notify_cfg()}
        env = mock.patch.dict(os.environ, ENV)
        env.start()
        self.addCleanup(env.stop)
        db = open_db(Path(tmp.name) / 'n.db')
        self.addCleanup(db.close)
        api.LIMITS.update(api._limits())
        self.tx = {'telegram': FakeTransport(), 'email': MailBox(), 'zalo': FakeTransport()}
        self.n = server.NOTIFIER = attach(fake_manager(), server.CONFIG, db, start_worker=False, transports=self.tx)
        self.http = server.Server(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=self.http.serve_forever, args=(0.05,), daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        quiet = mock.patch.object(server.Handler, 'log_message', lambda *a: None)
        quiet.start()
        self.addCleanup(quiet.stop)

    def page(self, width=1440):
        ctx = BROWSER.new_context(viewport={'width': width, 'height': 900}, reduced_motion='reduce', locale='en-US')
        self.addCleanup(ctx.close)
        p = ctx.new_page()
        p.errs = []
        p.on('pageerror', lambda e: p.errs.append(str(e)))
        p.on('dialog', lambda d: d.accept())
        p.goto(f'http://127.0.0.1:{self.http.server_address[1]}/', wait_until='domcontentloaded')
        p.wait_for_function('window.MSASNotifyPanel&&window.MSASStudio')
        p.click('#openSettings')
        p.click('#openNotify')
        p.wait_for_selector('#notifyDialog[open] .set-note')
        return p

    def test_owner_flow_in_the_page(self):
        p = self.page()
        self.assertFalse(p.evaluate("document.getElementById('settingsDialog').open"))
        p.wait_for_selector('[data-channel=zalo][data-state=stReady]')
        p.click('#link_zalo')
        code = p.inner_text('#notifyCode')
        self.assertRegex(code, r'^/start [A-Z2-9]{8}$')
        self.n.bots['zalo'].handle_update({'message': {'chat': {'id': 'zalo-chat-777'}, 'text': code.split()[1]}})
        p.wait_for_selector('.nt-dest', timeout=8000)                        # noticed by itself
        self.assertIn('***777', p.inner_text('.nt-dest legend'))
        self.assertEqual(p.locator('#notifyCode').count(), 0)

        p.fill('#notifyAddress', 'reader@example.com')
        p.click('#link_email')
        p.wait_for_selector('#notifyMailCode')
        p.fill('#notifyMailCode', self.tx['email'].calls[0]['text'].split('code: ')[1][:8])
        p.wait_for_timeout(4500)                                             # a refresh does not throw away what was typed
        self.assertEqual(len(p.input_value('#notifyMailCode')), 8)
        p.click('#confirm_email')
        p.wait_for_function("document.querySelectorAll('.nt-dest').length===2")

        mail = p.locator('.nt-dest', has_text='r***@example.com')
        mail.locator('input[value=cisd_wick]').check()
        mail.locator('textarea').fill('binance ETHUSDT')
        mail.get_by_role('button', name='Save').click()
        self.assertIn('Line 1', p.inner_text('#notifyMsg'))
        mail.locator('textarea').fill('binance ethusdt h1')
        mail.locator('select').select_option('vi')
        mail.get_by_role('button', name='Save').click()
        p.wait_for_function("document.getElementById('notifyMsg').textContent==='Saved.'")
        rules = self.n.destinations.get('email:reader@example.com')['rules']
        self.assertEqual((rules['kinds'], rules['language'], rules['watchlist']),
                         (['mss_reversal', 'cisd_wick'], 'vi', [{'provider': 'binance', 'symbol': 'ETHUSDT', 'timeframe': 'H1'}]))

        mail.get_by_role('button', name='Send test').click()
        p.wait_for_function("document.getElementById('notifyMsg').textContent.startsWith('Test sent')")
        self.assertIn('Tin thử', self.tx['email'].calls[-1]['text'])
        mail.get_by_role('button', name='Pause').click()
        p.wait_for_function("[...document.querySelectorAll('.nt-dest legend')].some(e=>e.textContent.includes('Paused'))")
        p.locator('.nt-dest', has_text='***777').get_by_role('button', name='Unlink').click()
        p.wait_for_function("document.querySelectorAll('.nt-dest').length===1")

        p.evaluate("(()=>{const s=document.getElementById('languageSelect');s.value='vi';s.dispatchEvent(new Event('change',{bubbles:true}));})()")
        p.wait_for_function("document.querySelector('#notifyTitle').textContent==='Thông báo'")
        self.assertIn('Tạm dừng', p.inner_text('.nt-dest legend'))
        html = p.content()
        for s in (*SECRETS, 'reader@example.com'):
            self.assertNotIn(s, html)
        self.assertEqual(p.errs, [])

    def test_hold_is_shown_and_small_screen_fits(self):
        self.n.channels['telegram'].hold(self.n.clock(), TransportError('hold', '401 <b>Unauthorized</b>', reason='auth'), 2000)
        p = self.page(width=390)
        p.wait_for_selector('[data-channel=telegram][data-state=stHeld]')
        self.assertIn('refused', p.inner_text('[data-channel=telegram]'))
        self.assertEqual(p.locator('[data-channel=telegram] b').count(), 0)  # server text is text
        self.assertTrue(p.evaluate("(()=>{const b=document.querySelector('#notifyDialog .set-body');return b.scrollWidth<=b.clientWidth;})()"))

    def test_explains_why_alerts_do_not_run(self):
        self.server.NOTIFIER = None
        self.server.CONFIG = {**self.server.CONFIG, 'notifications': {'enabled': False}}
        p = self.page()
        p.wait_for_function("document.querySelector('#notifyDialog').textContent.includes('Alerts are switched off')")
        self.server.DESKTOP_ENGINE = object()
        p.click('#notifyRefresh')
        p.wait_for_function("document.querySelector('#notifyDialog').textContent.includes('server version')")
        self.assertEqual(p.locator('#notifyDialog input').count(), 0)

    def test_offline_build(self):
        sys.path.insert(0, str(ROOT / 'scripts'))
        import build_standalone
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / 'offline.html'
            f.write_text(build_standalone.build(), encoding='utf-8')
            ctx = BROWSER.new_context()
            p = ctx.new_page()
            asked = []
            p.on('request', lambda r: asked.append(r.url) if '/api/' in r.url else None)
            p.goto(f.as_uri())
            p.wait_for_function('window.MSASNotifyPanel&&window.MSASStudio')
            p.evaluate("MSASNotifyPanel.open()")
            p.wait_for_function("document.querySelector('#notifyDialog').textContent.includes('offline version')")
            self.assertEqual(asked, [])
            ctx.close()


if __name__ == '__main__':
    unittest.main()
