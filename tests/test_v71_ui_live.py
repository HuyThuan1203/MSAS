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

    def __init__(self, count=60, root=None, down=False, **rt):
        import server
        from test_live_gateway import FakeExchange, M1, T0, manager
        self.server, self.M1, self.T0 = server, M1, T0
        self.tmp = None if root else tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = root or self.tmp.name
        self.fx = FakeExchange()
        for i in range(count):
            self.add(i)
        if down:                                   # the venue is unreachable while the app starts
            self.fx.down = {'api.binance.com': 0}
        self.prev = server.LIVE
        server.LIVE = manager(self.root, self.fx, **rt)
        self.manager = server.LIVE
        self.series = server.LIVE.subscribe('binance', 'BTCUSDT', 'M1')
        self.n = count
        self.close_to(count)
        self.http = server.Server(('127.0.0.1', 0), server.Handler)   # the product's class: a plain one refuses connections of a page load (backlog 5)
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
        if self.tmp:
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


BADGE = """(()=>{const b=document.getElementById('feedState'),p=document.getElementById('liveStatus'),n=document.getElementById('liveNotice');
  return {hidden:b.hidden,status:b.dataset.status,label:b.querySelector('b').textContent,age:b.querySelector('em').textContent,
   cont:b.querySelector('u').textContent,title:b.title,pill:p?p.textContent:'',pillStatus:p?p.dataset.status:'',
   mode:document.getElementById('modeBadge').textContent,notice:n.hidden?'':n.textContent,noticeKind:n.dataset.kind,
   cached:b.dataset.cached,continuity:b.dataset.continuity};})()"""


