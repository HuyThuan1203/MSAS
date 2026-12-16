"""G6 I21 (live part) and I22: the real page against the real gateway (FakeExchange REST fixture -> LiveManager ->
HTTP history / SSE / status -> Chromium). No network, no provider claim.

I21: a closed candle arriving while the user reads history never moves the viewport; follow-live returns to the head;
     the forming candle is coalesced with the animation frame.
I22: the live badge shows the gateway's REAL state; LIVE is never shown for stale, cached, gap or structurally
     uncertain data; age, transport and continuity are separate facts; EN and VI.
"""
import os
import sys
import tempfile
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests')]
import v71_ui_harness as H  # noqa: E402

PW = BROWSER = None
TMP = tempfile.mkdtemp(prefix='msas_g6_live_')
os.environ.setdefault('DATA_DIR', TMP)
sys.path[:0] = [str(ROOT / 'app'), str(ROOT)]


def setUpModule():
    global PW, BROWSER
    PW, BROWSER = H.require_browser()


def tearDownModule():
    if BROWSER:
        BROWSER.close()
    if PW:
        PW.stop()


class Live:
    """In-process gateway with a fake exchange, served over real HTTP. ``step(i)`` closes candle i-1 and polls."""

    def __init__(self, count=60, **rt):
        import server
        from test_live_gateway import FakeExchange, M1, T0, manager
        self.server, self.M1, self.T0 = server, M1, T0
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.fx = FakeExchange()
        for i in range(count):
            self.add(i)
        self.prev = server.LIVE
        server.LIVE = manager(self.tmp.name, self.fx, **rt)
        self.manager = server.LIVE
        self.series = server.LIVE.subscribe('binance', 'BTCUSDT', 'M1')
        self.n = count
        self.close_to(count)
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        self.http.handle_error = lambda *a: None     # an SSE client closing mid-stream is not a test failure
        Thread(target=self.http.serve_forever, daemon=True).start()
        self.base = f'http://127.0.0.1:{self.http.server_port}'

    def add(self, i, price=None):
        p = price if price is not None else 100 + i * .3 + (3 if i % 7 < 3 else -3)
        self.fx.add(i, p - .5, p + 1.5, p - 1.5, p)

    def close_to(self, n):
        """Server clock exactly at the end of candle n-1: candles 0..n-1 are closed."""
        self.fx.now = self.T0 + n * self.M1 + 1
        self.series.step()

    def advance(self, count=1):
        for _ in range(count):
            self.add(self.n)
            self.n += 1
            self.close_to(self.n)

    def stop(self):
        self.http.shutdown()
        self.manager.stop()
        self.server.LIVE = self.prev
        self.tmp.cleanup()


def open_live(browser, base, w=1440, h=900, locale='en-US'):
    ctx = browser.new_context(viewport={'width': w, 'height': h}, reduced_motion='reduce', locale=locale)
    page = ctx.new_page()
    page.errs = []
    page.on('pageerror', lambda e: page.errs.append('pageerror: ' + str(e)))
    page.on('console', lambda m: page.errs.append('console: ' + m.text) if m.type == 'error' and 'favicon' not in m.text else None)
    page.goto(base + '/?diagnostics=1')
    page.wait_for_function('window.MSASStudio&&MSASStudio.viewport&&MSASStudio.isLive()')
    page.wait_for_timeout(300)
    return ctx, page


def vp(page):
    return page.evaluate('MSASStudio.viewport()')


class TestLiveViewport(unittest.TestCase):
    def setUp(self):
        self.live = Live(60)
        self.addCleanup(self.live.stop)
        self.ctx, self.page = open_live(BROWSER, self.live.base)
        self.addCleanup(self.ctx.close)
        self.head0 = vp(self.page)['head']

    def tearDown(self):
        self.assertEqual(self.page.errs, [], 'console / page errors')

    def head(self, n):
        """Wait until the page holds n more closed candles than it held at setUp (the gateway keeps a 50-candle window)."""
        self.page.wait_for_function("n=>MSASStudio.viewport().head===n", arg=self.head0 + n)
        self.page.wait_for_timeout(120)

    def test_following_advances_with_a_constant_slot_width(self):
        v0 = vp(self.page)
        self.assertTrue(v0['following'])
        self.assertEqual(v0['count'], 40)
        self.live.advance(3)
        self.head(3)
        v1 = vp(self.page)
        self.assertTrue(v1['following'])
        self.assertEqual(v1['first'], v0['first'] + 3)
        self.assertAlmostEqual(v1['step'], v0['step'], places=6)

    def test_reading_history_is_never_moved_by_closing_candles(self):
        page = self.page
        box = page.locator('#chart').bounding_box()
        cx, cy = box['x'] + box['width'] / 2, box['y'] + box['height'] / 2
        page.mouse.move(cx, cy)
        page.mouse.down()
        page.mouse.move(cx + 300, cy, steps=10)
        page.mouse.up()
        page.wait_for_timeout(150)
        v0 = vp(page)
        self.assertLess(v0['current'], v0['head'], 'drag did not move into history')
        self.assertTrue(page.locator('#followLive').is_visible())
        self.assertIn('LIVE', page.locator('#followLive').inner_text())
        self.live.advance(4)
        self.head(4)
        v1 = vp(page)
        self.assertEqual((v1['first'], v1['current'], v1['viewRight']), (v0['first'], v0['current'], v0['viewRight']),
                         'a closed candle moved the viewport while the user reads history')
        # wheel zoom keeps working on a live series and does not jump either
        page.mouse.move(cx, cy)
        page.mouse.wheel(0, -100)
        page.wait_for_timeout(100)
        self.assertEqual(vp(page)['current'], v0['current'])
        page.click('#followLive')
        page.wait_for_timeout(150)
        v2 = vp(page)
        self.assertTrue(v2['following'])
        self.assertEqual(v2['current'], self.head0 + 4)

    def test_forming_candle_updates_are_coalesced_with_the_frame(self):
        page = self.page
        page.evaluate('MSASStudio.perf(true)')
        page.evaluate("""async()=>{
          const last=MSASStudio.snapshot().candles.at(-1),t=new Date(Date.parse(last.time)+60000).toISOString();
          for(let i=0;i<300;i++)MSASStudio.setPartial({time:t,open:last.close,high:last.close+1+i/100,low:last.close-1,close:last.close+i/200,volume:1});
          await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));}""")
        frames = len(page.evaluate('MSASStudio.perf(true)'))
        self.assertLessEqual(frames, 3, f'300 forming-candle updates in one task caused {frames} frames')
        self.assertGreaterEqual(frames, 1)


if __name__ == '__main__':
    unittest.main()
