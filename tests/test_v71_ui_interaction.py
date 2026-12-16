"""G6 I21: chart zoom / pan / follow-live / stable candle slots, with REAL wheel, mouse, touch (CDP) and keyboard events
in Chromium, at a desktop and a narrow viewport, on 500 and 5,000 candle histories. Frame cost and input latency are
measured and bounded (input -> end of the frame that draws it <= 100 ms p95; draw p95 well under one 60 FPS frame).

Run: python -m unittest tests.test_v71_ui_interaction   (skips when Playwright/Chromium are missing)
"""
import statistics
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests')]
import v71_ui_harness as H  # noqa: E402

PW = BROWSER = SERVER = None
IDS = {}
STATS = {}          # printed at tearDownModule: frame / latency table


def setUpModule():
    global PW, BROWSER, SERVER
    PW, BROWSER = H.require_browser()
    SERVER = H.Server().__enter__()
    for n in (500, 5000):
        IDS[n] = H.import_dataset(SERVER.base, n)


def tearDownModule():
    if STATS:
        print('\nI21 interaction / frame table (Chromium headless, software raster):')
        print('%-34s %7s %9s %9s %9s %9s' % ('case', 'frames', 'draw p50', 'draw p95', 'draw max', 'input p95'))
        for k, v in STATS.items():
            print('%-34s %7d %8.2fms %8.2fms %8.2fms %8s' % (k, v['n'], v['p50'], v['p95'], v['max'],
                                                           '%.1fms' % v['lat95'] if v['lat95'] is not None else '-'))
    if SERVER:
        SERVER.__exit__()
    if BROWSER:
        BROWSER.close()
    if PW:
        PW.stop()


def vp(page):
    return page.evaluate('MSASStudio.viewport()')


def rows_outside_scale(page):
    """Visible candles whose high/low fall outside the price scale (the symptom of a stale price scale)."""
    return page.evaluate("""()=>{const s=MSASStudio.snapshot(),v=MSASStudio.viewport();let bad=0;
      for(let i=v.first;i<v.first+v.count&&i<=v.current;i++){if(s.candles[i].low<v.min||s.candles[i].high>v.max)bad++;}return bad;}""")


class Touch:
    def __init__(self, ctx, page):
        self.cdp = ctx.new_cdp_session(page)

    def send(self, kind, pts):
        self.cdp.send('Input.dispatchTouchEvent', {'type': kind, 'touchPoints': [{'x': x, 'y': y, 'id': i} for i, (x, y) in enumerate(pts)]})


class Base(unittest.TestCase):
    W, H = 1440, 900
    touch = False

    def setUp(self):
        self.ctx, self.page = H.open_page(BROWSER, SERVER.base, self.W, self.H, touch=self.touch)
        self.addCleanup(self.ctx.close)
        H.load_dataset(self.page, IDS[500], 499)
        box = self.page.locator('#chart').bounding_box()
        self.cx, self.cy = box['x'] + box['width'] * .5, box['y'] + box['height'] * .5
        self.box = box

    def tearDown(self):
        self.assertEqual(self.page.errs, [], 'console / page errors')