class TestBadge(unittest.TestCase):
    """The badge against the real gateway: states come from /api/live/status, SSE feed.status and the snapshot flags."""

    def setUp(self):
        self.live = Live(60)
        self.addCleanup(self.live.stop)
        self.open()

    def open(self, live=None, locale='en-US'):
        live = live or self.live
        ctx, self.page = open_live(BROWSER, live.base, locale=locale)
        self.addCleanup(ctx.close)

    def tearDown(self):
        self.assertEqual(self.page.errs, [], 'console / page errors')

    def badge(self):
        return self.page.evaluate(BADGE)

    def wait_state(self, state, timeout=20000):
        self.page.wait_for_function("s=>document.getElementById('feedState').dataset.status===s&&!document.getElementById('feedState').hidden", arg=state, timeout=timeout)
        return self.badge()

    def never_live(self, b):
        self.assertNotIn('LIVE', b['label'].split(), b)
        self.assertNotEqual(b['status'], 'live')
        self.assertNotIn('LIVE', b['pill'].split(), b)
        self.assertNotIn('LIVE', b['mode'].split(' · ')[-1].split(), b)

    def test_live_then_delayed_then_live_with_age_and_transport(self):
        self.live.series.step()
        b = self.wait_state('live')
        self.assertEqual(b['label'], 'LIVE')
        self.assertRegex(b['age'], r'^\d\.\d s · REST$', 'source age and transport are shown as their own fact')
        self.assertEqual((b['cont'], b['continuity'], b['cached']), ('', 'continuous', '0'))
        self.assertEqual(b['pill'], 'LIVE')
        self.assertIn('LIVE', b['mode'])
        self.assertIn('Structure: continuous', b['title'])
        # nothing arrives for more than 5 s: the page itself must stop saying LIVE (REAL clock, no injected state)
        b = self.wait_state('delayed', 20000)
        self.assertEqual(b['label'], 'DELAYED')
        self.never_live(b)
        self.live.series.step()
        self.assertEqual(self.wait_state('live')['label'], 'LIVE')

    def test_hung_status_endpoint_never_leaves_the_badge_on_live(self):
        # G10 finding: the server stops answering (hang, not an error). The last good poll said "0.0 s old" and the
        # old code kept showing it for ever. Age must keep running on the client and the poll must time out.
        self.live.series.step()
        self.wait_state('live')
        self.page.route('**/api/live/status*', lambda route: None)     # request stays pending, never answered
        self.page.wait_for_function("document.getElementById('feedState').dataset.status!=='live'", timeout=9000)
        b = self.badge()
        self.never_live(b)
        self.assertIn(b['status'], ('delayed', 'stale', 'unverified'), b)

    def test_gap_while_repairing_is_never_live(self):
        self.live.series.step()
        self.wait_state('live')
        n = self.live.n
        self.live.add(n + 1)                 # candle n never arrives: a hole next to the live edge
        self.live.fx.now = self.live.T0 + (n + 2) * self.live.M1 + 1
        self.live.series.step()
        self.page.wait_for_function("document.body.classList.contains('live-gap')")
        b = self.wait_state('gap')
        self.assertEqual(b['label'], 'GAP')
        self.never_live(b)
        self.assertEqual(b['noticeKind'], 'repair')
        self.assertRegex(b['notice'], r'gap\(s\) in the history')

    def test_reconnecting_then_recovered(self):
        self.live.series.step()
        self.wait_state('live')
        self.live.fx.down = {'api.binance.com': 0}
        for _ in range(2):                   # the first failure of a current live series is a quiet retry
            self.live.series.next_due = 0
            self.live.series.step()
        b = self.wait_state('reconnecting')
        self.assertEqual(b['label'], 'RECONNECTING')
        self.never_live(b)
        self.live.fx.down = {}
        self.live.series.next_due = 0
        self.live.series.step()
        self.assertEqual(self.wait_state('live')['label'], 'LIVE')

    def test_stale_status_from_the_gateway(self):
        self.live.series.step()
        self.wait_state('live')
        self.live.series._set_status('stale', 'Waiting for a finalized provider candle')
        b = self.wait_state('stale')
        self.assertEqual(b['label'], 'STALE')
        self.never_live(b)
        self.assertIn('Waiting for a finalized provider candle', b['title'])

    def test_permanent_hole_is_structurally_uncertain_and_never_live(self):
        self.live.series.step()
        self.wait_state('live')
        n = self.live.n
        self.live.add(n + 1)                 # the venue never has candle n
        self.live.fx.now = self.live.T0 + (n + 2) * self.live.M1 + 1
        for _ in range(self.live.series.GAP_ANSWERS):
            self.live.series._repair_due = 0
            self.live.series.step()
        self.page.wait_for_function("!document.body.classList.contains('live-gap')&&MSASStudio.viewport().head>=%d" % (self.page.evaluate('MSASStudio.viewport().head') + 1))
        b = self.wait_state('uncertain')
        self.assertEqual(b['label'], 'UNCERTAIN')
        self.never_live(b)
        # three facts, three places: state, source age + transport, continuity (and the notice says what is missing)
        self.assertRegex(b['age'], r'^\d\.\d s · REST$')
        self.assertEqual(b['cont'], '1 gap(s)')
        self.assertEqual(b['continuity'], 'uncertain')
        self.assertIn('Feed: source age', b['title'])
        self.assertIn('Structure: uncertain, 1 unresolved gap(s)', b['title'])
        self.assertIn('gap(s): the exchange returned no candles there', b['notice'])
        self.assertIn('uncertain', b['notice'])
        self.assertEqual(b['pill'], 'UNCERTAIN')

    def test_cached_offline_start_is_labelled_cached_in_the_real_browser(self):
        self.live.series.step()
        root = self.live.root
        first = self.live
        # restart the whole app on the same store while the venue is unreachable
        first.http.shutdown()
        first.manager.stop()
        first.server.LIVE = first.prev
        second = Live(60, root=root, down=True)
        self.addCleanup(second.stop)
        self.open(second)
        b = self.wait_state('cached')
        self.assertEqual(b['label'], 'CACHED')
        self.never_live(b)
        self.assertEqual(b['cached'], '1')
        self.assertIn('cached, not live', b['notice'])
        self.assertEqual(b['pill'], 'CACHED')
        self.assertIn('not live', b['title'])
        # the cached history is drawn, not a blank chart
        self.assertGreaterEqual(self.page.evaluate('MSASStudio.viewport().rows'), 40)
        self.assertGreater(self.page.evaluate("""()=>{const c=document.getElementById('chart'),d=c.getContext('2d').getImageData(0,0,c.width,c.height).data,s=new Set();
          for(let i=0;i<d.length;i+=4*97)s.add(d[i]<<16|d[i+1]<<8|d[i+2]);return s.size;}"""), 5)
        # VI, same facts
        self.page.select_option('#languageSelect', 'vi')
        self.page.wait_for_function("document.documentElement.lang==='vi'")
        b = self.badge()
        self.assertEqual(b['label'], 'BỘ NHỚ ĐỆM')
        self.assertIn('bộ nhớ đệm', b['notice'])
        self.assertEqual(b['pill'], 'BỘ NHỚ ĐỆM')
        # the venue returns: history is rebuilt and the page goes back to a live state (no fabricated candles)
        second.fx.down = {}
        second.add(60)
        second.fx.now = second.T0 + 61 * second.M1 + 1
        second.series.next_due = 0
        second.series.step()
        self.page.wait_for_function("document.getElementById('feedState').dataset.cached==='0'", timeout=20000)
        self.assertNotEqual(self.badge()['status'], 'cached')

    def test_vi_labels_for_real_states(self):
        self.live.series.step()
        self.wait_state('live')
        self.page.select_option('#languageSelect', 'vi')
        self.page.wait_for_function("document.documentElement.lang==='vi'")
        self.assertEqual(self.badge()['label'], 'TRỰC TIẾP')
        self.live.series._set_status('stale', 'x')
        self.assertEqual(self.wait_state('stale')['label'], 'CHẬM')
        self.live.series._set_status('reconnecting', 'x')
        self.assertEqual(self.wait_state('reconnecting')['label'], 'ĐANG KẾT NỐI LẠI')
        self.page.select_option('#languageSelect', 'en')


if __name__ == '__main__':
    unittest.main()
