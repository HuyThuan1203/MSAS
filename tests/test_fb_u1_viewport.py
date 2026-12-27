"""Lane U1 / UI-03 (acceptance T21-T26): vertical pan / price viewport, with REAL mouse, wheel, keyboard and touch events in Chromium.

Root causes found by G0 (studio.js before this change): rangeFor() recomputed the price domain every frame (no Y state at all); a
pure vertical drag left dragMoved false so the click handler moved the replay cursor (39 -> 32; in live it kicked to REPLAY);
dragging the price axis did nothing; Auto Scale and Go to Live were the same function (returnLive).

Contract tested here:
  * default = automatic price scale (unchanged behaviour); a drag in the plot pans X and Y together, a drag on the price axis
    scales the price range; none of them ever moves the replay cursor
  * manual Y survives live ticks, closed bars, overlay re-render and resize inside one data context and is reset on a context
    switch (decision D09); no notice on the chart, the Auto Scale button shows the state (Feedback 5, F1)
  * Auto Scale / R / double-click on the axis reset Y only; Go to Live / End restore the time window only
  * a left click or double-click in the plot does nothing (Feedback 5, F2)
  * releasing outside the canvas, pointercancel, fast drags leave no stuck state; wheel zoom, crosshair and touch keep working

Run: python -m unittest tests.test_fb_u1_viewport   (skips when Playwright/Chromium are missing)
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests')]
import fb_u1_support as U  # noqa: E402
import test_v71_ui_live as L  # noqa: E402  (Live gateway fixture; its own module setUp is not run here)

H = U.H
PW = BROWSER = SERVER = None
IDS = {}


def setUpModule():
    global PW, BROWSER, SERVER
    PW, BROWSER = H.require_browser()
    SERVER = H.Server().__enter__()
    IDS['a'] = H.import_dataset(SERVER.base, 500)
    IDS['b'] = H.import_dataset(SERVER.base, 5000)


def tearDownModule():
    if SERVER:
        SERVER.__exit__()
    if BROWSER:
        BROWSER.close()
    if PW:
        PW.stop()


def rng(v):
    return v['max'] - v['min']


class Touch:
    def __init__(self, ctx, page):
        self.cdp = ctx.new_cdp_session(page)

    def send(self, kind, pts):
        self.cdp.send('Input.dispatchTouchEvent', {'type': kind, 'touchPoints': [{'x': x, 'y': y, 'id': i} for i, (x, y) in enumerate(pts)]})


class Base(unittest.TestCase):
    """Replay on a 500-candle history, cursor at the newest candle, 40 slots."""

    def setUp(self):
        self.ctx, self.page = U.open_page(BROWSER, SERVER.base)
        self.addCleanup(self.ctx.close)
        H.load_dataset(self.page, IDS['a'], 499)
        U.park(self.page)
        self.cx, self.cy = U.plot_center(self.page)

    def tearDown(self):
        self.assertEqual(self.page.errs, [], 'console / page errors')

    def vp(self):
        return U.vp(self.page)

    def drag_sampled(self, dx, dy, x=None, y=None, steps=20):
        """Real drag from (x, y) (default plot centre); returns the viewport at every step while the button is down + after release."""
        x0, y0 = (self.cx if x is None else x), (self.cy if y is None else y)
        page = self.page
        page.mouse.move(x0, y0)
        page.mouse.down()
        during = []
        for i in range(1, steps + 1):
            page.mouse.move(x0 + dx * i / steps, y0 + dy * i / steps)
            page.wait_for_timeout(16)
            during.append(self.vp())
        page.mouse.up()
        page.wait_for_timeout(250)
        return during, self.vp()


class TestVerticalPan(Base):
    def test_t21_vertical_drag_moves_the_price_domain_and_never_the_cursor(self):
        v0 = self.vp()
        self.assertFalse(v0['yManual'], 'default must stay automatic')
        during, v1 = self.drag_sampled(0, 100)
        expect = 100 / v0['innerH'] * rng(v0)
        # dragging down moves the content down: the visible price range moves UP by dy / innerH of the range
        self.assertAlmostEqual(v1['min'] - v0['min'], expect, delta=expect * .02 + 1e-9, msg='Y shift while dragging 100 px down')
        self.assertAlmostEqual(rng(v1), rng(v0), delta=rng(v0) * 1e-6, msg='pure Y pan must not rescale')
        # smooth and monotonic while the button is down (no snap-back, no jitter, no double handler)
        mins = [d['min'] for d in during]
        self.assertTrue(all(b >= a - 1e-9 for a, b in zip(mins, mins[1:])), f'non monotonic Y during the drag: {mins}')
        self.assertGreater(mins[-1] - v0['min'], expect * .95)
        # time domain and replay cursor untouched by a pure Y drag (G0: cursor 39 -> 32)
        for d in during + [v1]:
            self.assertEqual((d['first'], d['count'], d['viewRight'], d['current']), (v0['first'], v0['count'], v0['viewRight'], v0['current']))
        self.assertTrue(v1['yManual'])
        # and it is still there a moment later (not recomputed by the next frame)
        self.page.wait_for_timeout(300)
        self.assertEqual(domain(self.vp()), domain(v1))
        # 100 px up returns to (approximately) where it started
        _, v2 = self.drag_sampled(0, -100)
        self.assertAlmostEqual(v2['min'], v0['min'], delta=rng(v0) * 1e-3)
        self.assertAlmostEqual(v2['max'], v0['max'], delta=rng(v0) * 1e-3)
        self.assertEqual(v2['current'], v0['current'])

    def test_t21_indicator_and_auto_scale_button_reflect_manual_y(self):
        page = self.page
        pressed = lambda: page.get_attribute('#autoScale', 'aria-pressed')
        self.assertEqual(pressed(), 'true')
        self.drag_sampled(0, 60)
        self.assertEqual(pressed(), 'false')
        self.assertEqual(page.locator('#yManual').count(), 0, 'no "Y: Manual" chip (Feedback 5, F1)')
        self.assertNotIn('Y: Manual', page.inner_text('body'))
        page.click('#autoScale')
        page.wait_for_timeout(150)
        self.assertFalse(self.vp()['yManual'])
        self.assertEqual(pressed(), 'true')

    def test_t22_x_only_drag_keeps_manual_y_and_diagonal_moves_both(self):
        v0 = self.vp()
        self.drag_sampled(0, 80)
        vm = self.vp()
        self.assertTrue(vm['yManual'])
        during, vx = self.drag_sampled(100, 0)
        self.assertEqual(domain(vx), domain(vm), 'a pure X drag changed the manual price domain')
        self.assertLess(vx['first'], vm['first'], 'X drag must pan the time window (older candles)')
        self.assertEqual(vx['current'], v0['current'], 'X pan moved the replay cursor')
        for d in during:
            self.assertEqual(domain(d), domain(vm))
        during, vd = self.drag_sampled(100, 100)
        self.assertLess(vd['first'], vx['first'], 'diagonal drag must pan X')
        self.assertGreater(vd['min'], vx['min'], 'diagonal drag must pan Y')
        self.assertEqual(vd['current'], v0['current'])

    def test_t22_auto_mode_x_drag_stays_automatic(self):
        v0 = self.vp()
        _, v1 = self.drag_sampled(120, 0)
        self.assertFalse(v1['yManual'], 'a horizontal drag must not switch the price scale to manual')
        self.assertLess(v1['first'], v0['first'])

    def test_click_without_movement_does_not_seek(self):
        page = self.page
        U.goto_index(page, 300)
        cx, cy = U.plot_center(page)
        v = self.vp()
        x = U.box(page)['x'] + v['left'] + v['step'] * (v['count'] - 5.5)
        page.mouse.click(x, cy)
        page.wait_for_timeout(200)
        self.assertEqual(self.vp(), v, 'a click moved the cursor, the view or the price range')


class TestAutoScaleVsGoLive(Base):
    def pan_back_with_manual_y(self):
        self.drag_sampled(150, 90)
        v = self.vp()
        self.assertTrue(v['yManual'])
        self.assertIsNotNone(v['viewRight'], 'fixture: the time window must be away from the newest candle')
        return v

    def test_t24_auto_scale_resets_y_only(self):
        page = self.page
        v = self.pan_back_with_manual_y()
        page.click('#autoScale')
        page.wait_for_timeout(200)
        a = self.vp()
        self.assertFalse(a['yManual'])
        self.assertEqual((a['first'], a['viewRight']), (v['first'], v['viewRight']), 'Auto Scale moved the time window')
        self.assertNotEqual(domain(a), domain(v))

    def test_t24_go_to_live_restores_time_only(self):
        page = self.page
        v = self.pan_back_with_manual_y()
        page.click('#goLive')
        page.wait_for_timeout(200)
        a = self.vp()
        self.assertIsNone(a['viewRight'])
        self.assertTrue(a['following'])
        self.assertTrue(a['yManual'], 'Go to Live reset the manual price scale')
        self.assertEqual(domain(a), domain(v), 'Go to Live changed the manual price domain')

    def test_t24_keyboard_r_and_end_are_independent(self):
        page = self.page
        v = self.pan_back_with_manual_y()
        page.focus('#chart')
        page.keyboard.press('r')
        page.wait_for_timeout(150)
        a = self.vp()
        self.assertFalse(a['yManual'])
        self.assertEqual((a['first'], a['viewRight']), (v['first'], v['viewRight']))
        self.drag_sampled(0, 70)
        page.focus('#chart')
        page.keyboard.press('End')
        page.wait_for_timeout(150)
        b = self.vp()
        self.assertTrue(b['yManual'])
        self.assertIsNone(b['viewRight'])

    def test_t24_double_click_on_the_price_axis_resets_y_only(self):
        page = self.page
        v = self.pan_back_with_manual_y()
        page.mouse.dblclick(U.axis_x(page), self.cy)
        page.wait_for_timeout(250)
        a = self.vp()
        self.assertFalse(a['yManual'], 'double-click on the price axis must reset the price scale')
        self.assertEqual((a['first'], a['viewRight'], a['current']), (v['first'], v['viewRight'], v['current']), 'axis double-click moved time / cursor')

    def test_t24_double_click_in_the_plot_does_nothing(self):
        page = self.page
        v = self.pan_back_with_manual_y()
        page.mouse.dblclick(self.cx, self.cy)
        page.wait_for_timeout(250)
        a = self.vp()
        self.assertEqual(a, v, 'a double-click in the plot is two left clicks: nothing moves')

    def test_buttons_exist_with_tooltips_and_aria_in_en_and_vi(self):
        page = self.page
        for i, lang in enumerate(('en', 'vi')):
            page.select_option('#languageSelect', lang)
            page.wait_for_timeout(120)
            info = page.evaluate("""()=>['autoScale','goLive'].map(id=>{const b=document.getElementById(id);return {id,text:b.textContent.trim(),title:b.title,aria:b.getAttribute('aria-label')};})""")
            for b in info:
                self.assertTrue(b['text'] and b['title'] and b['aria'], f'{lang}: {b}')
            if lang == 'en':
                self.assertEqual(info[0]['text'], 'Auto Scale')
                self.assertEqual(info[1]['text'], 'Go to Latest', 'offline replay has no live feed: the button says so')
            else:
                self.assertRegex(info[0]['text'] + info[0]['title'], r'[À-ỹ]')
        page.select_option('#languageSelect', 'en')


class TestPriceAxis(Base):
    def test_t25_axis_drag_scales_the_range_and_shows_the_resize_cursor(self):
        page = self.page
        v0 = self.vp()
        ax = U.axis_x(page)
        page.mouse.move(ax, self.cy)
        page.wait_for_timeout(100)
        self.assertEqual(page.evaluate("getComputedStyle(document.getElementById('chart')).cursor"), 'ns-resize')
        page.mouse.move(self.cx, self.cy)
        page.wait_for_timeout(100)
        self.assertNotEqual(page.evaluate("getComputedStyle(document.getElementById('chart')).cursor"), 'ns-resize')
        during, v1 = self.drag_sampled(0, -100, x=ax)
        self.assertTrue(v1['yManual'])
        self.assertNotAlmostEqual(rng(v1), rng(v0), delta=rng(v0) * .05, msg='axis drag did not rescale')
        self.assertAlmostEqual((v1['min'] + v1['max']) / 2, (v0['min'] + v0['max']) / 2, delta=rng(v0) * 1e-6, msg='axis drag moved the centre')
        for d in during + [v1]:
            self.assertEqual((d['first'], d['count'], d['viewRight'], d['current']), (v0['first'], v0['count'], v0['viewRight'], v0['current']),
                             'axis drag touched time or the replay cursor (G0: cursor 35 -> 36)')
        _, v2 = self.drag_sampled(0, 100, x=ax)
        self.assertAlmostEqual(rng(v2), rng(v0), delta=rng(v0) * 1e-3, msg='dragging back returns the range')
        # a plain click on the axis never seeks
        page.mouse.click(ax, self.cy)
        page.wait_for_timeout(150)
        self.assertEqual(self.vp()['current'], v0['current'])

    def test_t25_wheel_zoom_crosshair_and_hover_keep_working(self):
        page = self.page
        self.drag_sampled(0, 50)
        vm = self.vp()
        page.mouse.move(self.cx, self.cy)
        page.mouse.wheel(0, -100)
        page.wait_for_timeout(150)
        vz = self.vp()
        self.assertLess(vz['count'], vm['count'], 'wheel zoom must still zoom time')
        self.assertEqual(domain(vz), domain(vm), 'wheel zoom must not touch a manual price range')
        # crosshair: hover shows the tooltip and does not prevent a pan afterwards
        page.mouse.move(self.cx - 40, self.cy + 7)
        page.mouse.move(self.cx - 30, self.cy + 7)
        page.wait_for_timeout(120)
        self.assertTrue(page.locator('#tooltip').is_visible(), 'crosshair tooltip missing')
        _, vp2 = self.drag_sampled(0, 40, x=self.cx - 30, y=self.cy + 7)
        self.assertGreater(vp2['min'], vz['min'])
        # wheel over the axis scales the price range only
        ax = U.axis_x(page)
        page.mouse.move(ax, self.cy)
        page.mouse.wheel(0, 100)
        page.wait_for_timeout(150)
        vw = self.vp()
        self.assertGreater(rng(vw), rng(vp2) * 1.05)
        self.assertEqual((vw['first'], vw['count']), (vp2['first'], vp2['count']))

    def test_t25_release_outside_the_canvas_leaves_no_stuck_state(self):
        page = self.page
        box = U.box(page)
        v0 = self.vp()
        # release far outside the canvas (over the notification rail) and also above the window
        for target in ((box['x'] + box['width'] + 120, self.cy), (self.cx, 3)):
            page.mouse.move(self.cx, self.cy)
            page.mouse.down()
            page.mouse.move(self.cx, self.cy + 60, steps=6)
            page.mouse.move(*target, steps=6)
            page.mouse.up()
            page.wait_for_timeout(200)
            vr = self.vp()
            self.assertEqual(vr['current'], v0['current'])
            page.mouse.move(self.cx + 5, self.cy + 5)
            page.mouse.move(self.cx + 5, self.cy + 150, steps=6)       # no button: must not pan
            page.wait_for_timeout(200)
            self.assertEqual(domain(self.vp()), domain(vr), 'pointer still captured after release outside the canvas')
            self.assertEqual(page.evaluate("getSelection().toString()"), '', 'text selection started by the drag')
        # a new drag still works
        _, vn = self.drag_sampled(0, 30)
        self.assertNotEqual(domain(vn), domain(vr))

    def test_t25_fast_drag_and_pointercancel(self):
        page = self.page
        v0 = self.vp()
        _, v1 = self.drag_sampled(0, 200, steps=2)
        self.assertAlmostEqual(v1['min'] - v0['min'], 200 / v0['innerH'] * rng(v0), delta=rng(v0) * .01)
        page.evaluate("""()=>{const c=document.getElementById('chart');c.dispatchEvent(new PointerEvent('pointercancel',{pointerId:1,bubbles:true}));}""")
        page.mouse.move(self.cx, self.cy)
        page.mouse.move(self.cx, self.cy + 80, steps=4)
        page.wait_for_timeout(150)
        self.assertEqual(domain(self.vp()), domain(v1), 'hover after a cancelled gesture moved the chart')

    def test_t17_candles_are_clipped_to_the_plot_when_the_manual_range_pushes_them_out(self):
        page = self.page
        for dy in (380, -760):                     # content far below the plot, then far above it
            self.drag_sampled(0, dy, steps=10)
            U.park(page)
            dark = page.evaluate("""()=>{const cv=document.getElementById('chart'),g=cv.getContext('2d'),v=MSASStudio.viewport(),dpr=cv.width/cv.getBoundingClientRect().width;
              const rows=(y0,y1)=>{const D=g.getImageData(Math.round((v.left+10)*dpr),Math.round(y0*dpr),Math.round((v.innerW-20)*dpr),Math.max(1,Math.round((y1-y0)*dpr))).data;let n=0;
               for(let k=0;k<D.length;k+=4)if(D[k]+D[k+1]+D[k+2]<24)n++;return n;};
              return {above:rows(2,v.top-2),below:rows(v.bottom+3,v.bottom+22)};}""")
            self.assertEqual(dark, {'above': 0, 'below': 0}, f'black candle pixels outside the plot after a {dy} px drag')
        self.assertTrue(self.vp()['yManual'])

    def test_t25_resize_keeps_the_manual_price_range(self):
        page = self.page
        self.drag_sampled(0, 70)
        vm = self.vp()
        page.set_viewport_size({'width': 1180, 'height': 760})
        page.wait_for_timeout(500)
        vr = self.vp()
        self.assertTrue(vr['yManual'])
        self.assertEqual(domain(vr), domain(vm), 'resize recomputed a manual price range')

    def test_overlay_toggle_and_stepping_keep_the_manual_price_range(self):
        page = self.page
        self.drag_sampled(0, 70)
        vm = self.vp()
        for tid in ('toggleInside', 'toggleRaw'):
            page.click('#' + tid)
            page.wait_for_timeout(120)
        page.evaluate("MSASSettings.set('volume',true)")
        page.click('#prev')
        page.wait_for_timeout(200)
        v = self.vp()
        self.assertEqual(domain(v), domain(vm), 'overlay re-render / stepping reset the manual price range')

    def test_d09_context_switch_resets_manual_y(self):
        page = self.page
        self.drag_sampled(0, 70)
        self.assertTrue(self.vp()['yManual'])
        H.load_dataset(page, IDS['b'], 4999)
        v = self.vp()
        self.assertFalse(v['yManual'], 'a new dataset must start with the automatic price scale')
        self.assertEqual(page.get_attribute('#autoScale', 'aria-pressed'), 'true')
        self.drag_sampled(0, 70)
        H.load_dataset(page, 'btcusd-sample')
        self.assertFalse(self.vp()['yManual'])


class TestLive(unittest.TestCase):
    def setUp(self):
        self.live = L.Live(60)
        self.addCleanup(self.live.stop)
        self.ctx, self.page = U.open_live(BROWSER, self.live.base)
        self.addCleanup(self.ctx.close)
        self.cx, self.cy = U.plot_center(self.page)
        U.park(self.page)

    def tearDown(self):
        self.assertEqual(self.page.errs, [], 'console / page errors')

    def drag(self, dx, dy):
        U.drag(self.page, self.cx, self.cy, dx, dy)
        return U.vp(self.page)

    def test_t21_vertical_drag_in_live_keeps_following_and_the_live_badge(self):
        page = self.page
        v0 = U.vp(page)
        self.assertTrue(v0['following'])
        v1 = self.drag(0, 100)
        self.assertTrue(v1['yManual'])
        self.assertTrue(v1['following'], 'G0: a vertical drag in live kicked the chart into REPLAY (cursor %s of head %s)' % (v1['current'], v1['head']))
        self.assertEqual(v1['current'], v0['head'])
        self.assertNotIn('REPLAY', page.inner_text('#modeBadge'))
        self.assertGreater(v1['min'], v0['min'])

    def test_t23_manual_y_survives_ticks_closed_bars_and_live_quote_updates(self):
        page = self.page
        vm = self.drag(0, 80)
        self.assertTrue(vm['yManual'])
        head = vm['head']
        for k in range(6):          # forming-candle ticks, incl. prices far outside the manual range
            page.evaluate("""k=>{const last=MSASStudio.snapshot().candles.at(-1),t=new Date(Date.parse(last.time)+60000).toISOString().slice(0,19).replace('T',' ')+'+00:00';
              MSASStudio.setPartial({time:t,open:last.close,high:last.close+30*k,low:last.close-30*k,close:last.close+7*k,volume:1});}""", k)
            page.wait_for_timeout(60)
        self.assertEqual(domain(U.vp(page)), domain(vm), 'live ticks reset / rescaled the manual price range')
        self.live.advance(3)
        page.wait_for_function('n=>MSASStudio.viewport().head===n', arg=head + 3)
        page.wait_for_timeout(300)
        v = U.vp(page)
        self.assertEqual(domain(v), domain(vm), 'closed bars reset the manual price range')
        self.assertTrue(v['following'], 'time must keep following live while Y is manual (time and price are separate)')
        page.click('#toggleInside')
        page.wait_for_timeout(150)
        self.assertEqual(domain(U.vp(page)), domain(vm))

    def test_t24_auto_scale_vs_go_to_live_in_live(self):
        page = self.page
        vm = self.drag(0, 80)
        page.mouse.move(self.cx, self.cy)
        U.drag(page, self.cx, self.cy, 250, 0)        # read history: in live this moves the replay cursor
        v = U.vp(page)
        self.assertLess(v['current'], v['head'])
        self.assertEqual(domain(v), domain(vm), 'an X drag changed the manual price range')
        page.click('#autoScale')
        page.wait_for_timeout(200)
        a = U.vp(page)
        self.assertFalse(a['yManual'])
        self.assertEqual(a['current'], v['current'], 'Auto Scale moved the time cursor')
        self.drag(0, 60)
        page.click('#goLive')
        page.wait_for_timeout(250)
        b = U.vp(page)
        self.assertTrue(b['following'])
        self.assertTrue(b['yManual'], 'Go to Live reset the manual price range')
        self.assertEqual(page.inner_text('#goLive').strip(), 'Go to Live')


class TestTouch(unittest.TestCase):
    def test_t26_touch_vertical_drag_pans_price_and_pinch_still_zooms(self):
        ctx, page = U.open_page(BROWSER, SERVER.base, w=390, h=844, touch=True)
        self.addCleanup(ctx.close)
        H.load_dataset(page, IDS['a'], 499)
        touch = Touch(ctx, page)
        cx, cy = U.plot_center(page)
        v0 = U.vp(page)
        touch.send('touchStart', [(cx, cy)])
        for k in range(1, 9):
            touch.send('touchMove', [(cx, cy + k * 12)])
        touch.send('touchEnd', [])
        page.wait_for_timeout(200)
        v1 = U.vp(page)
        self.assertTrue(v1['yManual'], 'one-finger vertical drag did not pan the price scale')
        self.assertGreater(v1['min'], v0['min'])
        self.assertEqual(v1['current'], v0['current'])
        c0 = v1['count']
        touch.send('touchStart', [(cx - 50, cy), (cx + 50, cy)])
        for k in range(1, 9):
            touch.send('touchMove', [(cx - 50 - k * 6, cy), (cx + 50 + k * 6, cy)])
        touch.send('touchEnd', [])
        page.wait_for_timeout(200)
        self.assertLess(U.vp(page)['count'], c0, 'pinch must still zoom time')
        self.assertEqual(page.errs, [])


def domain(v):
    return (v['min'], v['max'])


if __name__ == '__main__':
    unittest.main()