class TestViewport(Base):
    def test_initial_viewport_is_40_slots_and_width_is_stable(self):
        page = self.page
        # the bundled sample opens with 40 slots; a 500-candle replay uses the same slot width at the same zoom
        v = vp(page)
        self.assertEqual(v['count'], 40)
        self.assertIsNone(v['viewRight'])
        step = v['step']
        for target in (480, 120, 499, 40):
            page.evaluate("i=>{const s=document.getElementById('scrubber');s.value=String(i);s.dispatchEvent(new Event('input',{bubbles:true}));}", target)
            page.wait_for_function('i=>MSASStudio.snapshot().current===i', arg=target)
            page.wait_for_timeout(120)
            self.assertAlmostEqual(vp(page)['step'], step, places=6, msg='slot width changed while stepping')
        H.load_dataset(page, 'btcusd-sample')
        self.assertEqual(vp(page)['count'], 40)
        self.assertAlmostEqual(vp(page)['step'], step, places=6, msg='slot width differs between datasets at the same zoom')

    def test_wheel_zoom_is_proportional_and_clamped(self):
        page = self.page
        page.mouse.move(self.cx, self.cy)
        counts = [vp(page)['count']]
        for _ in range(3):
            page.mouse.wheel(0, -100)
            page.wait_for_timeout(60)
            counts.append(vp(page)['count'])
        self.assertTrue(all(b < a for a, b in zip(counts, counts[1:])), f'zoom in must shrink the window: {counts}')
        before = vp(page)['count']
        for _ in range(5):               # five trackpad-sized ticks must not behave like five mouse notches
            page.mouse.wheel(0, -4)
        page.wait_for_timeout(80)
        self.assertGreaterEqual(vp(page)['count'], before - 2, 'tiny wheel deltas zoomed like full notches')
        for _ in range(40):
            page.mouse.wheel(0, 400)
        page.wait_for_timeout(100)
        self.assertEqual(vp(page)['count'], 200, 'zoom-out clamp')
        for _ in range(80):
            page.mouse.wheel(0, -400)
        page.wait_for_timeout(100)
        self.assertEqual(vp(page)['count'], 8, 'zoom-in clamp')

    def test_zoom_anchors_at_cursor_when_reading_history(self):
        page = self.page
        page.mouse.move(self.cx, self.cy)
        page.mouse.down()
        page.mouse.move(self.cx + 600, self.cy, steps=12)      # pan back ~ half a screen
        page.mouse.up()
        page.wait_for_timeout(100)
        v = vp(page)
        self.assertIsNotNone(v['viewRight'])
        x = self.box['x'] + v['left'] + v['innerW'] * .25
        idx = lambda: page.evaluate('(x)=>{const v=MSASStudio.viewport(),r=document.getElementById("chart").getBoundingClientRect();return v.first+(x-r.left-v.left)/v.step-.5}', x)
        before = idx()
        page.mouse.move(x, self.cy)
        page.mouse.wheel(0, -100)
        page.wait_for_timeout(100)
        self.assertLess(abs(idx() - before), 1.01, 'candle under the cursor moved while zooming in history')

    def test_price_scale_follows_the_visible_window(self):
        page = self.page
        for _ in range(8):                                    # pan far into history
            page.mouse.move(self.cx - 300, self.cy)
            page.mouse.down()
            page.mouse.move(self.cx + 300, self.cy, steps=6)
            page.mouse.up()
        page.wait_for_timeout(150)
        self.assertGreater(vp(page)['current'] - vp(page)['viewRight'], 150)
        self.assertEqual(rows_outside_scale(page), 0, 'candles drawn outside the price scale after panning')
        for _ in range(8):
            page.mouse.wheel(0, 300)                           # and zoomed out
        page.wait_for_timeout(100)
        self.assertEqual(rows_outside_scale(page), 0, 'candles drawn outside the price scale after zooming out')

    def test_pan_keeps_the_view_while_replay_advances_and_follow_button_returns(self):
        page = self.page
        page.evaluate("()=>{const s=document.getElementById('scrubber');s.value='300';s.dispatchEvent(new Event('input',{bubbles:true}));}")
        page.wait_for_function('MSASStudio.snapshot().current===300')
        self.assertTrue(page.locator('#followLive').is_hidden(), 'follow button must be hidden while at the latest candle')
        page.mouse.move(self.cx, self.cy)
        page.mouse.down()
        page.mouse.move(self.cx + 400, self.cy, steps=10)
        page.mouse.up()
        page.wait_for_timeout(100)
        v0 = vp(page)
        self.assertIsNotNone(v0['viewRight'])
        self.assertTrue(page.locator('#followLive').is_visible(), 'follow button missing while away from the newest candle')
        for _ in range(3):
            page.click('#next')
        page.wait_for_function('MSASStudio.snapshot().current===303')
        v1 = vp(page)
        self.assertEqual((v1['first'], v1['viewRight']), (v0['first'], v0['viewRight']), 'viewport jumped while the user reads history')
        page.click('#followLive')
        page.wait_for_timeout(100)
        v2 = vp(page)
        self.assertIsNone(v2['viewRight'])
        self.assertEqual(v2['first'] + v2['count'] - 1, 303)
        self.assertTrue(page.locator('#followLive').is_hidden())

    def test_keyboard_zoom_and_end(self):
        page = self.page
        page.focus('#chart')
        self.assertEqual(page.evaluate('document.activeElement.id'), 'chart', 'chart must be keyboard focusable')
        before = vp(page)['count']
        page.keyboard.press('+')
        page.wait_for_timeout(60)
        self.assertLess(vp(page)['count'], before)
        page.keyboard.press('-')
        page.keyboard.press('-')
        page.wait_for_timeout(60)
        self.assertGreater(vp(page)['count'], before)
        page.keyboard.press('ArrowLeft')
        page.wait_for_function('MSASStudio.snapshot().current===498')
        page.keyboard.press('End')
        page.wait_for_timeout(60)
        self.assertIsNone(vp(page)['viewRight'])

    def test_drawing_stays_attached_through_zoom_pan_and_reload(self):
        page = self.page
        page.evaluate("MSASSettings.set('drawTools',true)")   # the toolbar is opt-in in the compact default
        page.click('[data-tool="trend"]')
        v = vp(page)
        x0, x1 = self.box['x'] + v['left'] + v['innerW'] * .55, self.box['x'] + v['left'] + v['innerW'] * .80
        page.mouse.move(x0, self.cy)
        page.mouse.down()
        page.mouse.move(x1, self.cy - 60, steps=8)
        page.mouse.up()
        page.wait_for_function('MSASDraw.state().count===1')
        item = page.evaluate('MSASDraw.state().items[0].pts[0]')
        px = lambda: page.evaluate('(pt)=>MSASDraw.toCanvas(pt)', item)
        a = px()
        page.mouse.move(x0 - 100, self.cy)
        page.mouse.wheel(0, 200)
        page.wait_for_timeout(100)
        b = px()
        self.assertNotEqual(round(a['x']), round(b['x']), 'drawing did not follow the zoom')
        self.assertEqual(page.evaluate('MSASDraw.state().count'), 1)
        page.reload(wait_until='networkidle')
        page.wait_for_function('window.MSASDraw')
        H.load_dataset(page, IDS[500], 499)
        self.assertEqual(page.evaluate('MSASDraw.state().count'), 1, 'drawing lost after reload')

    def test_source_switch_resets_pan_and_keeps_zoom(self):
        page = self.page
        page.mouse.move(self.cx, self.cy)
        page.mouse.wheel(0, -200)
        page.mouse.down()
        page.mouse.move(self.cx + 300, self.cy, steps=8)
        page.mouse.up()
        zoom = vp(page)['count']
        self.assertIsNotNone(vp(page)['viewRight'])
        H.load_dataset(page, IDS[5000], 4999)
        v = vp(page)
        self.assertIsNone(v['viewRight'])
        self.assertEqual(v['count'], zoom, 'zoom level lost on source switch')


