"""Feedback 4 lane A (docs/v7/FEEDBACK4_SPEC.md A1-A13): the drawing tools in real Chromium with real mouse and keyboard events."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests')]
import fb_u1_support as S  # noqa: E402
import v71_ui_harness as H  # noqa: E402

PW = BROWSER = SERVER = DS = None
FIELDS = ('open', 'high', 'low', 'close')
TOOLBAR = "localStorage.setItem('msas.prefs.v1',JSON.stringify({v:3,layers:{drawTools:true}}));"
TWO = ('trend', 'ray', 'rect', 'fib', 'measure')
ONE = ('hline', 'vline')


def setUpModule():
    global PW, BROWSER, SERVER, DS
    PW, BROWSER = H.require_browser()
    SERVER = H.Server().__enter__()
    DS = H.import_dataset(SERVER.base, 300)


def tearDownModule():
    if BROWSER:
        BROWSER.close()
    if PW:
        PW.stop()
    if SERVER:
        SERVER.__exit__()


class Base(unittest.TestCase):
    STORAGE = ''
    W, H = 1440, 900

    def setUp(self):
        self.ctx, self.page = S.open_page(BROWSER, SERVER.base, w=self.W, h=self.H, storage=TOOLBAR + self.STORAGE)
        self.addCleanup(self.ctx.close)
        H.load_dataset(self.page, DS, 250)
        self.sync()

    def tearDown(self):
        self.assertEqual(self.page.errs, [], 'console / page errors')

    # ---- helpers
    def sync(self, page=None):
        page = page or self.page
        self.v, self.b = S.vp(page), S.box(page)
        self.candles = page.evaluate('MSASStudio.snapshot().candles')

    def bars(self, n):
        p = self.page
        p.mouse.move(*S.plot_center(p))
        for _ in range(120):
            c = S.vp(p)['count']
            if c == n:
                break
            p.mouse.wheel(0, (-1 if c > n else 1) * (12 if abs(c - n) < 5 else 40))
            p.wait_for_timeout(30)
        self.assertEqual(S.vp(p)['count'], n)
        self.sync()

    def xy(self, i, price):
        """Client position of candle i at a price."""
        v = self.v
        return (self.b['x'] + v['left'] + (i - v['first'] + .5) * v['step'],
                self.b['y'] + v['top'] + (v['max'] - price) / (v['max'] - v['min']) * v['innerH'])

    def at(self, fx, fy):
        v = self.v
        return self.b['x'] + v['left'] + v['innerW'] * fx, self.b['y'] + v['top'] + v['innerH'] * fy

    def tool(self, name):
        self.page.click(f'#drawTools [data-tool={name}]')

    def click(self, pos):
        self.page.mouse.move(*pos)
        self.page.mouse.down()
        self.page.mouse.up()

    def drag(self, a, b, steps=6):
        self.page.mouse.move(*a)
        self.page.mouse.down()
        self.page.mouse.move(*b, steps=steps)
        self.page.mouse.up()
        self.page.wait_for_timeout(60)

    def draw(self, name, a=(.2, .3), b=(.5, .6)):
        self.tool(name)
        self.drag(self.at(*a), self.at(*b)) if name in TWO else self.click(self.at(*a))
        self.page.wait_for_timeout(60)
        return self.state()['items'][-1]

    def state(self, page=None):
        return (page or self.page).evaluate('MSASDraw.state()')

    def item(self):
        s = self.state()
        return next(d for d in s['items'] if d['id'] == s['selected'])

    def index(self, t):
        return next(i for i, c in enumerate(self.candles) if c['time'] == t)

    def assertSnapped(self, pt, msg=''):
        i = self.index(pt['t'])
        self.assertEqual(pt['d'], 0, msg)
        self.assertIn(pt['p'], [self.candles[i][f] for f in FIELDS], msg)
        return i

    def set_input(self, sel, value):
        """What the native colour picker / slider does: input events, then change."""
        self.page.locator(sel).evaluate("(n,v)=>{n.value=v;n.dispatchEvent(new Event('input',{bubbles:true}));n.dispatchEvent(new Event('change',{bubbles:true}));}", value)


class TestMagnet(Base):
    def test_a1_a2_a4_first_and_second_anchor_snap_with_a_marker_before_the_click(self):
        page = self.page
        page.click('#drawMagnet')
        for bars in (8, 40, 200):
            self.bars(bars)
            cur = self.v['current']
            i, j = cur - max(4, bars // 4), cur - 2
            for name in TWO + ONE:
                with self.subTest(tool=name, bars=bars):
                    self.tool(name)
                    x, y = self.xy(i, self.candles[i]['high'])
                    page.mouse.move(x + 2, y - 8)
                    seen = self.state()['snap']
                    self.assertIsNotNone(seen, 'no marker before the first click')
                    self.assertIsNone(self.state()['draft'])
                    page.mouse.down()
                    page.mouse.up()
                    if name in TWO:
                        x2, y2 = self.xy(j, self.candles[j]['low'])
                        page.mouse.move(x2 - 1, y2 + 7, steps=4)
                        second = self.state()['snap']
                        page.mouse.down()
                        page.mouse.up()
                    page.wait_for_timeout(40)
                    d = self.state()['items'][-1]
                    self.assertEqual(d['type'], name)
                    self.assertSnapped(d['pts'][0], 'first anchor')
                    self.assertEqual((d['pts'][0]['t'], d['pts'][0]['p']), (seen['t'], seen['p']), 'the anchor is where the marker was')
                    if name in TWO:
                        self.assertSnapped(d['pts'][1], 'second anchor')
                        self.assertEqual((d['pts'][1]['t'], d['pts'][1]['p']), (second['t'], second['p']))
                    page.keyboard.press('Delete')
                    self.assertIsNone(self.state()['selected'])

    def test_a2_marker_is_really_painted_and_candles_are_not_redrawn(self):
        page = self.page
        page.click('#drawMagnet')
        self.tool('trend')
        i = self.v['current'] - 6
        x, y = self.xy(i, self.candles[i]['high'])
        page.mouse.move(x, y - 60)
        ink = "()=>{const c=document.getElementById('drawLayer');if(!c)return 0;const d=c.getContext('2d').getImageData(0,0,c.width,c.height).data;let n=0;for(let k=3;k<d.length;k+=4)if(d[k])n++;return n;}"
        self.assertEqual(page.evaluate(ink), 0, 'free pointer: no marker')
        page.mouse.move(x, y - 6)
        self.assertGreater(page.evaluate(ink), 80, 'ring and tag on the overlay')
        box = page.evaluate("()=>{const c=document.getElementById('drawLayer').getBoundingClientRect(),b=document.getElementById('chart').getBoundingClientRect();return [c.x-b.x,c.y-b.y,c.width-b.width,c.height-b.height];}")
        self.assertEqual(box, [0, 0, 0, 0])
        self.assertEqual(page.evaluate("getComputedStyle(document.getElementById('drawLayer')).pointerEvents"), 'none')
        # preview and drag go to the overlay only: the drawing module asks the chart for no redraw while the pointer moves
        self.click((x, y - 6))
        page.evaluate("()=>{window.__r=0;const o=MSASStudio.redraw;MSASStudio.redraw=function(){window.__r++;return o.call(this);};}")
        page.mouse.move(x - 200, y - 90, steps=20)
        self.assertEqual(page.evaluate('window.__r'), 0)

    def test_a3_radius_hysteresis_and_ctrl_inverts(self):
        page = self.page
        page.click('#drawMagnet')
        self.bars(20)
        # a high with free space above it
        i = max(range(self.v['first'] + 2, self.v['current'] - 1), key=lambda k: self.candles[k]['high'] - max(self.candles[k - 1]['high'], self.candles[k + 1]['high']))
        x, y = self.xy(i, self.candles[i]['high'])
        self.tool('trend')
        page.mouse.move(x, y - 40)
        self.assertIsNone(self.state()['snap'], 'free outside the radius')
        page.mouse.move(x, y - 15)
        self.assertIsNone(self.state()['snap'], '15 px: not entered yet')
        page.mouse.move(x, y - 9)
        self.assertEqual(self.state()['snap']['p'], self.candles[i]['high'])
        page.mouse.move(x, y - 15)
        self.assertEqual(self.state()['snap']['p'], self.candles[i]['high'], '15 px: still held')
        page.mouse.move(x, y - 24)
        self.assertIsNone(self.state()['snap'], 'released')
        page.mouse.move(x, y - 6)
        self.assertIsNotNone(self.state()['snap'])
        page.keyboard.down('Control')          # no mouse move
        self.assertIsNone(self.state()['snap'], 'Ctrl switches the magnet off while held')
        page.keyboard.up('Control')
        self.assertIsNotNone(self.state()['snap'])
        page.click('#drawMagnet')
        page.mouse.move(x, y - 6)
        self.assertIsNone(self.state()['snap'])
        page.keyboard.down('Control')
        self.assertIsNotNone(self.state()['snap'], 'Ctrl switches it on while held')
        page.mouse.down()
        page.mouse.up()
        page.keyboard.up('Control')
        self.assertSnapped(self.state()['draft']['pts'][0])

    def test_a1_handle_and_horizontal_line_drag_snap(self):
        page = self.page
        i, j = self.v['current'] - 12, self.v['current'] - 3
        self.draw('trend', (.2, .1), (.4, .2))
        self.draw('hline', (.6, .04))
        page.click('#drawMagnet')
        items = self.state()['items']
        for d in items:
            p = page.evaluate('pt=>MSASDraw.toCanvas(pt)', d['pts'][0])
            start = (self.b['x'] + p['x'], self.b['y'] + p['y'])
            self.click(start)
            x, y = self.xy(i if d['type'] == 'trend' else j, self.candles[i if d['type'] == 'trend' else j]['low'])
            self.drag(start, (x, y + 6))
        a, b = self.state()['items']
        self.assertEqual(self.assertSnapped(a['pts'][0]), i)
        self.assertEqual(a['pts'][1], items[0]['pts'][1], 'the other end does not move')
        self.assertEqual(b['pts'][0]['p'], self.candles[j]['low'])

    def test_a3_replay_never_offers_a_hidden_candle(self):
        page = self.page
        H.load_dataset(page, DS, 10)
        self.sync()
        page.click('#drawMagnet')
        cur, hidden = self.v['current'], 0
        for k in range(cur + 1, min(self.v['first'] + self.v['count'], 30)):
            for f in FIELDS:
                pos = self.xy(k, self.candles[k][f])
                if not (self.b['y'] + self.v['top'] < pos[1] < self.b['y'] + self.v['bottom']) or k - cur < 2:
                    continue
                hidden += 1
                self.tool('hline')
                page.mouse.move(*pos)
                self.assertIsNone(self.state()['snap'], f'candle {k} is not visible yet')
                self.click(pos)
                self.assertLessEqual(self.index(self.state()['items'][-1]['pts'][0]['t']), cur)
        self.assertGreater(hidden, 4)

    def test_a1_magnet_under_a_manual_price_range(self):
        page = self.page
        ax = S.axis_x(page)
        page.mouse.move(ax, self.b['y'] + 200)
        page.mouse.down()
        page.mouse.move(ax, self.b['y'] + 300, steps=6)
        page.mouse.up()
        page.wait_for_timeout(200)
        self.sync()
        self.assertTrue(self.v['yManual'])
        page.click('#drawMagnet')
        i = next(k for k in range(self.v['current'] - 2, self.v['first'], -1) if self.v['min'] < self.candles[k]['close'] < self.v['max'])
        self.tool('hline')
        x, y = self.xy(i, self.candles[i]['close'])
        self.click((x + 3, y + 5))
        self.assertSnapped(self.state()['items'][-1]['pts'][0])


class TestTouch(unittest.TestCase):
    def test_a3_touch_has_a_larger_radius_and_tap_tap_draws(self):
        ctx, page = S.open_page(BROWSER, SERVER.base, w=1024, h=768, storage=TOOLBAR, touch=True)
        self.addCleanup(ctx.close)
        H.load_dataset(page, DS, 250)
        v, b, candles = S.vp(page), S.box(page), page.evaluate('MSASStudio.snapshot().candles')
        page.tap('#drawMagnet')
        page.tap('#drawTools [data-tool=trend]')
        top = max(range(v['first'] + 6, v['current'] - 1), key=lambda k: candles[k]['high'] - max(candles[k - 1]['high'], candles[k + 1]['high']))
        for i, dy in ((top, -18), (v['first'] + 2, 6)):
            page.touchscreen.tap(b['x'] + v['left'] + (i - v['first'] + .5) * v['step'], b['y'] + v['top'] + (v['max'] - candles[i]['high']) / (v['max'] - v['min']) * v['innerH'] + dy)
            page.wait_for_timeout(60)
        s = page.evaluate('MSASDraw.state()')
        self.assertEqual((s['count'], s['snap']), (1, None))
        for pt in s['items'][0]['pts']:
            c = next(c for c in candles if c['time'] == pt['t'])
            self.assertEqual(pt['d'], 0)
            self.assertIn(pt['p'], [c[f] for f in FIELDS])
        self.assertEqual(page.errs, [])


class TestLiveForming(unittest.TestCase):
    def test_a3_forming_candle_is_not_a_magnet_target(self):
        from test_v71_ui_live import Live, open_live
        live = Live(60)
        self.addCleanup(live.stop)
        ctx, page = open_live(BROWSER, live.base)
        self.addCleanup(ctx.close)
        page.evaluate("MSASSettings.set('drawTools',true)")
        last = page.evaluate("()=>{const c=MSASStudio.snapshot().candles.at(-1);MSASStudio.setPartial({time:'2099-01-01 00:00:00',open:c.close,high:c.close+4,low:c.close-4,close:c.close+3});return c;}")
        page.wait_for_timeout(200)
        v, b = S.vp(page), S.box(page)
        x = b['x'] + v['left'] + (v['current'] + 1 - v['first'] + .5) * v['step']
        y = b['y'] + v['top'] + (v['max'] - (last['close'] + 4)) / (v['max'] - v['min']) * v['innerH']
        page.click('#drawMagnet')
        page.click('#drawTools [data-tool=hline]')
        page.mouse.move(x, y)
        s = page.evaluate('MSASDraw.state().snap')
        self.assertTrue(s is None or s['t'] == last['time'], s)
        page.mouse.down()
        page.mouse.up()
        page.wait_for_timeout(50)
        pt = page.evaluate('MSASDraw.state().items.at(-1).pts[0]')
        self.assertLessEqual(pt['t'], last['time'], 'only closed candle times are stored')
        self.assertEqual(page.errs, [])


class TestShift(Base):
    def test_a5_a6_horizontal_and_vertical_exact_without_a_mouse_move(self):
        page = self.page
        for magnet in (False, True):
            if magnet:
                page.click('#drawMagnet')
            for name in ('trend', 'ray'):
                for end, axis in (((.6, .42), 'h'), ((.34, .8), 'v')):
                    with self.subTest(tool=name, axis=axis, magnet=magnet):
                        self.tool(name)
                        self.click(self.at(.3, .35))
                        page.mouse.move(*self.at(*end), steps=4)
                        free = self.state()['draft']['pts']
                        page.keyboard.down('Shift')
                        a, b = self.state()['draft']['pts']
                        self.assertEqual(self.state()['axis'], axis)
                        self.assertNotEqual(free[1], b, 'Shift updates the preview at once')
                        page.keyboard.up('Shift')
                        self.assertIsNone(self.state()['axis'])
                        self.assertEqual(self.state()['draft']['pts'], free, 'and so does releasing it')
                        page.keyboard.down('Shift')
                        page.mouse.down()
                        page.mouse.up()
                        page.keyboard.up('Shift')
                        page.wait_for_timeout(40)
                        a, b = self.state()['items'][-1]['pts']
                        if axis == 'h':
                            self.assertEqual(a['p'], b['p'])
                            self.assertNotEqual((a['t'], a['d']), (b['t'], b['d']))
                        else:
                            self.assertEqual((a['t'], a['d']), (b['t'], b['d']))
                            self.assertNotEqual(a['p'], b['p'])

    def test_a5_hysteresis_on_the_diagonal_and_handle_drag(self):
        page = self.page
        self.tool('trend')
        x, y = self.at(.4, .4)
        self.click((x, y))
        page.keyboard.down('Shift')
        page.mouse.move(x + 150, y + 20, steps=4)
        self.assertEqual(self.state()['axis'], 'h')
        for dy in (145, 155, 146, 156, 150):
            page.mouse.move(x + 150, y + dy)
            self.assertEqual(self.state()['axis'], 'h', dy)
        page.mouse.move(x + 150, y + 190)
        self.assertEqual(self.state()['axis'], 'v')
        for dy in (155, 145, 150):
            page.mouse.move(x + 150, y + dy)
            self.assertEqual(self.state()['axis'], 'v', dy)
        page.keyboard.up('Shift')
        page.keyboard.press('Escape')
        self.assertEqual(self.state()['count'], 0)
        d = self.draw('trend', (.2, .3), (.5, .6))
        page.mouse.move(*self.at(.5, .6))
        page.mouse.down()
        page.keyboard.down('Shift')
        page.mouse.move(*self.at(.6, .33), steps=5)
        page.mouse.up()
        page.keyboard.up('Shift')
        page.wait_for_timeout(60)
        now = self.state()['items'][0]['pts']
        self.assertEqual(now[0], d['pts'][0])
        self.assertEqual(now[1]['p'], now[0]['p'])


OPS = S.TRACE


class TestLooks(Base):
    def setUp(self):
        super().setUp()
        self.page.evaluate(OPS)

    def ops(self, kind):
        self.page.evaluate('MSASStudio.redraw()')
        self.page.wait_for_timeout(120)
        return [o for o in self.page.evaluate('window.__ops') if o[0] == kind]

    def texts(self):
        return [o[1] for o in self.ops('text')]

    def test_a7_text_on_every_line_and_box_editable_with_position_and_size(self):
        page = self.page
        for name in ('trend', 'ray', 'hline', 'vline', 'rect', 'fib'):
            with self.subTest(tool=name):
                d = self.draw(name, (.3, .3), (.6, .6))
                page.click('#drawEditText')
                page.keyboard.type(f'note {name} 1')
                page.wait_for_timeout(60)
                self.assertIn(f'note {name} 1', self.texts(), 'live preview')
                page.click('#drawSettingsOk')
                self.assertEqual(self.item()['text'], f'note {name} 1')
                # edit again: double click on the drawing, Text tab
                self.page.mouse.dblclick(*self.at(.3, .3))
                page.wait_for_selector('#drawSettings')
                page.click('#drawSettings [data-tab=text]')
                page.fill('#drawTextArea', 'two\nlines')
                page.select_option('#drawSettings [data-edit=drawTextSize]', '20')
                page.locator('#drawSettings [data-edit=drawTextPos]').nth(0).select_option('left')
                page.locator('#drawSettings [data-edit=drawTextPos]').nth(1).select_option('bottom')
                page.click('#drawSettingsOk')
                now = self.item()
                self.assertEqual((now['id'], now['text'], now['style']['textSize'], now['style']['textH'], now['style']['textV']), (d['id'], 'two\nlines', 20, 'left', 'bottom'))
                drawn = self.texts()
                self.assertIn('two', drawn)
                self.assertIn('lines', drawn)
                page.keyboard.press('Delete')

    def test_a9_colour_width_style_and_separate_border_and_background(self):
        page = self.page
        self.draw('trend', (.3, .2), (.6, .35))
        self.set_input('#drawLineColor', '#12ab34')
        page.select_option('#drawWidth', '4')
        for dash, n in (('dashed', 2), ('dotted', 2), ('solid', 0)):
            page.select_option('#drawDash', dash)
            line = [o for o in self.ops('stroke') if o[1] == '#12ab34' and len(o[3]) == 2]
            self.assertTrue(line, dash)
            self.assertEqual(len(line[0][4]), n)
            self.assertAlmostEqual(line[0][2], 4.6, places=3)     # selected: +0.6
        self.assertEqual({k: self.item()['style'][k] for k in ('width', 'dash')}, {'width': 4, 'dash': 'solid'})
        self.draw('rect', (.3, .5), (.6, .8))
        self.set_input('#drawLineColor', '#aa0011')
        self.set_input('#drawFillColor', '#0022ff')
        page.click('#drawOpenSettings')
        self.set_input('#drawSettings [data-edit=drawBorderOpacity]', '40')
        self.set_input('#drawSettings [data-edit=drawFillOpacity]', '65')
        page.click('#drawSettingsOk')
        d = self.item()
        self.assertEqual((d['color'], d['style']['opacity'], d['style']['fillColor'], d['style']['fillOpacity']), ('#aa0011', .4, '#0022ff', .65))
        self.assertIn('rgba(0, 34, 255, 0.65)', [o[1] for o in self.ops('rect')])
        page.click('#drawOpenSettings')
        self.set_input('#drawSettings [data-edit=drawBorderOpacity]', '0')
        page.click('#drawSettingsOk')
        self.assertEqual(self.item()['style']['opacity'], 0, '0 % is 0 %')
        page.click('#drawOpenSettings')
        page.uncheck('#drawSettings [data-edit=drawFill]')
        page.click('#drawSettingsOk')
        self.assertNotIn('rgba(0, 34, 255, 0.65)', [o[1] for o in self.ops('rect')])
        # the last used look is the look of the next rectangle, not of the next trend line
        d2 = self.draw('rect', (.7, .5), (.8, .8))
        self.assertEqual((d2['color'], d2['style']), (self.state()['items'][1]['color'], self.state()['items'][1]['style']))
        self.assertEqual(self.draw('trend', (.7, .2), (.8, .3))['color'], '#12ab34')

    def test_a10_fibonacci_levels(self):
        page = self.page
        self.draw('fib', (.3, .2), (.6, .7))
        self.assertTrue(any(s.startswith('0.618 (') for s in self.texts()))
        page.click('#drawOpenSettings')
        page.click('#drawSettings [data-tab=levels]')
        row = lambda n: page.locator(f'#drawSettings [data-level="{n}"]')
        row(4).locator('input[type=checkbox]').uncheck()                       # 0.618 off
        row(3).locator('input[type=text]').nth(1).fill('mid zone')
        self.set_input('#drawSettings [data-level="3"] input[type=color]', '#ff00aa')
        row(2).locator('input[type=text]').nth(0).fill('0.35')
        page.click('#drawLevelAdd')
        page.keyboard.type('2')
        page.wait_for_timeout(80)
        got = self.texts()
        self.assertFalse(any('0.618' in s for s in got))
        self.assertTrue(any(s.startswith('mid zone 0.5 (') for s in got), got)
        self.assertTrue(any(s.startswith('0.35 (') for s in got))
        self.assertTrue(any(s.startswith('2 (') for s in got))
        self.assertTrue([o for o in self.ops('stroke') if o[1] == '#ff00aa'])
        page.uncheck('#drawSettings [data-edit=drawShowPrice]')
        self.assertIn('mid zone 0.5', self.texts())
        page.uncheck('#drawSettings [data-edit=drawShowValue]')
        self.assertIn('mid zone', self.texts())
        page.click('#drawSettings [data-tab=style]')
        self.set_input('#drawSettings [data-edit=drawFillOpacity]', '50')
        self.assertTrue([o for o in self.ops('rect') if o[1].startswith('rgba(255, 0, 170, 0.')])
        page.uncheck('#drawSettings [data-edit=drawFill]')
        self.assertFalse([o for o in self.ops('rect') if o[1].startswith('rgba(255, 0, 170, 0.')])
        page.click('#drawSettingsOk')
        before = self.item()
        page.reload(wait_until='networkidle')
        H.load_dataset(page, DS, 250)
        self.assertEqual(self.state()['items'][-1], before, 'kept after a reload')

    def test_a11_cancel_lock_duplicate_delete_undo_redo(self):
        page = self.page
        d = self.draw('rect', (.3, .4), (.5, .6))
        self.assertTrue(page.is_visible('#drawBar'))
        bar, r = page.locator('#drawBar').bounding_box(), [*self.at(.3, .4), *self.at(.5, .6)]
        self.assertTrue(bar['y'] + bar['height'] < r[1] - 5 or bar['y'] > r[3] + 5 or bar['x'] > r[2] + 5, 'the toolbar covers the drawing')
        page.click('#drawOpenSettings')
        self.set_input('#drawSettings [data-edit=drawBorder]', '#ff0000')
        self.assertEqual(self.item()['color'], '#ff0000', 'live preview')
        page.keyboard.press('Escape')
        self.assertEqual(self.item(), d, 'Escape restores')
        self.assertEqual(page.locator('#drawSettings').count(), 0)
        page.click('#drawLock')
        locked = self.item()
        self.assertTrue(locked['locked'])
        self.drag(self.at(.4, .5), self.at(.6, .5))
        self.drag(self.at(.5, .6), self.at(.7, .8))
        page.keyboard.press('Delete')
        self.assertEqual(self.item(), locked, 'locked: no move, no resize, no delete')
        self.assertTrue(page.is_disabled('#drawDelete'))
        page.click('#drawLock')
        page.click('#drawDuplicate')
        s = self.state()
        self.assertEqual(s['count'], 2)
        self.assertNotEqual(s['items'][0]['pts'], s['items'][1]['pts'])
        self.assertEqual(s['selected'], s['items'][1]['id'])
        page.click('#drawDelete')
        self.assertEqual(self.state()['count'], 1)
        full = self.state()['items']
        page.click('#drawUndo')
        self.assertEqual(self.state()['count'], 2)
        n = 0
        while self.state()['canUndo']:
            page.keyboard.press('Control+z')
            n += 1
        self.assertEqual(self.state()['count'], 0)
        self.assertTrue(page.is_disabled('#drawUndo'))
        page.keyboard.press('Control+Shift+z')
        page.click('#drawRedo')
        while self.state()['canRedo']:
            page.keyboard.press('Control+y')
        self.assertEqual(self.state()['items'], full)
        self.assertTrue(page.is_disabled('#drawRedo'))

    def test_a11_vietnamese_labels(self):
        page = self.page
        self.draw('fib', (.3, .3), (.5, .6))
        page.click('#drawOpenSettings')
        en = page.inner_text('#drawSettings')
        page.select_option('#languageSelect', 'vi')
        page.wait_for_timeout(150)
        vi = page.inner_text('#drawSettings')
        for a, b in (('Line width', 'Độ dày nét'), ('Levels', 'Mức'), ('Cancel', 'Hủy')):
            self.assertIn(a, en)
            self.assertIn(b, vi)
            self.assertNotIn(a, vi)
        self.assertEqual(page.get_attribute('#drawUndo', 'title'), 'Hoàn tác (Ctrl+Z)')
        bad = page.evaluate("[...document.querySelectorAll('.draw-ui button,.draw-ui input,.draw-ui select')].filter(e=>!(e.getAttribute('aria-label')||e.textContent.trim()||e.closest('label')||e.placeholder)).map(e=>e.id||e.outerHTML.slice(0,80))")
        self.assertEqual(bad, [], 'every control has a name')
        same = page.evaluate("Object.keys(MSASI18N.UI.en).filter(k=>k.startsWith('draw')&&!(k in MSASI18N.UI.vi)).concat(Object.keys(MSASI18N.UI.vi).filter(k=>k.startsWith('draw')&&!(k in MSASI18N.UI.en)))")
        self.assertEqual(same, [])


class TestPresets(Base):
    def save(self, name):
        p = self.page
        if not p.is_visible('#drawPresetPanel'):
            p.click('#drawPresetManage')
        p.fill('#drawPresetName', name)
        p.click('#drawPresetSave')

    def names(self):
        return sorted(x['name'] for x in self.state()['presets'])

    def test_a8_save_choose_before_drawing_apply_rename_overwrite_default_delete_reload(self):
        page = self.page
        self.draw('trend', (.2, .2), (.4, .3))
        self.set_input('#drawLineColor', '#ff0000')
        page.select_option('#drawWidth', '5')
        self.save('Red')
        self.set_input('#drawLineColor', '#0000ff')
        self.save('Blue')
        self.assertEqual(self.names(), ['Blue', 'Red'])
        # choose BEFORE drawing
        self.tool('trend')
        page.select_option('#drawPresetSelect', label='Red')
        self.drag(self.at(.5, .2), self.at(.7, .3))
        self.assertEqual((self.item()['color'], self.item()['style']['width']), ('#ff0000', 5))
        # apply to a selected drawing
        self.click(self.at(.3, .25))
        page.select_option('#drawPresetSelect', label='Blue')
        self.assertEqual(self.item()['color'], '#0000ff')
        self.assertEqual(self.state()['items'][1]['color'], '#ff0000')
        # presets belong to one tool
        self.tool('rect')
        self.assertEqual(page.locator('#drawPresetSelect option').count(), 1)
        page.keyboard.press('Escape')
        # overwrite and rename
        self.click(self.at(.3, .25))
        page.select_option('#drawDash', 'dashed')
        self.save('Blue')
        self.assertEqual(self.names(), ['Blue', 'Red'])
        self.assertEqual(next(p for p in self.state()['presets'] if p['name'] == 'Blue')['style']['dash'], 'dashed')
        page.fill('#drawPresetName', 'Sóng chính')
        page.click('#drawPresetRename')
        self.assertEqual(self.names(), ['Red', 'Sóng chính'])
        page.check('#drawPresetDefault')
        # the default wins over the last used look, also after a reload
        self.set_input('#drawLineColor', '#111111')
        page.reload(wait_until='networkidle')
        H.load_dataset(page, DS, 250)
        self.assertEqual(self.names(), ['Red', 'Sóng chính'])
        d = self.draw('trend', (.2, .6), (.4, .7))
        self.assertEqual((d['color'], d['style']['dash']), ('#0000ff', 'dashed'))
        page.click('#drawPresetManage')
        self.assertTrue(page.is_checked('#drawPresetDefault'))
        page.click('#drawPresetDelete')
        self.assertEqual(self.names(), ['Red'])

    def test_a8_preset_name_is_text_not_markup(self):
        self.draw('hline', (.2, .2))
        name = '<img src=x onerror=1>'
        self.save(name)
        self.assertEqual(self.names(), [name])
        self.assertEqual(self.page.locator('#drawBar img').count(), 0)


LEGACY = [
    {'id': 'dold1', 'type': 'trend', 'color': '#c0392b', 'pts': [{'t': '2025-01-03 06:00:00', 'd': 0.25, 'p': 3060.5}, {'t': '2025-01-03 10:00:00', 'd': 0, 'p': 3030.25}]},
    {'id': 'dold2', 'type': 'fib', 'color': '#1f4e8c', 'pts': [{'t': '2025-01-03 07:00:00', 'd': 0, 'p': 3070}, {'t': '2025-01-03 12:00:00', 'd': 0, 'p': 3020}]},
    {'id': 'dold3', 'type': 'rect', 'color': '#1e8449', 'pts': [{'t': '2025-01-03 08:00:00', 'd': 0, 'p': 3050}, {'t': '2025-01-03 09:00:00', 'd': 0, 'p': 3040}]},
    {'id': 'dold4', 'type': 'text', 'color': '#111111', 'text': 'old note', 'w': 50.5, 'pts': [{'t': '2025-01-03 11:00:00', 'd': 0, 'p': 3060}]},
    {'id': 'dold5', 'type': 'hline', 'color': '#b9770e', 'pts': [{'t': '2025-01-03 11:00:00', 'd': 0, 'p': 3055.5}]},
]


class TestStorage(Base):
    def put(self, value):
        self.page.evaluate('([k,v])=>localStorage.setItem(k,v)', ['msas.drawings.v1:' + DS, value])
        self.page.reload(wait_until='networkidle')
        H.load_dataset(self.page, DS, 250)

    def test_a12_old_drawings_keep_their_look_and_corrupt_values_never_throw(self):
        page = self.page
        self.put(json.dumps(LEGACY))
        s = self.state()
        self.assertEqual([(d['id'], d['type'], d['color'], d['pts']) for d in s['items']], [(d['id'], d['type'], d['color'], d['pts']) for d in LEGACY])
        page.evaluate(OPS)
        page.evaluate('MSASStudio.redraw()')
        page.wait_for_timeout(120)
        ops = page.evaluate('window.__ops')
        strokes = [(o[1], round(o[2], 3), len(o[4])) for o in ops if o[0] == 'stroke']
        self.assertIn(('#c0392b', 1.6, 0), strokes)
        self.assertIn(('#b9770e', 1.6, 0), strokes)
        self.assertEqual([x for x in strokes if x[0] == '#1f4e8c' and x[2] == 0 and x[1] in (1, 1.6)], [('#1f4e8c', w, 0) for w in (1, 1, 1, 1.6, 1.6, 1, 1)])
        fills = [o[1] for o in ops if o[0] == 'rect']
        self.assertIn('rgba(30, 132, 73, 0.14)', fills)
        self.assertEqual(sum(f == 'rgba(31, 78, 140, 0.07)' for f in fills), 3)
        self.assertEqual(sum(f == 'rgba(31, 78, 140, 0.12)' for f in fills), 3)
        texts = [o[1] for o in ops if o[0] == 'text']
        self.assertIn('old note', texts)
        self.assertIn('0.618 (3,050.9)', texts)
        for bad in ('{', 'null', '42', '[null,1,"x",{"type":"constructor","pts":[]},{"type":"trend","pts":[{"t":"2025-01-03 08:00:00","d":0,"p":1}]}]',
                    json.dumps([{**LEGACY[0], 'color': 'red;}', 'style': {'width': 'x', 'levels': 5, 'dash': '<b>'}, 'text': {'a': 1}}]),
                    json.dumps([{**LEGACY[1], 'id': '"><img src=x>', 'style': {'levels': [{'v': None}, {'v': 1e300, 'text': '<script>alert(1)</script>' * 50}]}}])):
            with self.subTest(bad=bad[:40]):
                self.put(bad)
                page.wait_for_timeout(80)
                self.assertEqual(page.errs, [])
                self.assertLessEqual(self.state()['count'], 1)
        self.page.evaluate("localStorage.setItem('msas.drawings.presets.v1','[{]');localStorage.setItem('msas.drawings.prefs.v1','{\"last\":{\"trend\":{\"color\":9}},\"magnet\":\"yes\"}')")
        self.put('[]')
        self.assertEqual((self.state()['presets'], self.state()['magnet']), ([], False))
        self.assertEqual(self.draw('trend')['color'], '#1f4e8c')

    def test_a12_drawings_that_did_not_fit_are_kept_until_they_are_saved(self):
        page = self.page
        page.evaluate("()=>{const o=Storage.prototype.setItem;window.__full='msas.drawings.v1:';Storage.prototype.setItem=function(k,v){if(window.__full&&k.startsWith(window.__full))throw new DOMException('full','QuotaExceededError');return o.call(this,k,v);};}")
        self.draw('trend', (.2, .2), (.4, .3))
        page.click('#drawMagnet')                      # another key saves without a problem
        page.click('#drawMagnet')
        self.draw('rect', (.2, .5), (.4, .7))
        self.assertEqual([d['type'] for d in self.state()['items']], ['trend', 'rect'])
        H.load_dataset(page, 'xauusd-sample')
        self.assertEqual(self.state()['count'], 0)
        H.load_dataset(page, DS, 250)
        self.assertEqual([d['type'] for d in self.state()['items']], ['trend', 'rect'], 'kept while the dataset is switched')
        page.evaluate("window.__full=null")
        self.draw('hline', (.6, .1))
        self.assertEqual([d['type'] for d in self.stored()], ['trend', 'rect', 'hline'])
        # the same for presets and the magnet
        page.evaluate("window.__full='msas.drawings.pre'")
        page.click('#drawMagnet')
        self.draw('hline', (.7, .1))
        self.assertTrue(self.state()['magnet'], 'an unsaved setting is not lost by the next one')
        for name in ('One', 'Two'):
            if not page.is_visible('#drawPresetPanel'):
                page.click('#drawPresetManage')
            page.fill('#drawPresetName', name)
            page.click('#drawPresetSave')
        self.assertEqual([p['name'] for p in self.state()['presets']], ['One', 'Two'])

    def test_a12_open_settings_are_saved_to_their_own_dataset(self):
        page = self.page
        self.draw('trend', (.2, .2), (.4, .3))
        page.click('#drawOpenSettings')
        self.set_input('#drawSettings [data-edit=drawLineColor]', '#445566')
        H.load_dataset(page, 'xauusd-sample')
        self.assertEqual((self.state()['count'], page.locator('#drawSettings').count()), (0, 0))
        H.load_dataset(page, DS, 250)
        self.assertEqual([d['color'] for d in self.state()['items']], ['#445566'])

    def test_a7_text_note_edits_in_place_and_uses_one_colour(self):
        page = self.page
        self.tool('text')
        self.click(self.at(.4, .3))
        page.keyboard.type('first note')
        page.keyboard.press('Enter')
        page.wait_for_timeout(60)
        self.assertEqual(self.item()['text'], 'first note')
        x, y = self.at(.4, .3)
        page.mouse.dblclick(x + 20, y - 4)
        page.fill('#drawTextInput', 'second')
        page.keyboard.press('Enter')
        self.assertEqual((self.item()['text'], self.state()['count']), ('second', 1))
        page.click('#drawOpenSettings')
        self.set_input('#drawSettings [data-edit=drawTextColor]', '#aa5500')
        page.click('#drawSettingsOk')
        self.assertEqual((self.item()['color'], self.item()['style']['textColor']), ('#aa5500', ''))

    def test_a12_blocked_storage_keeps_the_session_working(self):
        page = self.page
        page.evaluate("()=>{Storage.prototype.setItem=function(){throw new DOMException('full','QuotaExceededError');};}")
        self.draw('trend', (.2, .2), (.4, .3))
        self.draw('rect', (.2, .5), (.4, .7))
        self.assertEqual(self.state()['count'], 2)
        self.assertIn('could not be saved', page.inner_text('#importToast'))
        page.keyboard.press('Control+z')
        self.assertEqual(self.state()['count'], 1)

    def second(self):
        page = self.page
        page.evaluate("()=>{const f=document.createElement('iframe');f.id='other';f.src='/?diagnostics=1';f.style.cssText='position:fixed;left:0;top:0;width:900px;height:600px;z-index:-1;opacity:0';document.body.append(f);}")
        other = page.locator('#other').element_handle().content_frame()
        other.wait_for_function("window.MSASStudio&&document.querySelector('#progressCount').textContent.includes('/ 40')")
        other.select_option('#datasetSelect', DS)
        other.wait_for_function('id=>MSASDraw.state().key===id', arg=DS)
        return other

    def remote(self, other, js):
        """Change the stored first drawing from the other document, as its own pane would."""
        other.evaluate("()=>{const k='msas.drawings.v1:'+MSASDraw.state().key,l=JSON.parse(localStorage.getItem(k)),d=l[0];%s;localStorage.setItem(k,JSON.stringify(l));}" % js)

    def stored(self):
        return json.loads(self.page.evaluate("localStorage.getItem('msas.drawings.v1:'+MSASDraw.state().key)"))

    def test_a13_cancel_keeps_what_the_other_pane_changed(self):
        page = self.page
        other = self.second()
        self.draw('trend', (.2, .2), (.4, .3))
        page.click('#drawOpenSettings')
        page.select_option('#drawSettings [data-edit=drawWidth]', '5')
        self.assertEqual(self.stored()[0]['style']['width'], 2, 'a preview is not saved')
        self.remote(other, "d.color='#c0392b'")
        page.wait_for_function("MSASDraw.state().items[0].color==='#c0392b'")
        page.click('#drawSettingsCancel')
        page.wait_for_timeout(120)
        self.assertEqual([(d['color'], d['style']['width']) for d in (self.stored()[0], self.item())], [('#c0392b', 2)] * 2)
        # OK saves only what was edited in the dialog
        page.click('#drawOpenSettings')
        page.select_option('#drawSettings [data-edit=drawWidth]', '6')
        self.remote(other, "d.color='#1e8449'")
        page.wait_for_function("MSASDraw.state().items[0].color==='#1e8449'")
        page.click('#drawSettingsOk')
        self.assertEqual([(d['color'], d['style']['width']) for d in (self.stored()[0], self.item())], [('#1e8449', 6)] * 2)

    def test_a13_a_choice_made_after_the_other_panes_change_wins(self):
        page = self.page
        other = self.second()
        self.draw('trend', (.2, .2), (.4, .3))
        color = self.item()['color']
        page.click('#drawOpenSettings')
        self.remote(other, "d.color='#c0392b'")
        page.wait_for_function("MSASDraw.state().items[0].color==='#c0392b'")
        self.set_input('#drawSettings [data-edit=drawLineColor]', color)
        page.click('#drawSettingsOk')
        self.assertEqual(self.stored()[0]['color'], color)

    def levels(self):
        return self.stored()[0]['style']['levels']

    def test_a13_undo_of_a_level_edit_keeps_the_other_panes_level(self):
        page = self.page
        other = self.second()
        self.draw('fib', (.2, .2), (.5, .6))
        page.click('#drawOpenSettings')
        page.click('#drawSettings [data-tab=levels]')
        page.fill('#drawSettings [data-level="2"] input:nth-of-type(4)', 'mine')
        page.click('#drawSettingsOk')
        self.assertEqual(self.levels()[2]['text'], 'mine')
        self.remote(other, "d.style.levels[4].color='#c0392b'")
        page.wait_for_function("MSASDraw.state().items[0].style.levels[4].color==='#c0392b'")
        page.click('#drawUndo')
        page.wait_for_timeout(80)
        self.assertEqual((self.levels()[2]['text'], self.levels()[4]['color']), ('', '#c0392b'))
        page.click('#drawRedo')
        page.wait_for_timeout(80)
        self.assertEqual((self.levels()[2]['text'], self.levels()[4]['color']), ('mine', '#c0392b'))

    def test_a13_open_level_rows_stay_on_their_level_when_the_other_pane_removes_one(self):
        page = self.page
        other = self.second()
        self.draw('fib', (.2, .2), (.5, .6))
        page.click('#drawOpenSettings')
        page.click('#drawSettings [data-tab=levels]')
        text = page.locator('#drawSettings [data-level="4"] input:nth-of-type(4)')
        text.focus()                                     # the rows are not rebuilt while the user types in them
        self.remote(other, 'd.style.levels.splice(1,1)')
        page.wait_for_function("MSASDraw.state().items[0].style.levels.length===9")
        text.fill('half')
        page.click('#drawSettingsOk')
        self.assertEqual([(x['v'], x['text']) for x in self.levels() if x['text']], [(.618, 'half')], 'row 4 is level 0.618')
        self.assertEqual(len(self.levels()), 9)

    def test_a13_undo_keeps_a_newer_choice_of_the_other_pane(self):
        page = self.page
        other = self.second()
        self.draw('trend', (.2, .2), (.4, .3))
        page.select_option('#drawWidth', '5')
        self.remote(other, 'd.style.width=3')
        page.wait_for_function('MSASDraw.state().items[0].style.width===3')
        page.click('#drawUndo')
        page.wait_for_timeout(80)
        self.assertEqual(self.stored()[0]['style']['width'], 3)

    def test_a8_a13_the_preset_panel_stays_on_the_preset_it_was_opened_for(self):
        page = self.page
        other = self.second()
        names = lambda: page.evaluate("JSON.parse(localStorage.getItem('msas.drawings.presets.v1')).presets.map(p=>p.name)")
        gone = "n=>{const k='msas.drawings.presets.v1',s=JSON.parse(localStorage.getItem(k));s.presets=s.presets.filter(p=>p.name!==n);localStorage.setItem(k,JSON.stringify(s));}"
        self.draw('trend', (.2, .2), (.4, .3))
        page.click('#drawPresetManage')
        for n in ('B', 'A'):                             # the same look under two names, A chosen last
            page.fill('#drawPresetName', n)
            page.click('#drawPresetSave')
        self.assertEqual(names(), ['B', 'A'])
        self.assertTrue(page.is_enabled('#drawPresetDelete'))
        other.evaluate(gone, 'A')
        page.wait_for_function('MSASDraw.state().presets.length===1')
        self.assertEqual(page.input_value('#drawPresetName'), 'A')
        enabled = [page.is_enabled(s) for s in ('#drawPresetDelete', '#drawPresetRename', '#drawPresetDefault')]
        page.evaluate("()=>{for(const s of ['#drawPresetDelete','#drawPresetRename'])document.querySelector(s).click()}")
        self.assertEqual((enabled, names()), ([False] * 3, ['B']), 'acted on another preset')
        page.click('#drawPresetSave')                    # saving under the shown name is still possible and binds the panel again
        self.assertEqual(names(), ['B', 'A'])
        page.click('#drawPresetDelete')
        self.assertEqual(names(), ['B'])
        page.click('#drawPresetManage')
        page.click('#drawPresetManage')                  # opened again: now it is B
        self.assertEqual(page.input_value('#drawPresetName'), 'B')
        page.fill('#drawPresetName', 'C')
        page.click('#drawPresetRename')
        self.assertEqual(names(), ['C'])

    def test_a11_settings_opened_before_drawing_apply_to_the_drawing(self):
        page = self.page
        self.tool('trend')
        page.click('#drawOpenSettings')
        self.set_input('#drawSettings [data-edit=drawLineColor]', '#445566')
        self.drag(self.at(.2, .2), self.at(.4, .3))
        self.assertEqual((self.item()['color'], page.locator('#drawSettings').count()), ('#445566', 0))

    def test_a13_undo_and_drag_keep_the_other_panes_fields(self):
        page = self.page
        other = self.second()
        self.draw('trend', (.2, .2), (.4, .3))
        color = self.item()['color']
        self.set_input('#drawLineColor', '#c0392b')
        self.remote(other, 'd.pts.forEach(p=>{p.p+=5;})')
        moved = self.stored()[0]['pts']
        page.wait_for_function('p=>MSASDraw.state().items[0].pts[0].p===p', arg=moved[0]['p'])
        page.keyboard.press('Control+z')
        self.assertEqual([(d['color'], d['pts']) for d in (self.stored()[0], self.state()['items'][0])], [(color, moved)] * 2)
        # a colour set in the other pane while this one drags
        page.wait_for_timeout(100)
        p = [page.evaluate('pt=>MSASDraw.toCanvas(pt)', pt) for pt in moved]
        x, y = self.b['x'] + (p[0]['x'] + p[1]['x']) / 2, self.b['y'] + (p[0]['y'] + p[1]['y']) / 2
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + 30, y + 40, steps=4)
        self.remote(other, "d.color='#1e8449'")
        page.wait_for_function("MSASDraw.state().items[0].color==='#1e8449'")
        page.mouse.move(x + 60, y + 60, steps=4)
        page.mouse.up()
        page.wait_for_timeout(60)
        self.assertEqual(self.stored()[0]['color'], '#1e8449')
        self.assertNotEqual(self.stored()[0]['pts'], moved)

    def test_a13_two_documents_stay_in_step(self):
        page = self.page
        other = self.second()
        items = lambda f: f.evaluate('MSASDraw.state().items')
        d = self.draw('trend', (.2, .2), (.4, .3))
        other.wait_for_function('MSASDraw.state().count===1')
        self.assertEqual(items(other), items(page))
        # a change in the other document, unknown to this one's undo history, survives an undo here
        other.evaluate("()=>{const k='msas.drawings.v1:'+MSASDraw.state().key,l=JSON.parse(localStorage.getItem(k));l.push({...l[0],id:'other1',color:'#c0392b'});localStorage.setItem(k,JSON.stringify(l));}")
        page.wait_for_function('MSASDraw.state().count===2')
        page.keyboard.press('Control+z')
        self.assertEqual([x['id'] for x in items(page)], ['other1'])
        page.keyboard.press('Control+y')
        other.wait_for_function('MSASDraw.state().count===2')
        self.assertIn(d['id'], [x['id'] for x in items(other)])
        self.click(self.at(.3, .25))
        page.click('#drawPresetManage')
        page.fill('#drawPresetName', 'Shared')
        page.click('#drawPresetSave')
        other.wait_for_function("MSASDraw.state().presets.some(p=>p.name==='Shared')")
        page.click('#drawMagnet')
        other.wait_for_function('MSASDraw.state().magnet')
        # deleted elsewhere while its settings are open here: the dialog closes, nothing is resurrected
        page.click('#drawOpenSettings')
        other.evaluate("()=>localStorage.setItem('msas.drawings.v1:'+MSASDraw.state().key,'[]')")
        page.wait_for_function('MSASDraw.state().count===0')
        self.assertEqual(page.locator('#drawSettings').count(), 0)


class TestNarrow(Base):
    W, H = 390, 844

    def test_a11_toolbar_and_dialog_fit(self):
        page = self.page
        self.draw('fib', (.2, .3), (.7, .6))
        page.click('#drawOpenSettings')
        page.click('#drawSettings [data-tab=levels]')
        for sel in ('#drawBar', '#drawSettings', '#drawSettingsOk'):
            r = page.locator(sel).bounding_box()
            self.assertGreaterEqual(r['x'], 0, sel)
            self.assertGreaterEqual(r['y'], 0, sel)
            self.assertLessEqual(r['x'] + r['width'], 390, sel)
            self.assertLessEqual(r['y'] + r['height'], 844, sel)
        self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), 390)

    def test_the_dialog_moves_at_once_with_reduced_motion(self):
        self.draw('fib', (.2, .3), (.7, .6))
        self.page.click('#drawOpenSettings')
        self.page.wait_for_timeout(200)
        bottom = self.page.evaluate("()=>{const d=document.querySelector('#drawSettings');d.querySelector('[data-tab=levels]').click();return d.getBoundingClientRect().bottom}")
        self.assertLessEqual(bottom, 844)


class TestFuture(Base):
    """Anchors in the empty time right of the newest candle (C5) and on a locally built timeframe (B4)."""

    def setUp(self):
        super().setUp()
        S.goto_index(self.page, 299)
        self.ahead(15)

    def ahead(self, slots):
        self.page.evaluate('n=>MSASStudio.showFuture(n)', slots - 2)
        self.page.wait_for_function('n=>MSASStudio.viewport().ahead===n', arg=slots)
        self.sync()

    def slot(self, pt):
        return self.index(pt['t']) + pt['d']

    def test_c5_place_move_resize_magnet_shift_and_reload(self):
        page, p = self.page, 0
        mid = (self.v['min'] + self.v['max']) / 2
        self.tool('trend')
        self.drag(self.xy(290, mid), self.xy(309, mid + 5))
        d = self.item()
        self.assertAlmostEqual(self.slot(d['pts'][1]), 309, delta=.1)
        self.assertEqual(d['pts'][1]['t'], self.candles[299]['time'], 'the base is the newest closed candle')
        # move the whole line, then its far end only
        self.drag(self.xy(299.5, mid + 2.5), self.xy(301.5, mid + 2.5))
        a, b = self.item()['pts']
        self.assertAlmostEqual(self.slot(a), 292, delta=.15)
        self.assertAlmostEqual(self.slot(b), 311, delta=.15)
        self.drag(self.xy(self.slot(b), b['p']), self.xy(305, mid - 5))
        a2, b2 = self.item()['pts']
        self.assertEqual(a2, a)
        self.assertAlmostEqual(self.slot(b2), 305, delta=.15)
        # magnet: nothing to snap to in empty time, the newest candle still catches
        page.click('#drawMagnet')
        self.tool('trend')
        self.page.mouse.move(*self.xy(306, self.candles[299]['close']))
        page.wait_for_timeout(50)
        self.assertIsNone(self.state()['snap'])
        self.page.mouse.move(*self.xy(299, self.candles[299]['close']))
        page.wait_for_timeout(50)
        self.assertEqual(self.state()['snap']['t'], self.candles[299]['time'])
        # Shift with the first anchor in empty time: exact on both axes, also back over the candles
        self.click(self.xy(307, mid))
        a = self.state()['draft']['pts'][0]
        page.keyboard.down('Shift')
        self.page.mouse.move(*self.xy(307.4, mid + 6))
        page.wait_for_timeout(50)
        v = self.state()['draft']['pts'][1]
        self.assertEqual((v['t'], v['d']), (a['t'], a['d']))
        self.click(self.xy(285, mid + .3))
        page.keyboard.up('Shift')
        h = self.item()['pts']
        self.assertEqual(h[0]['p'], h[1]['p'])
        self.assertEqual((h[1]['t'], h[1]['d']), (self.candles[285]['time'], 0))
        before = self.state()['items']
        page.reload(wait_until='networkidle')
        H.load_dataset(page, DS, 299)
        self.assertEqual(self.state()['items'], before)

    def test_keys_in_an_open_panel_do_not_edit_the_chart(self):
        self.draw('rect')
        self.page.click('#layoutMenu')
        self.page.keyboard.press('Delete')
        self.assertEqual(self.state()['count'], 1)
        self.page.keyboard.press('Escape')
        self.click(self.at(.2, .45))
        self.page.keyboard.press('Delete')
        self.assertEqual(self.state()['count'], 0)

    def test_c5_step_back_and_resize_keep_the_slots(self):
        page, mid = self.page, (self.v['min'] + self.v['max']) / 2
        self.tool('rect')
        self.drag(self.xy(301, mid), self.xy(310, mid + 6))
        d = self.item()
        S.goto_index(page, 280)
        self.sync()
        self.assertEqual(self.item(), d)
        S.goto_index(page, 299)
        self.ahead(15)
        x = page.evaluate('p=>MSASDraw.toCanvas(p).x', d['pts'][1])
        self.assertAlmostEqual(x, self.xy(310, mid)[0] - self.b['x'], delta=1.5)

    def test_b4_drawings_on_a_locally_built_timeframe_are_its_own_and_come_back(self):
        page = self.page
        base = self.draw('trend')
        frames = page.evaluate("[...document.querySelectorAll('#dataTimeframe option')].filter(o=>!o.disabled).map(o=>o.value)")
        page.select_option('#dataTimeframe', frames[1])
        page.wait_for_function("MSASStudio.datasetId().includes('@')")
        page.wait_for_timeout(100)
        self.assertEqual(self.state()['count'], 0)
        self.sync()
        d = self.draw('rect', (.2, .3), (.4, .5))
        key = self.state()['key']
        self.assertEqual(key, f'{DS}@{frames[1]}')
        page.select_option('#dataTimeframe', frames[0])
        page.wait_for_function("!MSASStudio.datasetId().includes('@')")
        page.wait_for_timeout(100)
        self.assertEqual([x['id'] for x in self.state()['items']], [base['id']])
        page.reload(wait_until='networkidle')
        H.load_dataset(page, DS, 250)
        page.select_option('#dataTimeframe', frames[1])
        page.wait_for_function("MSASStudio.datasetId().includes('@')")
        page.wait_for_timeout(100)
        self.assertEqual([x['id'] for x in self.state()['items']], [d['id']])


class TestFutureLive(unittest.TestCase):
    def test_c5_a_new_candle_arrives_under_an_anchor_in_empty_time(self):
        from test_v71_ui_live import Live, open_live
        live = Live(60)
        self.addCleanup(live.stop)
        ctx, page = open_live(BROWSER, live.base)
        self.addCleanup(ctx.close)
        page.evaluate("MSASSettings.set('drawTools',true);MSASStudio.showFuture(10)")
        page.wait_for_function('MSASStudio.viewport().ahead===12')
        slot = "()=>{const s=MSASDraw.state(),d=s.items[0]||s.draft,c=MSASStudio.snapshot().candles;return d.pts.map(p=>c.findIndex(x=>x.time===p.t)+p.d)}"
        head = page.evaluate('MSASStudio.viewport().head')

        def at(i, fy):
            v, b = S.vp(page), S.box(page)
            return b['x'] + v['left'] + (i - v['first'] + .5) * v['step'], b['y'] + v['top'] + v['innerH'] * fy
        page.click('#drawTools [data-tool=trend]')
        page.mouse.click(*at(head - 5, .3))
        page.mouse.move(*at(head + 6, .5))
        live.advance()                                  # while the second anchor still follows the pointer
        page.wait_for_function('n=>MSASStudio.viewport().head===n', arg=head + 1, timeout=15000)
        page.wait_for_timeout(120)                      # viewport() has the new head at once, its geometry with the next frame
        page.mouse.click(*at(head + 6, .5))
        a = page.evaluate(slot)
        self.assertAlmostEqual(a[1], head + 6, delta=.6)
        live.advance(8)                                 # candles pass under and beyond the anchor
        page.wait_for_function('n=>MSASStudio.viewport().head===n', arg=head + 9, timeout=15000)
        self.assertEqual(page.evaluate(slot), a)
        self.assertEqual(S.vp(page)['ahead'], 12)
        self.assertEqual(page.errs, [])


class TestPanes(unittest.TestCase):
    """Two real charts on one page (chart 2 is an <iframe>)."""

    def open(self, tf2):
        st = {'v': 1, 'layout': '2v', 'ratio': 50, 'sync': {}, 'pane1': {'id': DS, 'tf': 'M15'}, 'pane2': {'id': DS, 'tf': tf2}}
        ctx, self.page = S.open_page(BROWSER, SERVER.base, storage=TOOLBAR + f"localStorage.setItem('msas.feedCollapsed','1');localStorage.setItem('msas.layout.v1',{json.dumps(json.dumps(st))});", wait_replay=False)
        self.addCleanup(ctx.close)
        page = self.page
        page.wait_for_function("id=>{const w=document.querySelector('#pane2')?.contentWindow;return w?.MSASDraw?.state().key?.startsWith(id)&&MSASDraw.state().key===id}", arg=DS)
        self.p2 = next(f for f in page.frames if 'pane=2' in f.url)
        for f in (page, self.p2):
            f.evaluate("()=>{const s=document.getElementById('scrubber');s.value=s.max;s.dispatchEvent(new Event('input',{bubbles:true}));}")
        page.wait_for_timeout(300)

    def at(self, f, fx, fy):
        b, v = f.locator('#chart').bounding_box(), f.evaluate('MSASStudio.viewport()')
        return b['x'] + v['left'] + v['innerW'] * fx, b['y'] + v['top'] + v['innerH'] * fy

    def draw(self, f, tool, a, b):
        f.click(f'#drawTools [data-tool={tool}]')
        self.page.mouse.move(*self.at(f, *a))
        self.page.mouse.down()
        self.page.mouse.move(*self.at(f, *b), steps=4)
        self.page.mouse.up()
        self.page.wait_for_timeout(150)

    def state(self, f):
        return f.evaluate('MSASDraw.state()')

    def test_b11_same_symbol_two_timeframes_keys_act_on_the_chart_that_was_clicked(self):
        self.open('H1')
        page, p2 = self.page, self.p2
        self.draw(page, 'rect', (.2, .2), (.5, .4))
        self.draw(p2, 'rect', (.3, .5), (.6, .7))
        self.assertEqual((self.state(page)['count'], self.state(p2)['count']), (1, 1))
        page.mouse.click(*self.at(page, .2, .3))        # select in chart 1, then its twin in chart 2, by a click on the drawing only
        self.assertTrue(self.state(page)['selected'])
        page.mouse.click(*self.at(p2, .3, .6))
        self.assertTrue(self.state(p2)['selected'])
        page.keyboard.press('Delete')
        page.wait_for_timeout(150)
        self.assertEqual((self.state(page)['count'], self.state(p2)['count']), (1, 0), 'Delete acted on the other chart')
        page.keyboard.press('Control+z')
        page.wait_for_timeout(150)
        self.assertEqual((self.state(page)['count'], self.state(p2)['count']), (1, 1))
        page.mouse.click(*self.at(page, .2, .3))
        page.keyboard.press('Delete')
        page.wait_for_timeout(150)
        self.assertEqual((self.state(page)['count'], self.state(p2)['count']), (0, 1), 'Delete acted on the other chart')
        self.assertEqual(page.errs, [])

    def test_a13_same_series_edit_undo_delete_with_settings_open(self):
        self.open('M15')
        page, p2 = self.page, self.p2
        self.draw(page, 'rect', (.2, .2), (.5, .4))
        self.assertEqual(self.state(p2)['count'], 1)
        page.click('#drawOpenSettings')
        page.wait_for_selector('#drawSettings')
        page.mouse.click(*self.at(p2, .2, .3))
        p2.wait_for_selector('#drawBar:visible')
        p2.locator('#drawLineColor').evaluate("n=>{n.value='#c0392b';n.dispatchEvent(new Event('input',{bubbles:true}));n.dispatchEvent(new Event('change',{bubbles:true}))}")
        page.wait_for_function("MSASDraw.state().items[0].color==='#c0392b'")
        self.assertTrue(page.is_visible('#drawSettings'))
        page.mouse.click(*self.at(p2, .2, .3))
        page.keyboard.press('Delete')
        page.wait_for_function('MSASDraw.state().count===0')
        self.assertEqual(page.locator('#drawSettings').count(), 0)
        page.keyboard.press('Control+z')
        page.wait_for_function("MSASDraw.state().items[0]?.color==='#c0392b'")
        self.assertEqual(page.errs, [])


class TestFirstUse(Base):
    """Points of the first-time-user audit (round 2)."""

    def tip(self):
        """[tooltip rect, bar rect] or None when one of them is not shown."""
        return self.page.evaluate("()=>{const q=['#tooltip','#drawBar'].map(s=>{const e=document.querySelector(s),r=e.getBoundingClientRect();return r.width&&getComputedStyle(e).display!=='none'?[r.left,r.top,r.right,r.bottom]:null});return q}")

    @staticmethod
    def overlap(a, b):
        return bool(a and b and a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1])

    def test_1_a_click_that_deselects_does_not_seek(self):
        page = self.page
        self.draw('trend', (.4, .3), (.6, .5))
        cur = S.vp(page)['current']
        self.click(self.at(.15, .8))
        page.wait_for_timeout(120)
        self.assertIsNone(self.state()['selected'])
        self.assertEqual(S.vp(page)['current'], cur, 'the click also moved the replay')
        first = S.vp(page)['first']
        self.click(self.at(.15, .8))                     # nothing selected: the documented seek
        page.wait_for_timeout(120)
        self.assertAlmostEqual(S.vp(page)['current'], first + .15 * self.v['count'], delta=1.1)
        S.goto_index(page, cur)
        self.sync()
        self.click(self.at(.5, .4))
        self.assertTrue(self.state()['selected'])
        v = S.vp(page)
        self.drag(self.at(.15, .8), self.at(.35, .8))    # a pan that starts on empty chart still pans
        self.assertNotEqual(S.vp(page)['first'], v['first'])
        self.assertEqual(S.vp(page)['current'], cur)

    def test_2_tooltip_never_lies_under_the_toolbar_or_on_the_drawing(self):
        page = self.page
        self.draw('trend', (.4, .45), (.6, .6))
        self.assertIsNone(self.tip()[0], 'tooltip on the drawing right after it was made')
        shown = 0
        for fy in (.05, .15, .25, .32, .4, .5, .62, .75):
            for fx in [k / 16 for k in range(1, 16)]:
                page.mouse.move(*self.at(fx, fy))
                page.wait_for_timeout(40)                # mouse events are delivered once per frame
                a, b = self.tip()
                if self.overlap(a, b):                   # reduced motion (studio.css) moves the tooltip one frame late; the resting state counts
                    page.wait_for_timeout(200)
                    a, b = self.tip()
                self.assertFalse(self.overlap(a, b), (fx, fy, a, b))
                shown += bool(a and b)
        self.assertGreater(shown, 40, 'the tooltip must still work away from the drawing')
        self.click(self.at(.1, .9))
        page.mouse.move(*self.at(.5, .5))
        page.wait_for_timeout(40)
        self.assertIsNotNone(self.tip()[0])

    def test_3_preset_panel_closes_for_the_next_drawing(self):
        page = self.page
        self.draw('trend')
        page.click('#drawPresetManage')
        self.tool('rect')
        self.assertFalse(page.is_visible('#drawPresetPanel'), 'after a tool was picked')
        page.click('#drawPresetManage')
        self.assertTrue(page.is_visible('#drawPresetPanel'))
        page.mouse.move(*self.at(.7, .7))
        page.mouse.down()
        self.assertFalse(page.is_visible('#drawPresetPanel'), 'while drawing')
        page.mouse.move(*self.at(.8, .8), steps=3)
        page.mouse.up()
        self.assertEqual(self.state()['count'], 2)

    def test_4_toggle_in_the_overlays_row(self):
        page = self.page
        b = page.locator('#layersPanel #toggleDraw')
        self.assertEqual((b.get_attribute('aria-pressed'), b.inner_text().strip()), ('true', 'Drawing tools'))
        self.tool('trend')
        b.click()
        self.assertEqual((b.get_attribute('aria-pressed'), page.is_visible('#drawTools'), self.state()['tool']), ('false', False, 'cursor'))
        self.assertFalse(page.evaluate("JSON.parse(localStorage.getItem('msas.prefs.v1')).layers.drawTools"))
        b.click()
        self.assertEqual((b.get_attribute('aria-pressed'), page.is_visible('#drawTools')), ('true', True))
        page.evaluate("MSASSettings.set('drawTools',false)")
        self.assertEqual(b.get_attribute('aria-pressed'), 'false')
        page.select_option('#languageSelect', 'vi')
        self.assertEqual(b.inner_text().strip(), 'Công cụ vẽ')

    def test_6_dash_text_fits_and_ray_differs_from_trend(self):
        page = self.page
        self.draw('trend')
        for lang in ('en', 'vi'):
            page.select_option('#languageSelect', lang)
            need, room = page.evaluate("()=>{const s=document.querySelector('#drawDash'),c=getComputedStyle(s),x=document.createElement('canvas').getContext('2d');x.font=c.font;return [Math.max(...[...s.options].map(o=>x.measureText(o.text).width)),s.clientWidth-parseFloat(c.paddingLeft)-parseFloat(c.paddingRight)-20]}")
            self.assertLessEqual(need, room, lang)
        trend, ray = (page.locator(f'#drawTools [data-tool={k}] path').get_attribute('d') for k in ('trend', 'ray'))
        self.assertEqual((trend.count('z'), ray.count('z')), (2, 1), 'end dots: a trend line has two, a ray one')
        self.assertIn('h8v8', ray, 'arrow at the open end')

    def test_7_measure_uses_the_price_precision_of_the_chart(self):
        page = self.page
        page.evaluate("()=>{const P=CanvasRenderingContext2D.prototype,f=P.fillText;window.__t=[];P.fillText=function(s,...a){window.__t.push(String(s));return f.call(this,s,...a)}}")
        self.draw('measure', (.3, .3), (.52, .57))
        page.evaluate('()=>{window.__t.length=0;MSASStudio.redraw()}')
        page.wait_for_timeout(100)
        label = next(x for x in page.evaluate('window.__t') if '%' in x and '(' in x)
        self.assertRegex(label, r'^[+-]\d+\.\d\d \(')

    def test_dialog_returns_into_a_smaller_window(self):
        page = self.page
        self.draw('fib')
        page.click('#drawOpenSettings')
        page.set_viewport_size({'width': 700, 'height': 560})
        page.wait_for_timeout(150)
        r = page.locator('#drawSettings').bounding_box()
        self.assertLessEqual((r['x'] + r['width'], r['y'] + r['height']), (700, 560))
        self.assertLessEqual(r['y'] + r['height'], 560)


class TestOverlaysRow(unittest.TestCase):
    LOOK = """()=>{const bar=document.querySelector('#overlaybar'),b=bar.getBoundingClientRect(),k=[...bar.querySelectorAll('button,select,.live-slot,.chart-tools')].map(e=>e.getBoundingClientRect()).filter(r=>r.width);
      return {h:b.height,right:Math.max(...k.map(r=>r.right))-b.right,rows:new Set(k.filter(r=>r.height<=34).map(r=>Math.round((r.top+r.bottom)/2/12))).size,draw:[...document.querySelectorAll('#toggleDraw,#layersMenu')].map(e=>e.offsetWidth>0).join(),wide:document.documentElement.scrollWidth-innerWidth}}"""

    def check(self, page, where):
        # these servers have no news calendar, the real one adds its button here
        page.evaluate("()=>{const b=document.querySelector('#toggleInside').cloneNode(true);b.id='';b.lastChild.dataset.i18n='newsToggle';document.querySelector('#layersPanel').append(b)}")
        for w, h in ((1440, 900), (1366, 768), (1280, 720), (1279, 720), (1024, 768)):
            page.set_viewport_size({'width': w, 'height': h})
            for lang in ('en', 'vi'):
                page.select_option('#languageSelect', lang)
                page.wait_for_timeout(250)
                r = page.evaluate(self.LOOK)
                with self.subTest(where=where, w=w, lang=lang):
                    self.assertEqual(r['draw'], 'true,false' if 'live' in where and w < 1280 else 'false,true', r)
                    self.assertLessEqual(r['h'], 41, r)
                    self.assertLessEqual((r['right'], r['wide']), (0, 0), r)

    def test_4_the_row_does_not_wrap(self):
        from test_v71_ui_live import Live, open_live
        ctx, page = S.open_page(BROWSER, SERVER.base, w=1366, h=768)
        self.addCleanup(ctx.close)
        self.check(page, 'replay')
        page.evaluate("MSASLayout.setLayout('2v')")
        page.wait_for_timeout(800)
        self.check(page, 'replay, two charts')
        live = Live(60)
        self.addCleanup(live.stop)
        ctx2, page = open_live(BROWSER, live.base)
        self.addCleanup(ctx2.close)
        self.check(page, 'live')
        page.evaluate("MSASLayout.setLayout('2v')")
        page.wait_for_timeout(1500)
        self.check(page, 'live, two charts')


class TestTouchSizes(unittest.TestCase):
    def test_5_targets_are_32_px_and_stay_off_the_plot(self):
        for w, h in ((390, 844), (1024, 768)):
            ctx, page = S.open_page(BROWSER, SERVER.base, w=w, h=h, storage=TOOLBAR, touch=True)
            self.addCleanup(ctx.close)
            H.load_dataset(page, DS, 250)
            v, b = S.vp(page), S.box(page)
            for x, y in ((.3, .3), (.7, .6)):
                if x == .3:
                    page.locator('#drawTools [data-tool=rect]').tap()
                page.touchscreen.tap(b['x'] + v['left'] + v['innerW'] * x, b['y'] + v['top'] + v['innerH'] * y)
                page.wait_for_timeout(80)
            page.wait_for_selector('#drawBar:visible')
            small = page.evaluate("()=>[...document.querySelectorAll('#drawTools button,#drawHistory button,#drawBar button,#drawBar select,#drawBar input[type=color]')].filter(e=>e.offsetParent).map(e=>[e.id||e.dataset.tool,e.offsetWidth,e.offsetHeight]).filter(r=>r[1]<32||r[2]<32)")
            self.assertEqual(small, [], (w, h))
            for sel in ('#drawTools', '#drawHistory'):
                r = page.locator(sel).bounding_box()
                self.assertLessEqual(r['x'] + r['width'], b['x'] + v['left'], sel)
            t, u = page.locator('#drawTools').bounding_box(), page.locator('#drawHistory').bounding_box()
            self.assertLessEqual(t['y'] + t['height'], u['y'])
            bar = page.locator('#drawBar').bounding_box()
            self.assertLessEqual(bar['x'] + bar['width'], w)
            page.locator('#drawClear').scroll_into_view_if_needed()
            self.assertTrue(page.locator('#drawClear').is_enabled())
            page.locator('#drawUndo').tap()
            self.assertEqual(page.evaluate('MSASDraw.state().count'), 0)
            self.assertEqual(page.errs, [])


if __name__ == '__main__':
    unittest.main()