class TestNarrow(Base):
    W, H = 390, 844
    touch = True

    def test_touch_pan_pinch_and_follow(self):
        page = self.page
        touch = Touch(self.ctx, page)
        cx, cy = self.cx, self.cy
        v0 = vp(page)
        self.assertEqual(v0['count'], 40)
        touch.send('touchStart', [(cx, cy)])
        for k in range(1, 9):
            touch.send('touchMove', [(cx + k * 15, cy)])
        touch.send('touchEnd', [])
        page.wait_for_timeout(120)
        v1 = vp(page)
        self.assertIsNotNone(v1['viewRight'], 'one-finger drag did not pan')
        self.assertLess(v1['viewRight'], v0['current'])
        self.assertTrue(page.locator('#followLive').is_visible())
        c0 = v1['count']
        touch.send('touchStart', [(cx - 50, cy), (cx + 50, cy)])
        for k in range(1, 9):
            touch.send('touchMove', [(cx - 50 - k * 6, cy), (cx + 50 + k * 6, cy)])
        touch.send('touchEnd', [])
        page.wait_for_timeout(120)
        self.assertLess(vp(page)['count'], c0, 'pinch-out must zoom in')
        c1 = vp(page)['count']
        touch.send('touchStart', [(cx - 100, cy), (cx + 100, cy)])
        for k in range(1, 9):
            touch.send('touchMove', [(cx - 100 + k * 8, cy), (cx + 100 - k * 8, cy)])
        touch.send('touchEnd', [])
        page.wait_for_timeout(120)
        self.assertGreater(vp(page)['count'], c1, 'pinch-in must zoom out')
        page.click('#followLive')
        page.wait_for_timeout(80)
        self.assertIsNone(vp(page)['viewRight'])
        self.assertEqual(page.evaluate('document.documentElement.scrollWidth'), 390, 'horizontal page scroll at 390 px')

    def test_narrow_mouse_wheel_and_scale(self):
        page = self.page
        page.mouse.move(self.cx, self.cy)
        page.mouse.wheel(0, -100)
        page.wait_for_timeout(80)
        self.assertLess(vp(page)['count'], 40)
        self.assertEqual(rows_outside_scale(page), 0)


class TestFrameCost(unittest.TestCase):
    """Draw cost per frame and input->frame latency while zooming, panning and stepping a long history."""

    def _run(self, n, w, h):
        ctx, page = H.open_page(BROWSER, SERVER.base, w, h)
        self.addCleanup(ctx.close)
        H.load_dataset(page, IDS[n], n - 1)
        box = page.locator('#chart').bounding_box()
        cx, cy = box['x'] + box['width'] * .5, box['y'] + box['height'] * .5
        page.evaluate('MSASStudio.perf(true)')
        page.evaluate("""()=>{window.__raf=[];let last=0;window.__rafOn=true;(function f(t){if(last)window.__raf.push(t-last);last=t;if(window.__rafOn)requestAnimationFrame(f);})(performance.now())}""")
        for _ in range(3):                      # zoom in and out
            page.mouse.move(cx, cy)
            for d in (-100, -100, 100, 100, 100, -100):
                page.mouse.wheel(0, d)
                page.wait_for_timeout(18)
        for _ in range(4):                      # drag pan back and forth
            page.mouse.move(cx, cy)
            page.mouse.down()
            for k in range(1, 31):
                page.mouse.move(cx + k * 14, cy)
            for k in range(30, 0, -1):
                page.mouse.move(cx + k * 14, cy)
            page.mouse.up()
        page.wait_for_timeout(150)
        perf = page.evaluate('MSASStudio.perf(true)')
        raf = page.evaluate('()=>{window.__rafOn=false;return window.__raf}')
        draws = [p['draw'] for p in perf]
        lat = [p['lat'] for p in perf if p['lat'] is not None]
        self.assertGreater(len(draws), 20, 'too few frames were drawn to measure')
        key = f'{n} candles {w}x{h}'
        STATS[key] = {'n': len(draws), 'p50': H.pct(draws, .5), 'p95': H.pct(draws, .95), 'max': max(draws), 'lat95': H.pct(lat, .95)}
        STATS[key + ' rAF interval'] = {'n': len(raf), 'p50': H.pct(raf, .5), 'p95': H.pct(raf, .95), 'max': max(raf), 'lat95': None}
        self.assertLessEqual(H.pct(lat, .95), 100, f'input response p95 over 100 ms ({n} candles)')
        self.assertLessEqual(H.pct(draws, .95), 16.7, f'draw p95 does not fit a 60 FPS frame ({n} candles)')
        self.assertEqual(page.errs, [])

    def test_500_candles_desktop(self):
        self._run(500, 1440, 900)

    def test_5000_candles_desktop(self):
        self._run(5000, 1440, 900)

    def test_5000_candles_narrow(self):
        self._run(5000, 390, 844)


if __name__ == '__main__':
    unittest.main()
