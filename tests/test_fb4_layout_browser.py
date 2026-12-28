"""Feedback 4 B1-B11: two charts on one screen, in real Chromium with real mouse / keyboard / touch input.

Served app (replay), the simulated live feed (offline), the single-file build on file:// and the staged desktop page.
The no-look-ahead check records EVERY frame both charts draw and compares close times computed here in Python from the CSV.
"""
import json
import os
import sys
import tempfile
import time
import unittest
import urllib.parse
from unittest import mock
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / p) for p in ('tests', 'scripts', 'app', '.')]
import fb_u1_support as U  # noqa: E402
import v71_ui_harness as H  # noqa: E402

PW = BROWSER = SERVER = None
os.environ.setdefault('DATA_DIR', tempfile.mkdtemp(prefix='msas_fb4_'))   # in-process servers never write into the repository
IDS: dict = {}
START = datetime(2025, 1, 6, tzinfo=timezone.utc)      # a Monday, 00:00 UTC
MIN = 60_000


def rows(n, minutes=15, start=START, skip=(), price=3000.0):
    out, p = [], price
    for i in range(n):
        c = round(p + ((i * 7919) % 23 - 11) * .6 + (3 if i // 9 % 2 else -3), 2)
        if i not in skip:
            out.append((start + timedelta(minutes=i * minutes), p, max(p, c) + 1.5, min(p, c) - 1.25, c, 100 + i % 50))
        p = c
    return out


def csv(data, suffix='+00:00'):
    return '\n'.join(['Timestamp,Open,High,Low,Close,Volume'] + [
        f'{t:%Y-%m-%d %H:%M:%S}{suffix},{o:.2f},{h:.2f},{lo:.2f},{c:.2f},{v}' for t, o, h, lo, c, v in data]).encode()


def h4_oracle(data):
    """Complete H4 candles of M15 rows without holes, computed independently of static/resample.js."""
    out = []
    for i in range(0, len(data) - 15, 16):
        k = data[i:i + 16]
        out.append([f'{k[0][0]:%Y-%m-%d %H:%M:%S}+00:00', round(k[0][1], 2), round(max(x[2] for x in k), 2), round(min(x[3] for x in k), 2), k[-1][4], sum(x[5] for x in k)])
    return out


A = rows(1001)                                                    # 62 complete H4 candles + 9 loose M15 candles
# Three trading weeks (closed Friday 21:00 to Sunday 22:00 UTC); the data ends on the last Friday at 18:00.
WEEK = 7 * 96
SHUT = {w * WEEK + i for w in range(3) for i in range(4 * 96 + 84, 6 * 96 + 88)}
SETS = {'wk': csv(rows(2 * WEEK + 4 * 96 + 72, skip=SHUT)), 'a': csv(A), 'b': csv(rows(700, 60, price=100.0)), 'hole': csv(rows(200, skip=(18, 19))), 'n1': csv(rows(300), ''), 'n2': csv(rows(300, price=50.0), ''),
        'late': csv(rows(100, start=START + timedelta(days=200)))}


def setUpModule():
    global PW, BROWSER, SERVER
    PW, BROWSER = H.require_browser()
    SERVER = H.Server().__enter__()
    for k, body in SETS.items():
        IDS[k] = U.import_csv(SERVER.base, body, k + '.csv')


def tearDownModule():
    for f in (lambda: BROWSER and BROWSER.close(), lambda: PW and PW.stop(), lambda: SERVER and SERVER.__exit__()):
        f()


CLOSE = '()=>{const s=MSASStudio.pane,t=s.times();return {close:t.close[s.cursor()],view:s.view(),cover:document.documentElement.dataset.cover||"",info:s.info()};}'
READY = "()=>{const w=document.querySelector('#pane2')?.contentWindow;return !!(w&&w.MSASStudio&&w.MSASLayout&&w.MSASStudio.pane.candles().length&&w.document.documentElement.dataset.cover!=='wait'&&MSASLayout.stats().got.source);}"


class Base(unittest.TestCase):
    def open(self, layout='2v', sync=(), w=1366, h=768, a=('a', 'M15'), b=None, touch=False, extra=None, index=None):
        st = {'v': 1, 'layout': layout, 'ratio': 50, 'sync': {k: True for k in sync}, 'pane1': {'id': IDS[a[0]], 'tf': a[1]},
              'pane2': None if layout == '1' else {'id': IDS[(b or a)[0]], 'tf': (b or a)[1]}}
        seed = f"localStorage.setItem('msas.layout.v1',{json.dumps(json.dumps(st))});localStorage.setItem('msas.feedCollapsed','1');" + (extra or '')
        ctx = BROWSER.new_context(viewport={'width': w, 'height': h}, reduced_motion='reduce', locale='en-US', has_touch=touch)
        self.addCleanup(ctx.close)
        self.page = page = ctx.new_page()
        page.errs = []
        page.on('pageerror', lambda e: page.errs.append(str(e)))
        page.on('console', lambda m: page.errs.append(m.text) if m.type == 'error' else None)
        page.add_init_script("if(window===parent&&!sessionStorage.getItem('fb4')){%s;sessionStorage.setItem('fb4','1');}" % seed)
        page.goto(SERVER.base + '/?diagnostics=1', wait_until='networkidle')
        if layout != '1':
            page.wait_for_function(READY)
            page.wait_for_function("id=>MSASStudio.datasetId().startsWith(id)", arg=IDS[a[0]])
        page.wait_for_timeout(250)
        if index is not None:
            self.goto(page, index)
        return page

    def tearDown(self):
        if getattr(self, 'page', None):
            self.assertEqual(self.page.errs, [])

    @property
    def p2(self):
        return next(f for f in self.page.frames if 'pane=2' in f.url)

    def goto(self, frame, index):
        frame.evaluate("i=>{const s=document.getElementById('scrubber');s.value=String(i);s.dispatchEvent(new Event('input',{bubbles:true}));}", index)
        self.page.wait_for_timeout(200)

    def info(self, frame):
        return frame.evaluate('MSASStudio.pane.info()')

    def close(self, frame):
        return frame.evaluate(CLOSE)

    def wait(self, js, arg=None):
        self.page.wait_for_function(js, arg=arg, timeout=10000)

    def switch(self, *names):
        """Click sync switches through the menu with the mouse."""
        self.page.click('#layoutMenu')
        for n in names:
            self.page.click('#sync' + n)
        self.page.keyboard.press('Escape')
        self.page.wait_for_timeout(300)

    def point(self, frame, index):
        """Client position (in the top page) of a candle of a chart."""
        box = frame.locator('#chart').bounding_box()
        g = frame.evaluate('i=>{const g=MSASStudio.pane.geo();return [g.xAt(i),(g.top+g.bottom)/2];}', index)
        return box['x'] + g[0], box['y'] + g[1]

    def stats(self, frame):
        return frame.evaluate('MSASLayout.stats()')

    def rect(self, sel):
        return self.page.locator(sel).bounding_box()


class Layouts(Base):
    def test_b1_menu_switches_between_one_and_two_charts(self):
        page = self.open('1')
        self.assertEqual(page.locator('#pane2').count(), 0)
        full = self.rect('#chart')['width']
        page.click('#layoutMenu')
        self.assertEqual(page.get_attribute('#layoutMenu', 'aria-expanded'), 'true')
        self.assertTrue(page.locator('#syncSymbol').is_disabled(), 'sync needs two charts')
        page.click('[data-layout="2v"]')
        page.wait_for_function(READY)
        a, b = self.rect('.chart-panel'), self.rect('#pane2')
        self.assertAlmostEqual(a['width'], b['width'], delta=2)
        self.assertAlmostEqual(a['y'], b['y'], delta=1)
        self.assertGreaterEqual(b['x'], a['x'] + a['width'])
        for i in ('datasetSelect', 'dataTimeframe', 'scrubber', 'play', 'next'):
            self.assertTrue(self.p2.locator('#' + i).is_visible(), i)
        self.assertEqual(self.info(self.p2)['id'], self.info(page)['id'], 'the second chart starts with the same instrument')
        frame = self.p2
        page.click('[data-layout="2h"]')
        page.wait_for_timeout(200)
        a, b = self.rect('.chart-panel'), self.rect('#pane2')
        self.assertAlmostEqual(a['height'], b['height'], delta=2)
        self.assertGreaterEqual(b['y'], a['y'] + a['height'])
        self.assertIs(self.p2, frame, 'left/right -> top/bottom must not reload chart 2')
        self.assertEqual(page.evaluate('MSASLayout.state().layout'), '2h')
        page.click('[data-layout="1"]')
        page.wait_for_timeout(200)
        self.assertEqual(page.locator('#pane2').count(), 0)
        self.assertAlmostEqual(self.rect('#chart')['width'], full, delta=1)
        page.keyboard.press('Escape')
        self.assertFalse(page.locator('#layoutPanel').is_visible())
        self.assertEqual(page.evaluate('document.activeElement.id'), 'layoutMenu')

    def test_b1_chart_two_has_no_menu_and_cannot_nest(self):
        self.open('2v')
        self.assertEqual(self.p2.locator('#layoutMenu').count() + self.p2.locator('#layoutPanel').count() + self.p2.locator('iframe').count(), 0)
        self.p2.evaluate("MSASLayout.setLayout('2h')")
        self.page.wait_for_timeout(200)
        self.assertEqual(len(self.page.frames), 2)

    def test_b2_divider_mouse_keyboard_double_click(self):
        for layout, axis in (('2v', 'x'), ('2h', 'y')):
            with self.subTest(layout=layout):
                page = self.open(layout)
                ratio = lambda: page.evaluate('MSASLayout.state().ratio')
                d = self.rect('#paneDivider')
                cx, cy = d['x'] + d['width'] / 2, d['y'] + d['height'] / 2
                size = self.rect('.chart-panel')['width' if axis == 'x' else 'height']
                move = lambda v: (cx + v, cy) if axis == 'x' else (cx, cy + v)
                page.mouse.move(cx, cy)
                page.mouse.down()
                page.mouse.move(*move(size * .3), steps=12)              # over chart 2: the frame must not swallow the drag
                page.wait_for_timeout(60)
                self.assertEqual(page.evaluate("getComputedStyle(document.getElementById('pane2')).pointerEvents"), 'none')
                page.mouse.up()
                page.wait_for_timeout(100)
                self.assertAlmostEqual(ratio(), 65, delta=.6)
                a, b = self.rect('.chart-panel'), self.rect('#pane2')
                k = 'width' if axis == 'x' else 'height'
                self.assertAlmostEqual(a[k] / (a[k] + b[k]) * 100, 65, delta=1)
                page.mouse.move(*move(size * -.5), steps=4)                # released: moving on changes nothing
                self.assertAlmostEqual(ratio(), 65, delta=.6)
                page.focus('#paneDivider')
                cur = self.close(page)['view']
                fwd, back = ('ArrowRight', 'ArrowLeft') if axis == 'x' else ('ArrowDown', 'ArrowUp')
                r0 = ratio()
                page.keyboard.press(back)
                self.assertAlmostEqual(ratio(), r0 - 2, places=5)
                page.keyboard.press('Shift+' + fwd)
                self.assertAlmostEqual(ratio(), r0 + 8, places=5)
                page.keyboard.press('Home')
                self.assertEqual(ratio(), 20)
                page.keyboard.press(back)
                self.assertEqual(ratio(), 20)
                page.keyboard.press('End')
                self.assertEqual(ratio(), 80)
                self.assertEqual(page.get_attribute('#paneDivider', 'aria-valuenow'), '80')
                self.assertEqual(self.close(page)['view'], cur, 'arrow keys on the divider moved the replay')
                d = self.rect('#paneDivider')
                page.mouse.dblclick(d['x'] + d['width'] / 2, d['y'] + d['height'] / 2)
                self.assertEqual(ratio(), 50)
                self.assertEqual(page.errs, [])

    def test_b2_divider_touch(self):
        page = self.open('2v', touch=True)
        d = self.rect('#paneDivider')
        x, y = d['x'] + 4, d['y'] + 200
        cdp = page.context.new_cdp_session(page)
        send = lambda kind, px: cdp.send('Input.dispatchTouchEvent', {'type': kind, 'touchPoints': [] if px is None else [{'x': px, 'y': y}]})
        send('touchStart', x)
        for i in range(1, 9):
            send('touchMove', x - 25 * i)
        send('touchEnd', None)
        page.wait_for_timeout(150)
        self.assertLess(page.evaluate('MSASLayout.state().ratio'), 40)

    def test_b9_survives_a_reload_and_corrupt_storage(self):
        page = self.open('2v')
        page.focus('#paneDivider')
        page.keyboard.press('Shift+ArrowRight')
        self.switch('Crosshair')
        self.p2.select_option('#datasetSelect', IDS['b'])
        self.p2.wait_for_function("id=>MSASStudio.datasetId()===id", arg=IDS['b'])
        self.p2.select_option('#dataTimeframe', 'H4')
        self.p2.wait_for_function("MSASStudio.pane.info().tf==='H4'")
        page.wait_for_timeout(200)
        page.reload(wait_until='domcontentloaded')
        self.assertEqual(page.evaluate("[document.documentElement.dataset.layout,document.documentElement.style.getPropertyValue('--pa')]"), ['2v', '60fr'], 'set before the charts load')
        page.wait_for_function(READY)
        self.assertEqual(page.evaluate('MSASLayout.state()'), {'layout': '2v', 'ratio': 60, 'active': 1, 'sync': {'symbol': False, 'interval': False, 'crosshair': True, 'range': False}})
        self.assertEqual([self.info(self.p2)[k] for k in ('id', 'tf')], [IDS['b'], 'H4'])
        self.assertEqual([self.info(page)[k] for k in ('id', 'tf')], [IDS['a'], 'M15'])
        for raw in ('{', '{"layout":"9x","ratio":"a","sync":7,"pane2":{"id":"<img src=x>"}}', '{"layout":"2v","ratio":1e99,"pane2":{"id":"%s"}}' % ('f' * 32)):
            page.evaluate("r=>localStorage.setItem('msas.layout.v1',r)", raw)
            page.errs.clear()
            page.reload(wait_until='networkidle')
            page.wait_for_function('MSASStudio.pane.candles().length>0')
            if '2v' in raw:                                      # chart 2 falls back to the sample when its dataset is gone
                page.wait_for_function(READY)
                self.assertEqual(self.info(self.p2)['id'], 'btcusd-sample')
                self.assertEqual(page.evaluate('MSASLayout.state().ratio'), 80)
                page.errs[:] = [e for e in page.errs if '404' not in e]     # the browser logs the missing dataset request
            else:
                self.assertEqual(page.evaluate('MSASLayout.state().layout'), '1')
            self.assertEqual(page.errs, [])

    def test_b10_fits_1366x768_and_stacks_when_narrow(self):
        for lang in ('en', 'vi'):
            for layout, (w, h) in (('2v', (1366, 768)), ('2h', (1366, 768)), ('2v', (1920, 1080)), ('2v', (880, 900)), ('2v', (820, 1000)), ('2v', (390, 844))):
                with self.subTest(layout=layout, w=w, lang=lang):
                    page = self.open(layout, w=w, h=h, extra=f"localStorage.setItem('msas-ui-language','{lang}');")
                    self.assertEqual(page.evaluate('document.documentElement.scrollWidth<=innerWidth'), True)
                    a, b = self.rect('.chart-panel'), self.rect('#pane2')
                    if w > 900 and layout == '2v':
                        self.assertGreaterEqual(b['x'], a['x'] + a['width'])
                    else:
                        self.assertGreaterEqual(b['y'], a['y'] + a['height'])
                        self.assertEqual(page.get_attribute('#paneDivider', 'aria-orientation'), 'horizontal')
                    self.assertEqual(page.evaluate('MSASLayout.state().layout'), layout, 'the saved choice is kept')
                    for f in (page, self.p2):
                        self.assertGreater(f.evaluate("document.getElementById('chart').getBoundingClientRect().height"), 140)
                        cut = f.evaluate("""()=>[...document.querySelectorAll('#replayDock button,#replayDock select,#replayDock input,#datasetSelect,#dataTimeframe,.chart-tools button')]
                          .filter(e=>{const r=e.getBoundingClientRect();return r.width&&(r.left<-1||r.right>innerWidth+1||document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)!==e&&r.top<innerHeight&&r.bottom>0&&!e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)));}).map(e=>e.id)""")
                        self.assertEqual(cut, [], 'controls cut off or covered')
                    if w == 1366:
                        self.assertLessEqual(b['y'] + b['height'], h + 1)
                    self.assertEqual(self.p2.evaluate('document.documentElement.lang'), lang)
                    self.assertEqual(self.p2.locator('#play').inner_text(), 'Phát' if lang == 'vi' else 'Play')
                    self.assertEqual(page.errs, [])

    def test_b11_keys_act_on_the_active_chart_only(self):
        page = self.open('2v', b=('b', 'H1'), index=100)
        self.goto(self.p2, 200)
        cur = lambda: (page.evaluate('MSASStudio.pane.cursor()'), self.p2.evaluate('MSASStudio.pane.cursor()'))
        # Two frames later: reduced motion turns every style change into a 0.01 ms transition, whose first computed value is still the old one.
        outline = lambda sel: page.evaluate("s=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(getComputedStyle(document.querySelector(s),'::after').boxShadow))))", sel)
        size = self.rect('#chart')
        page.mouse.click(*self.point(self.p2, 195))
        page.wait_for_function('MSASLayout.state().active===2')
        self.assertIn('2px', outline('.pane-frame'))
        self.assertNotIn('2px', outline('.chart-panel'))
        self.assertEqual(self.rect('#chart'), size, 'the outline must not resize the canvas')
        c0 = cur()
        page.keyboard.press('ArrowRight')
        page.wait_for_timeout(100)
        self.assertEqual(cur(), (c0[0], c0[1] + 1))
        page.mouse.click(*self.point(page, 95))
        page.wait_for_function('MSASLayout.state().active===1')
        self.assertIn('2px', outline('.chart-panel'))
        c0 = cur()
        page.keyboard.press('ArrowLeft')
        page.wait_for_timeout(100)
        self.assertEqual(cur(), (c0[0] - 1, c0[1]))
        page.mouse.click(*self.point(self.p2, 190))           # chart 2 active -> use the menu -> the keyboard returns to chart 2
        page.wait_for_function('MSASLayout.state().active===2')
        self.switch('Crosshair')
        self.assertEqual(page.evaluate('MSASLayout.state().active'), 2)
        c0 = cur()
        page.keyboard.press('ArrowRight')
        page.wait_for_timeout(100)
        self.assertEqual(cur(), (c0[0], c0[1] + 1))

    def test_b11_a_late_message_never_undoes_the_newer_click(self):
        page = self.open('2v', b=('b', 'H1'), index=100)
        page.mouse.click(*self.point(self.p2, 30))
        page.wait_for_function('MSASLayout.state().active===2')
        page.mouse.click(*self.point(page, 95))
        self.p2.evaluate("parent.postMessage({msas:'pane',v:%d,type:'active'},location.origin)" % page.evaluate('MSASLayoutCore.V'))   # sent before that click, arrives after it
        page.wait_for_timeout(150)
        self.assertEqual(page.evaluate('[MSASLayout.state().active,document.documentElement.dataset.active]'), [1, '1'])

    def test_b11_reversal_notice_once_per_series(self):
        page = self.open('2v')
        find = """()=>{const n=MSASStudio.pane.candles().length;for(let i=1;i<n;i++){const r=MarketStructureEngine.analyzePrefix(MSASStudio.pane.candles(),i);
          if(AdvancedStructureEngine.analyzeAdvancedPrefix(MSASStudio.pane.candles(),i,r,MSASSettings.structure.policy()).events.some(e=>e.at===i&&e.kind==='major_reversal'))return i;}return -1;}"""
        i = page.evaluate(find)
        self.assertGreater(i, 1)
        said = lambda f: f.locator('#railLive').inner_text()
        for f in (page, self.p2):
            self.goto(f, i - 1)
            f.evaluate("document.getElementById('next').click()")
            page.wait_for_timeout(150)
        self.assertIn('MSS', said(page))
        self.assertEqual(said(self.p2), '', 'same series: chart 1 already said it')
        H.load_dataset(self.p2, IDS['b'])
        i = self.p2.evaluate(find)
        self.assertGreater(i, 1)
        self.goto(self.p2, i - 1)
        self.p2.evaluate("document.getElementById('next').click()")
        page.wait_for_timeout(150)
        self.assertIn('MSS', said(self.p2), 'another series speaks for itself')

    def test_chart_two_follows_host_settings_and_never_writes_them(self):
        page = self.open('2v', extra="localStorage.setItem('msas.feedCollapsed','0');")
        keys = "()=>Object.fromEntries(['msas.feedCollapsed','msas-ui-language','msas.prefs.v1','msas.structure.v1','msas.layout.v1'].map(k=>[k,localStorage.getItem(k)]))"
        before = page.evaluate(keys)
        self.assertEqual(before['msas.feedCollapsed'], '0')
        page.mouse.click(*self.point(self.p2, 10))
        page.keyboard.press('e')
        self.goto(self.p2, 30)
        self.assertEqual(page.evaluate(keys), before)
        page.select_option('#languageSelect', 'vi')
        self.p2.wait_for_function("document.documentElement.lang==='vi'")
        self.assertEqual(page.evaluate(keys), {**before, 'msas-ui-language': 'vi'})
        page.click('#toggleInside')
        want = page.evaluate('MSASSettings.layers.inside')
        self.p2.wait_for_function('w=>MSASSettings.layers.inside===w', arg=want)
        page.evaluate('MSASSettings.structure.set(5,150)')
        self.p2.wait_for_function('MSASSettings.structure.get().maxPct===150')
        self.assertEqual(self.p2.evaluate('MSASStudio.snapshot().analysis.advanced.policy.deltaMax'), 1.5)
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('msas.structure.v1')")), {'v': 1, 'minPct': 5, 'maxPct': 150})


class Frames(Base):
    def test_b4_h4_from_closed_m15(self):
        page = self.open('1')
        H.load_dataset(page, IDS['a'], 500)
        t0 = self.close(page)['close']
        page.select_option('#dataTimeframe', 'H4')
        page.wait_for_function("MSASStudio.pane.info().tf==='H4'")
        got = page.evaluate("MSASStudio.pane.candles().map(c=>[c.time,c.open,c.high,c.low,c.close,c.volume])")
        self.assertEqual(got, h4_oracle(A))
        self.assertEqual(len(got), 62, 'the running H4 candle is not shown as closed')
        c = self.close(page)['close']
        self.assertLessEqual(c, t0)
        self.assertGreater(c + 240 * MIN, t0, 'the replay moved away from its moment')
        self.assertEqual(page.evaluate('MSASStudio.datasetId()'), IDS['a'] + '@H4')
        self.assertEqual(page.evaluate('MSASDraw.state().key'), IDS['a'] + '@H4', 'drawings of the two timeframes are separate')
        self.assertIn('M15', page.locator('#frameNote').inner_text())
        end = page.evaluate("()=>{const s=MSASStudio.snapshot();return s.analysis.advanced.external.trend;}")
        self.assertIn(end, ('up', 'down', 'unknown'))
        page.select_option('#dataTimeframe', 'M15')
        page.wait_for_function("MSASStudio.pane.info().tf==='M15'")
        page.evaluate("()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")       # the drawings change with the next drawn frame
        self.assertEqual(page.evaluate('[MSASStudio.datasetId(),MSASDraw.state().key]'), [IDS['a']] * 2)

    def test_b4_missing_candle_is_reported_and_impossible_frames_are_not_offered(self):
        page = self.open('1')
        opts = "[...document.querySelectorAll('#dataTimeframe option')].map(o=>[o.value,o.disabled])"
        H.load_dataset(page, IDS['hole'], 100)
        self.assertEqual(page.evaluate(opts), [['M15', False], ['M30', False], ['H1', False], ['H2', False], ['H4', False], ['H6', False], ['H12', False], ['D1', False], ['W1', True]])
        page.select_option('#dataTimeframe', 'H4')
        page.wait_for_function("MSASStudio.pane.info().tf==='H4'")
        self.assertEqual(page.locator('#frameNote').inner_text(), 'from M15 · 2 missing')
        page.select_option('#datasetSelect', IDS['b'])
        page.wait_for_function("id=>MSASStudio.pane.info().id===id", arg=IDS['b'])   # keeps H4 for the next instrument, as far as it can
        self.assertEqual(page.evaluate(opts)[0][0], 'H1')
        self.assertEqual(self.info(page)['tf'], 'H4')
        page.select_option('#dataTimeframe', 'H1')
        H.load_dataset(page, 'btcusd-sample', 20)
        self.assertEqual([o for o in page.evaluate(opts) if o[1]], [['H12', True], ['D1', True], ['W1', True]])

    def test_b3_b4_two_instruments_and_two_timeframes(self):
        page = self.open('2v', a=('a', 'M15'), b=('a', 'H4'), index=400)
        self.assertEqual([self.info(f)['tf'] for f in (page, self.p2)], ['M15', 'H4'])
        self.p2.select_option('#datasetSelect', IDS['b'])
        self.p2.wait_for_function("id=>MSASStudio.pane.info().id===id", arg=IDS['b'])
        page.wait_for_timeout(400)                               # time for an unwanted message to arrive
        self.assertEqual([self.info(page)[k] for k in ('id', 'tf')], [IDS['a'], 'M15'], 'chart 1 is independent')
        self.assertEqual(page.evaluate('MSASStudio.pane.cursor()'), 400)
        page.select_option('#dataTimeframe', 'H1')
        page.wait_for_function("MSASStudio.pane.info().tf==='H1'")
        page.wait_for_timeout(400)                               # time for an unwanted message to arrive
        self.assertEqual([self.info(self.p2)[k] for k in ('id', 'tf')], [IDS['b'], 'H4'], 'chart 2 is independent')

    def test_imports_reach_the_list_of_chart_two(self):
        page = self.open('2v')
        page.set_input_files('#csvFile', {'name': 'fresh.csv', 'mimeType': 'text/csv', 'buffer': csv(rows(60))})
        page.wait_for_function("MSASStudio.pane.candles().length===60")
        new = page.evaluate('MSASStudio.datasetId()')
        self.p2.wait_for_function("id=>[...document.getElementById('datasetSelect').options].some(o=>o.value===id)", arg=new)
        page.once('dialog', lambda d: d.accept())
        page.click('#removeData')
        self.p2.wait_for_function("id=>![...document.getElementById('datasetSelect').options].some(o=>o.value===id)", arg=new)


class Sync(Base):
    def both(self):
        return [[self.info(f)[k] for k in ('id', 'tf')] for f in (self.page, self.p2)]

    def test_b5_symbol_alone(self):
        page = self.open('2v', a=('a', 'M15'), b=('b', 'H4'))
        self.switch('Symbol')
        self.p2.wait_for_function("id=>MSASStudio.pane.info().id===id", arg=IDS['a'])
        self.assertEqual(self.both(), [[IDS['a'], 'M15'], [IDS['a'], 'H4']], 'turning it on takes the active chart; the timeframe stays')
        self.p2.select_option('#datasetSelect', IDS['hole'])
        page.wait_for_function("id=>MSASStudio.pane.info().id===id", arg=IDS['hole'])
        page.wait_for_timeout(300)
        self.assertEqual(self.both(), [[IDS['hole'], 'M15'], [IDS['hole'], 'H4']])
        self.assertEqual((self.stats(page)['sent'].get('open'), self.stats(self.p2)['sent'].get('open')), (1, 1), 'one request each way, no echo')
        page.select_option('#dataTimeframe', 'H1')
        page.wait_for_timeout(300)
        self.assertEqual(self.both()[1][1], 'H4', 'Interval is off')

    def test_b8_symbol_sync_is_one_message_and_keeps_the_moment_of_the_other_chart(self):
        page = self.open('2v', a=('a', 'M15'), b=('a', 'M15'), index=300)
        self.goto(self.p2, 150)
        self.switch('Symbol')
        page.wait_for_timeout(300)
        view = lambda f: f.evaluate('MSASStudio.pane.view().cursor')
        s0, c0, moment = self.stats(page)['sent'], self.stats(self.p2)['sent'], view(self.p2)
        page.select_option('#datasetSelect', IDS['hole'])
        self.p2.wait_for_function("id=>MSASStudio.pane.info().id===id", arg=IDS['hole'])
        page.wait_for_timeout(300)
        s1, c1 = self.stats(page)['sent'], self.stats(self.p2)['sent']
        diff = lambda a, b: {k: b.get(k, 0) - a.get(k, 0) for k in ('open', 'range', 'want', 'push')}
        self.assertEqual((diff(s0, s1), diff(c0, c1)), ({'open': 1, 'range': 0, 'want': 0, 'push': 0}, {'open': 0, 'range': 0, 'want': 0, 'push': 0}))
        self.assertEqual(view(self.p2), moment, 'Range is off: chart 2 keeps its own moment')

    def test_b5_interval_alone_and_unavailable_interval_is_said(self):
        page = self.open('2v', a=('a', 'M15'), b=('b', 'H1'))
        self.switch('Interval')
        page.wait_for_timeout(300)
        self.assertEqual(self.both(), [[IDS['a'], 'M15'], [IDS['b'], 'H1']], 'H1 data has no M15')
        self.assertIn('M15', self.p2.locator('#importToast').inner_text())
        page.select_option('#dataTimeframe', 'H4')
        self.p2.wait_for_function("MSASStudio.pane.info().tf==='H4'")
        self.p2.select_option('#dataTimeframe', 'D1')
        page.wait_for_function("MSASStudio.pane.info().tf==='D1'")
        page.wait_for_timeout(300)
        self.assertEqual(self.both(), [[IDS['a'], 'D1'], [IDS['b'], 'D1']])
        self.assertEqual(self.stats(self.p2)['sent'].get('open'), 1)

    def test_b5_interval_sync_goes_on_after_a_timeframe_the_other_chart_cannot_show(self):
        page = self.open('2v', a=('a', 'H1'), b=('b', 'H1'), sync=('interval',))
        page.select_option('#dataTimeframe', 'M30')                             # chart 2 has H1 data: refused there
        self.p2.wait_for_selector('#importToast:has-text("M30")')
        page.wait_for_timeout(300)
        self.p2.select_option('#dataTimeframe', 'H4')                           # now the user acts on chart 2: chart 1 must follow
        page.wait_for_function("MSASStudio.pane.info().tf==='H4'", timeout=5000)
        self.assertEqual(self.both(), [[IDS['a'], 'H4'], [IDS['b'], 'H4']])

    def test_b6_crosshair_marks_the_candle_that_contains_the_instant(self):
        page = self.open('2v', a=('a', 'M15'), b=('a', 'H4'), index=640)
        self.goto(self.p2, 39)
        self.switch('Crosshair')
        time_of = "()=>{const e=document.getElementById('syncCross');return !e||e.hidden?null:MSASStudio.pane.candles()[+e.dataset.index].time.slice(0,16);}"
        for i in (605, 615, 639):
            page.mouse.move(*self.point(page, i))
            page.wait_for_timeout(80)
            want = START + timedelta(minutes=i * 15 // 240 * 240)
            self.assertEqual(self.p2.evaluate(time_of), f'{want:%Y-%m-%d %H:%M}')
        x = self.p2.evaluate("()=>{const e=document.getElementById('syncCross').getBoundingClientRect(),g=MSASStudio.pane.geo(),b=document.getElementById('chart').getBoundingClientRect();return [e.x+e.width/2-b.x,g.xAt(39)];}")
        self.assertAlmostEqual(x[0], x[1], delta=.6)
        page.mouse.move(*self.point(page, 640))                  # M15 candle 640 opens a new H4 candle that has not closed
        page.wait_for_timeout(80)
        self.assertIsNone(self.p2.evaluate(time_of), 'no candle there = no mark')
        page.mouse.move(*self.point(self.p2, 38))                # the other way round: H4 open -> the M15 candle that opens then
        page.wait_for_timeout(100)
        self.assertEqual(page.evaluate(time_of), f'{START + timedelta(hours=152):%Y-%m-%d %H:%M}')
        self.assertIsNone(self.p2.evaluate(time_of), 'the mark of chart 1 was cleared when the mouse left it')
        page.mouse.move(5, 5)
        page.wait_for_timeout(100)
        self.assertIsNone(page.evaluate(time_of))
        page.mouse.move(*self.point(page, 620))
        page.wait_for_timeout(80)
        self.assertIsNotNone(self.p2.evaluate(time_of))
        page.evaluate("MSASLayout.setSync('crosshair',false)")
        page.wait_for_timeout(100)
        self.assertIsNone(self.p2.evaluate(time_of))

    RECORD = """()=>{window.__f=[];const L=MSASLayout.drawn;MSASLayout.drawn=()=>{L();
      const me=MSASStudio.pane,peer=(window.parent===window?document.getElementById('pane2').contentWindow:window.parent).MSASStudio.pane,s=w=>w.times().close[w.cursor()];
      window.__f.push([s(me),s(peer),document.documentElement.dataset.cover||'']);};}"""

    def test_b7_replay_never_looks_ahead(self):
        for b in (('a', 'H4'), ('b', 'H1')):
            with self.subTest(b=b):
                page = self.open('2v', sync=('range',), a=('a', 'M15'), b=b, index=200)
                self.p2.evaluate(self.RECORD)
                step = {'H4': 240, 'H1': 60}[b[1]] * MIN
                t0 = int(START.timestamp() * 1000)
                want = lambda close: t0 + (close - t0) // step * step
                page.focus('#chart')
                for key in ['ArrowRight'] * 36 + ['ArrowLeft'] * 20:
                    page.keyboard.press(key)
                    page.wait_for_timeout(30)
                    h, c = self.close(page), self.close(self.p2)
                    self.assertEqual(c['close'], want(h['close']))
                before = page.evaluate('MSASStudio.pane.cursor()')
                page.mouse.click(*self.point(page, before))      # Feedback 5, F2: a click moves nothing
                page.wait_for_timeout(150)
                self.assertEqual(page.evaluate('MSASStudio.pane.cursor()'), before)
                self.goto(page, 185)                             # seek in replay
                self.assertEqual(page.evaluate('MSASStudio.pane.cursor()'), 185)
                self.assertEqual(self.close(self.p2)['close'], want(self.close(page)['close']))
                page.select_option('#speed', '8')
                page.click('#play')
                page.wait_for_timeout(2500)
                page.click('#play')
                page.wait_for_timeout(150)
                frames = self.p2.evaluate('window.__f')
                self.assertGreater(len(frames), 20)
                bad = [f for f in frames if f[0] > f[1] and not f[2]]
                self.assertEqual(bad, [], 'chart 2 drew a candle that closes after the cursor candle of chart 1')
                self.goto(page, 1)                               # 00:30: nothing of chart 2 has closed yet
                self.assertEqual(self.close(self.p2)['cover'], 'none')
                self.assertEqual(self.p2.evaluate("getComputedStyle(document.getElementById('chart')).visibility"), 'hidden')
                self.assertTrue(self.p2.locator('#rangeCover').is_visible())
                self.goto(page, 300)
                self.assertEqual(self.close(self.p2)['cover'], '')
                self.assertEqual(page.errs, [])

    def test_b7_timeframe_change_before_the_first_close_keeps_the_moment(self):
        t0 = int(START.timestamp() * 1000)
        for sync in (('range',), ('range', 'interval')):
            for who in (0, 1):
                with self.subTest(sync=sync, who=who):
                    page = self.open('2v', sync=sync, index=1)                  # the 2nd M15 candle closes at 00:30
                    me, other = (page, self.p2) if who == 0 else (self.p2, page)
                    self.assertEqual(self.close(other)['close'], t0 + 30 * MIN)
                    me.select_option('#dataTimeframe', 'H4')
                    me.wait_for_function("MSASStudio.pane.info().tf==='H4'")
                    page.wait_for_timeout(500)
                    self.assertEqual(self.close(me)['cover'], 'none', 'no H4 candle has closed at 00:30')
                    if 'interval' in sync:
                        self.assertEqual((self.info(other)['tf'], self.close(other)['cover']), ('H4', 'none'))
                    else:
                        self.assertEqual((self.close(other)['close'], self.close(other)['cover']), (t0 + 30 * MIN, ''))
                    me.locator('#zoomIn').click()                               # working in the covered chart moves no time
                    page.wait_for_timeout(200)
                    self.assertEqual(self.close(me)['cover'], 'none')
                    me.select_option('#dataTimeframe', 'M30')                   # back to a timeframe that has a candle: same moment
                    me.wait_for_function("MSASStudio.pane.info().tf==='M30'")
                    page.wait_for_timeout(500)
                    self.assertEqual([self.close(f)['close'] for f in (me, other)], [t0 + 30 * MIN] * 2)
                    self.assertEqual([self.close(f)['cover'] for f in (me, other)], ['', ''])
                    me.select_option('#dataTimeframe', 'H4')
                    me.wait_for_function("MSASStudio.pane.info().tf==='H4'")
                    page.wait_for_timeout(400)
                    me.evaluate("document.getElementById('next').click()")      # an own step goes to the FIRST closed candle
                    page.wait_for_timeout(300)
                    self.assertEqual([self.close(f)['close'] for f in (me, other)], [t0 + 240 * MIN] * 2)
                    self.assertEqual(page.errs, [])

    def test_b4_timeframe_change_before_the_first_close_is_said_without_sync(self):
        page = self.open('2v', index=1)
        page.select_option('#dataTimeframe', 'H4')
        page.wait_for_function("MSASStudio.pane.info().tf==='H4'")
        self.assertIn('No H4 candle had closed yet', page.locator('#importToast').inner_text())
        self.assertEqual(self.p2.evaluate('MSASStudio.pane.cursor()'), 15)

    def test_b7_covered_chart_never_gives_its_time_away(self):
        t0 = int(START.timestamp() * 1000)
        page = self.open('2v', sync=('range',), b=('a', 'H4'), index=1)
        self.assertEqual(self.close(self.p2)['cover'], 'none')
        page.select_option('#dataTimeframe', 'M30')                             # chart 1 asks chart 2 for the time: it has none to give
        page.wait_for_function("MSASStudio.pane.info().tf==='M30'")
        page.wait_for_timeout(500)
        self.assertEqual((self.close(page)['close'], self.close(page)['cover'], self.close(self.p2)['cover']), (t0 + 30 * MIN, '', 'none'))
        page.evaluate("MSASLayout.setSync('range',false)")
        page.wait_for_timeout(200)
        self.assertEqual(self.close(self.p2)['cover'], '')
        self.assertIn('No H4 candle had closed yet', self.p2.locator('#importToast').inner_text())

    def test_b7_range_off_keeps_the_replay_cursors_independent(self):
        page = self.open('2v', sync=('symbol', 'interval', 'crosshair'), a=('a', 'M15'), index=500)
        self.goto(self.p2, 60)
        page.focus('#chart')
        for _ in range(3):
            page.keyboard.press('ArrowRight')
        page.wait_for_timeout(200)
        cur = lambda: [f.evaluate('MSASStudio.pane.cursor()') for f in (page, self.p2)]
        self.assertEqual(cur(), [503, 60])
        self.goto(self.p2, 90)
        self.assertEqual(cur(), [503, 90])
        self.assertEqual([self.stats(f)['sent'].get('range', 0) for f in (page, self.p2)], [0, 0])

    def test_b7_same_span_zoom_and_pan_both_ways(self):
        page = self.open('2v', sync=('range',), a=('a', 'H1'), b=('a', 'M15'), index=200)
        def spans(tol):
            a, b = self.close(page)['view'], self.close(self.p2)['view']
            self.assertAlmostEqual(a['from'], b['from'], delta=tol)
            self.assertAlmostEqual(a['to'], b['to'], delta=tol)
        spans(60 * MIN)
        page.mouse.move(*self.point(page, 185))
        for _ in range(3):
            page.mouse.wheel(0, 100)
            page.wait_for_timeout(80)
        spans(60 * MIN)
        self.assertGreater(self.close(self.p2)['view']['slots'], 200, 'H1 beside M15 needs more than the 200-bar limit of the wheel')
        x, y = self.point(page, 180)
        U.drag(page, x, y, 200, 0)
        page.wait_for_timeout(200)
        spans(60 * MIN)
        self.assertLess(self.close(page)['view']['to'], self.close(page)['view']['cursor'])
        x, y = self.point(self.p2, self.p2.evaluate('Math.round(MSASStudio.pane.geo().first+MSASStudio.pane.geo().count/2)'))
        U.drag(page, x, y, -120, 0)
        page.wait_for_timeout(200)
        spans(61 * MIN)

    def test_b7_limited_range_is_said(self):
        self.open('2v', sync=('range',), a=('a', 'M15'), b=('a', 'H4'), index=640)
        c, h = self.close(self.p2), self.close(self.page)
        self.assertEqual(c['view']['slots'], 8)
        self.assertEqual(c['close'], h['close'] - 15 * MIN)
        self.assertTrue(self.p2.locator('#rangeNote').is_visible())

    def test_b7_no_common_time_covers_chart_two_until_sync_ends(self):
        page = self.open('2v', a=('a', 'M15'), b=('late', 'M15'), index=300)
        self.switch('Range')
        self.assertEqual(self.close(self.p2)['cover'], 'none')
        self.switch('Range')
        self.assertEqual(self.close(self.p2)['cover'], '')
        self.assertTrue(self.p2.locator('#chart').is_visible())
        self.assertEqual(page.evaluate('MSASStudio.pane.cursor()'), 300)

    def test_b8_one_action_one_update_no_ping_pong(self):
        page = self.open('2v', sync=('crosshair', 'range'), a=('a', 'M15'), b=('a', 'H1'), index=300)
        s0, c0 = self.stats(page)['sent'], self.stats(self.p2)['sent']
        page.focus('#chart')
        page.keyboard.press('ArrowRight')
        page.wait_for_timeout(300)
        s1, c1 = self.stats(page)['sent'], self.stats(self.p2)['sent']
        self.assertEqual(s1['range'] - s0.get('range', 0), 1, 'one step, one message')
        self.assertEqual(c1.get('range', 0), c0.get('range', 0), 'chart 2 answered back')
        page.evaluate("()=>{window.__n=0;const f=()=>{window.__n++;requestAnimationFrame(f);};requestAnimationFrame(f);}")
        a, b = self.point(page, 265), self.point(page, 299)
        n0 = page.evaluate('window.__n')
        for k in range(12):
            page.mouse.move(*(b if k % 2 else a), steps=40)
        page.wait_for_timeout(300)
        frames, s2, c2 = page.evaluate('window.__n') - n0, self.stats(page)['sent'], self.stats(self.p2)['sent']
        sent = s2['cross'] - s1.get('cross', 0)
        self.assertGreater(sent, 5)
        self.assertLessEqual(sent, frames + 1, 'more than one crosshair message per frame')
        self.assertEqual(c2, c1, 'chart 2 sent something while the mouse was in chart 1')
        self.assertEqual(s2['range'], s1['range'], 'the crosshair moved the range')
        U.drag(page, *self.point(page, 290), 250, 0, steps=30)
        page.wait_for_timeout(300)
        self.assertGreater(self.stats(page)['sent']['range'], s2['range'])
        self.assertEqual(self.stats(self.p2)['sent'].get('range', 0), c0.get('range', 0))
        still = (self.stats(page), self.stats(self.p2))
        page.mouse.move(5, 5)
        page.wait_for_timeout(700)
        self.assertEqual(self.stats(page)['sent']['range'], still[0]['sent']['range'], 'messages at rest')

    def test_b6_a_resting_pointer_marks_what_is_under_it_after_the_chart_moved(self):
        page = self.open('2v', sync=('crosshair',), a=('a', 'M15'), b=('a', 'M15'), index=640)
        self.goto(self.p2, 640)
        mark = lambda: self.p2.evaluate("()=>{const e=document.getElementById('syncCross');return !e||e.hidden?null:+e.dataset.index;}")
        self.p2.focus('#chart')
        for _ in range(8):                                                      # chart 2 shows enough history for every step below
            page.keyboard.press('-')
        page.focus('#chart')
        page.wait_for_timeout(200)
        px, py = map(round, self.point(page, 625))                              # whole pixels, as a mouse event reports them
        page.mouse.move(px, py)
        page.wait_for_timeout(200)
        self.assertEqual(mark(), 625)
        under = "x=>{const g=MSASStudio.pane.geo(),i=Math.floor((x-g.left)/g.step)+g.first;return i<=MSASStudio.pane.cursor()?i:null;}"
        x = px - self.rect('#chart')['x']
        page.mouse.wheel(-90, 0)                                                # pans by some candles
        page.wait_for_timeout(300)
        self.assertNotEqual(page.evaluate(under, x), 625, 'the test needs another candle under the pointer')
        self.assertEqual(mark(), page.evaluate(under, x))
        seen = {mark()}
        for _ in range(6):
            page.mouse.wheel(0, 100)
            page.wait_for_timeout(200)
            self.assertEqual(mark(), page.evaluate(under, x))
            seen.add(mark())
        self.assertGreater(len(seen), 1)
        sent = self.stats(page)['sent']['cross']
        page.evaluate('()=>{for(let i=0;i<5;i++)MSASStudio.redraw();}')
        page.wait_for_timeout(300)
        self.assertEqual(self.stats(page)['sent']['cross'], sent, 'a redraw with nothing new must not send')
        page.keyboard.press('ArrowLeft')                                        # a step hides the crosshair of this chart, so also its mark
        page.wait_for_timeout(300)
        self.assertIsNone(mark())
        self.assertEqual(self.stats(self.p2)['sent'].get('cross', 0), 0)

    def test_b7_only_the_next_step_is_adjusted_in_a_covered_chart(self):
        def covered():
            self.goto(page, 1)                                                  # 00:30: no H1 candle had closed
            self.assertEqual((self.close(self.p2)['cover'], self.p2.evaluate('MSASStudio.pane.early()')), ('none', self.close(page)['close']))
        page = self.open('2v', sync=('range',), a=('a', 'M15'), b=('a', 'H1'), index=300)
        covered()
        self.goto(self.p2, 1)                                                   # an absolute choice is taken as it is
        self.assertEqual(self.p2.evaluate('MSASStudio.pane.cursor()'), 1)
        covered()
        self.p2.evaluate("document.getElementById('next').click()")
        page.wait_for_timeout(200)
        self.assertEqual((self.p2.evaluate('MSASStudio.pane.cursor()'), self.close(self.p2)['cover']), (0, ''))
        covered()
        self.p2.evaluate("document.getElementById('prev').click()")             # there is nothing before the first candle
        page.wait_for_timeout(200)
        covered_now = self.close(self.p2)['cover'], self.close(page)['close']
        self.assertEqual(covered_now, ('none', int(START.timestamp() * 1000) + 30 * MIN), 'a step back must not show a later candle')
        self.p2.evaluate("document.getElementById('play').click()")
        self.p2.wait_for_function("MSASStudio.pane.early()===null")
        self.assertEqual(self.p2.evaluate('MSASStudio.pane.cursor()'), 0)

    def test_b5_all_four_together(self):
        page = self.open('2v', a=('a', 'M15'), b=('b', 'H1'), index=600)
        self.switch('Symbol', 'Interval', 'Crosshair', 'Range')
        self.p2.wait_for_function("id=>MSASStudio.datasetId()===id", arg=IDS['a'])
        page.wait_for_timeout(300)
        self.assertEqual(self.both(), [[IDS['a'], 'M15']] * 2)
        same = lambda: self.assertEqual(self.close(page)['view'], self.close(self.p2)['view'])
        same()
        self.p2.select_option('#dataTimeframe', 'H1')
        page.wait_for_function("MSASStudio.pane.info().tf==='H1'")
        page.wait_for_timeout(300)
        same()
        self.p2.select_option('#datasetSelect', IDS['b'])
        page.wait_for_function("id=>MSASStudio.datasetId()===id", arg=IDS['b'])
        page.wait_for_timeout(300)
        same()
        self.assertEqual(self.both(), [[IDS['b'], 'H1']] * 2)
        page.mouse.move(*self.point(self.p2, self.p2.evaluate('MSASStudio.pane.cursor()') - 3))
        page.wait_for_timeout(100)
        self.assertEqual(int(page.get_attribute('#syncCross', 'data-index')), page.evaluate('MSASStudio.pane.cursor()') - 3)
        sent = [self.stats(f)['sent'] for f in (page, self.p2)]
        page.mouse.move(5, 5)
        page.wait_for_timeout(600)
        after = [self.stats(f)['sent'] for f in (page, self.p2)]
        self.assertEqual([{k: v for k, v in x.items() if k != 'cross'} for x in after], [{k: v for k, v in x.items() if k != 'cross'} for x in sent], 'the charts never come to rest')

    def test_unknown_time_zones_are_never_aligned_silently(self):
        page = self.open('2v', a=('a', 'M15'), b=('n1', 'M15'), index=200)
        self.goto(self.p2, 50)
        self.switch('Crosshair', 'Range')
        self.assertEqual(self.p2.evaluate('MSASStudio.pane.cursor()'), 50, 'one zone unknown: nothing is aligned')
        page.mouse.move(*self.point(page, 190))
        page.wait_for_timeout(100)
        self.assertFalse(self.p2.locator('#syncCross').is_visible())
        page.click('#layoutMenu')
        self.assertIn('time zone', page.locator('#syncStatus').inner_text())
        page.keyboard.press('Escape')
        H.load_dataset(page, IDS['n2'])                           # both unknown: aligned by the written clock, and the panel says so
        page.wait_for_timeout(300)
        self.goto(page, 120)
        self.assertEqual(self.close(self.p2)['close'], self.close(page)['close'])
        page.click('#layoutMenu')
        self.assertIn('Neither file states a time zone', page.locator('#syncStatus').inner_text())

    def test_foreign_messages_are_ignored(self):
        page = self.open('2v', index=300)
        bad = {'msas': 'pane', 'v': 1, 'type': 'open', 'id': IDS['b'], 'tf': 'H1', 'from': None}
        page.evaluate('m=>window.postMessage(m,"*")', bad)          # right shape, wrong sender (the page itself)
        self.p2.evaluate('m=>window.postMessage(m,"*")', bad)
        self.p2.evaluate("()=>{for(const m of [null,'x',{msas:'pane',v:1,type:'open',id:'<b>',tf:null},{msas:'pane',v:1,type:'config'}])window.parent.postMessage(m,'*');}")
        page.wait_for_timeout(300)
        self.assertEqual(self.both(), [[IDS['a'], 'M15']] * 2)
        self.assertEqual(self.stats(page)['bad'], 3)


class Future(Base):
    """Empty time right of the newest candle (C5) together with Range sync."""

    def pan(self, frame, slots):
        """Drag the chart by `slots` candles with the mouse; > 0 = towards the future."""
        box, g = frame.locator('#chart').bounding_box(), frame.evaluate('(g=>({l:g.left,w:g.innerW,s:g.step}))(MSASStudio.pane.geo())')
        U.drag(self.page, box['x'] + g['l'] + g['w'] * (.85 if slots > 0 else .15), box['y'] + 130, -slots * g['s'], 0)
        self.page.mouse.move(5, 5)
        self.page.wait_for_timeout(250)

    def ahead(self, frame):
        return frame.evaluate('MSASStudio.viewport().ahead')

    def test_b7_future_space_same_and_other_timeframe_both_ways(self):
        for tf, step in (('M15', 15 * MIN), ('H1', 60 * MIN)):
            with self.subTest(tf=tf):
                page = self.open('2v', sync=('range',), a=('a', 'M15'), b=('a', tf), index=1000)
                end = self.close(page)['close']
                for round_ in range(4):                                     # there and back: no drift
                    self.pan(page, 12)
                    h, c = self.close(page), self.close(self.p2)
                    self.assertEqual((self.ahead(page), h['view']['to']), (12, end + 180 * MIN))
                    self.assertAlmostEqual(c['view']['to'], h['view']['to'], delta=step / 2)
                    self.assertAlmostEqual(c['view']['from'], h['view']['from'], delta=step)
                    self.assertTrue(end - step < c['close'] <= end)
                    self.pan(page, -12)
                    self.assertEqual((self.ahead(page), self.ahead(self.p2)), (0, 0))
                self.assertEqual(self.stats(self.p2)['sent'].get('range', 0), 0, 'chart 2 answered back')
                self.pan(self.p2, 3)
                self.assertEqual(self.ahead(self.p2), 3)
                self.assertAlmostEqual(self.close(page)['view']['to'], self.close(self.p2)['view']['to'], delta=8 * MIN)
                sent = [self.stats(f)['sent']['range'] for f in (page, self.p2)]
                page.wait_for_timeout(600)
                self.assertEqual([self.stats(f)['sent']['range'] for f in (page, self.p2)], sent, 'messages at rest')
                page.focus('#chart')
                page.keyboard.press('ArrowLeft')                            # back into the replay: the empty space goes in both
                page.wait_for_timeout(250)
                self.assertEqual((self.ahead(page), self.ahead(self.p2)), (0, 0))
                self.assertLessEqual(self.close(self.p2)['close'], self.close(page)['close'])
                self.assertEqual(page.errs, [])

    def test_b7_future_space_across_a_weekend_ends_at_the_same_moment(self):
        monday = int((START + timedelta(days=21)).timestamp() * 1000)
        for a, b, slots in (('M15', 'H1', 20), ('H1', 'M15', 5)):               # 3 hours to the Friday close, then 2 hours of the new week
            with self.subTest(a=a, b=b):
                page = self.open('2v', sync=('range',), a=('wk', a), b=('wk', b), index=2000)
                for _ in range(2):
                    self.pan(page, slots)
                    self.assertEqual((self.ahead(page), self.ahead(self.p2)), (slots, 5 if b == 'H1' else 20))
                    self.assertEqual((self.close(page)['view']['to'], self.close(self.p2)['view']['to']), (monday, monday))
                    self.assertFalse(self.p2.locator('#rangeNote').is_visible())
                    self.pan(page, -slots)
                    self.assertEqual((self.ahead(page), self.ahead(self.p2)), (0, 0))

    def test_b7_future_space_stays_local_without_range_sync(self):
        page = self.open('2v', sync=('crosshair',), index=1000)
        self.goto(self.p2, 1000)
        v = self.close(self.p2)['view']
        self.pan(page, 12)
        self.assertEqual((self.ahead(page), self.ahead(self.p2)), (12, 0))
        self.assertEqual(self.close(self.p2)['view'], v)

    def test_b7_future_space_where_the_other_chart_has_more_candles(self):
        page = self.open('2v', sync=('range',), a=('a', 'M15'), b=('b', 'H1'), index=1000)      # b goes on for 450 more hours
        self.assertFalse(self.p2.locator('#rangeNote').is_visible())
        self.pan(page, 12)
        h, c = self.close(page), self.close(self.p2)
        self.assertEqual((self.ahead(page), self.ahead(self.p2)), (12, 3), 'chart 2 shows the same empty 3 hours')
        self.assertLessEqual(c['close'], h['close'])
        self.assertAlmostEqual(c['view']['to'], h['view']['to'], delta=30 * MIN)
        self.p2.focus('#chart')
        self.p2.evaluate("document.getElementById('prev').click()")          # its own replay in the middle of the data: nothing is empty
        page.wait_for_timeout(250)
        self.assertEqual((self.ahead(page), self.ahead(self.p2)), (0, 0))
        self.pan(self.p2, 6)
        self.assertEqual(self.ahead(self.p2), 0, 'a user cannot pan past a replay cursor')


class FirstUse(Base):
    """What a first-time user meets (audit points 1-4)."""

    def second(self, layout='2v'):
        self.page.evaluate("l=>MSASLayout.setLayout(l)", layout)
        self.page.wait_for_function(READY)
        self.page.wait_for_timeout(400)
        return self.p2

    def test_a_new_chart_two_starts_as_a_copy_at_the_same_moment(self):
        page = self.open('1')
        H.load_dataset(page, IDS['a'], 1000)
        p2 = self.second()
        self.assertEqual([self.info(p2)[k] for k in ('id', 'tf')], [IDS['a'], 'M15'])
        self.assertEqual(p2.evaluate('MSASStudio.pane.cursor()'), 1000)
        self.assertEqual(self.stats(page)['sent'].get('range'), 1, 'one answer, no lasting link')
        end = self.close(page)['close']
        p2.select_option('#datasetSelect', IDS['b'])                         # another instrument that covers the moment
        p2.wait_for_function("id=>MSASStudio.pane.info().id===id", arg=IDS['b'])
        page.wait_for_timeout(300)
        c = self.close(p2)['close']
        self.assertTrue(end - 60 * MIN < c <= end)
        p2.select_option('#dataTimeframe', 'H4')
        p2.wait_for_function("MSASStudio.pane.info().tf==='H4'")
        self.assertGreater(p2.evaluate('MSASStudio.pane.cursor()'), 50, 'a timeframe change left almost no candle')
        p2.select_option('#datasetSelect', IDS['late'])                      # one that does not: its last candle
        p2.wait_for_function("id=>MSASStudio.pane.info().id===id", arg=IDS['late'])
        page.wait_for_timeout(300)
        self.assertEqual(p2.evaluate('MSASStudio.pane.candles().length-1-MSASStudio.pane.cursor()'), 0)
        self.assertEqual(page.evaluate('MSASStudio.pane.cursor()'), 1000, 'chart 1 never moves')
        page.evaluate("MSASLayout.setLayout('1')")                           # closed and opened again: a copy of chart 1 again
        self.assertEqual(self.info(self.second('2h'))['id'], IDS['a'])

    def test_a_new_instrument_never_shows_more_than_chart_one_while_synced(self):
        page = self.open('2v', sync=('range',), index=300)
        self.p2.select_option('#datasetSelect', IDS['late'])                 # nothing of it had closed at that moment
        self.p2.wait_for_function("id=>MSASStudio.pane.info().id===id", arg=IDS['late'])
        page.wait_for_timeout(400)
        self.assertEqual((self.close(self.p2)['cover'], page.evaluate('MSASStudio.pane.cursor()')), ('none', 300))
        self.p2.select_option('#datasetSelect', IDS['b'])
        self.p2.wait_for_function("id=>MSASStudio.pane.info().id===id", arg=IDS['b'])
        page.wait_for_timeout(400)
        self.assertLessEqual(self.close(self.p2)['close'], self.close(page)['close'])
        self.assertEqual((self.close(self.p2)['cover'], page.evaluate('MSASStudio.pane.cursor()')), ('', 300))

    def test_tools_and_event_list_say_which_chart_they_belong_to(self):
        for layout in ('2v', '2h'):
            page = self.open(layout, index=300, extra="localStorage.setItem('msas.feedCollapsed','0');")
            panel, tools = self.rect('.chart-panel'), self.rect('.chart-tools')
            self.assertTrue(panel['x'] <= tools['x'] and tools['x'] + tools['width'] <= panel['x'] + panel['width'] and panel['y'] <= tools['y'] < self.rect('#chart')['y'],
                            'the tools of chart 1 stand in the header of chart 1')
            badge = lambda f, s: f.evaluate("s=>getComputedStyle(document.querySelector(s),'::before').content", s)
            for s in ('.chip-source', '.infobar', '.stream-heading', '.chart-no'):
                self.assertEqual(badge(page, s), '"1"', s)
            self.assertEqual(badge(self.p2, '.chip-source'), '"2"')
            zoom = lambda f: f.evaluate('MSASStudio.viewport().visibleBars')
            self.p2.locator('#zoomIn').click()
            page.wait_for_function('MSASLayout.state().active===2')
            self.assertEqual((zoom(page), zoom(self.p2) < 40), (40, True))
            page.click('#zoomOut')
            self.assertEqual((page.evaluate('MSASLayout.state().active'), zoom(page) > 40), (1, True))
        page.evaluate("MSASLayout.setLayout('1')")
        self.assertTrue(page.evaluate("document.querySelector('#overlaybar').contains(document.querySelector('.chart-tools'))"))
        self.assertEqual(badge(page, '.stream-heading'), 'none')

    def test_a_message_never_covers_the_replay_controls(self):
        for layout, w, h in (('2v', 1366, 768), ('2h', 1366, 768), ('2v', 390, 844)):
            with self.subTest(layout=layout, w=w):
                page = self.open(layout, w=w, h=h)
                boxes = lambda: [f.locator(s).bounding_box() for f in (page, self.p2) for s in ('.controls', '.infobar', '.overlaybar')]
                for f in (page, self.p2):
                    f.evaluate("MSASStudio.popupNotice('A message that is long enough to need its full width on a small screen','warning')")
                    page.wait_for_timeout(300)
                    m = f.locator('#importToast').bounding_box()
                    g = f.locator('#chartBox').bounding_box()
                    self.assertTrue(g['x'] <= m['x'] and m['x'] + m['width'] <= g['x'] + g['width'] and g['y'] <= m['y'] and m['y'] + m['height'] <= g['y'] + g['height'], (m, g))
                    for b in boxes():
                        self.assertTrue(m['y'] + m['height'] <= b['y'] or b['y'] + b['height'] <= m['y'] or m['x'] + m['width'] <= b['x'] or b['x'] + b['width'] <= m['x'], (m, b))


class Merged(Base):
    """Two charts together with the drawing tools and the news markers."""

    @classmethod
    def setUpClass(cls):
        import test_fb4_news_browser as NB
        cls.news = NB.Server(NB.ROWS).__enter__()
        cls.set = U.import_csv(cls.news.base, NB.candles_csv(15, 120, 60)[0], 'news.csv')

    @classmethod
    def tearDownClass(cls):
        cls.news.__exit__()

    def setUp(self):
        global SERVER
        keep = SERVER.base, IDS['a']
        SERVER.base, IDS['a'] = self.news.base, self.set
        self.addCleanup(lambda: (setattr(SERVER, 'base', keep[0]), IDS.__setitem__('a', keep[1])))

    def test_news_in_both_charts_and_one_switch(self):
        page = self.open('2v', b=('a', 'H1'), index=80)
        self.goto(self.p2, 20)
        for f in (page, self.p2):
            f.wait_for_function("document.querySelectorAll('.news-marker').length>0")
            i = f.evaluate("""()=>{const g=MSASStudio.pane.geo(),x=parseFloat(document.querySelector('.news-marker').style.left);return MSASStudio.pane.candles()[Math.floor((x-g.left)/g.step)+g.first].time.slice(0,16);}""")
            self.assertEqual(i, '2026-12-23 13:30' if f is page else '2026-12-23 13:00')
        self.p2.locator('.news-marker').first.click()
        self.assertTrue(self.p2.locator('#newsPopover').is_visible())
        self.assertIn('Core PCE', self.p2.locator('#newsPopover').inner_text())
        page.select_option('#languageSelect', 'vi')
        self.p2.wait_for_function("document.querySelector('#newsPopover').innerText.includes('USD · CAO')")
        page.click('#toggleNews')
        self.p2.wait_for_function("document.querySelectorAll('.news-marker').length===0", timeout=3000)
        self.assertEqual(page.locator('.news-marker').count(), 0)
        page.click('#toggleNews')
        self.p2.wait_for_function("document.querySelectorAll('.news-marker').length>0", timeout=3000)

    def draw(self, frame, a=(.3, .3), b=(.6, .6)):
        frame.evaluate("MSASDraw.setTool('trend')")
        box, g = frame.locator('#chart').bounding_box(), frame.evaluate('(g=>({l:g.left,w:g.innerW,t:g.top,h:g.bottom-g.top}))(MSASStudio.pane.geo())')
        for fx, fy in (a, b):
            self.page.mouse.click(box['x'] + g['l'] + g['w'] * fx, box['y'] + g['t'] + g['h'] * fy)
            self.page.wait_for_timeout(120)

    def test_drawings_and_presets_are_shared_by_the_same_series_only(self):
        page = self.open('2v', extra="localStorage.setItem('msas.prefs.v1',JSON.stringify({v:2,layers:{drawTools:true}}));", index=80)
        self.goto(self.p2, 80)
        n = lambda f: f.evaluate('MSASDraw.state().count')
        self.draw(page)
        self.assertEqual(n(page), 1)
        self.p2.wait_for_function('MSASDraw.state().count===1', timeout=3000)
        self.draw(self.p2, (.2, .6), (.5, .2))
        page.wait_for_function('MSASDraw.state().count===2', timeout=3000)
        page.click('#drawPresetManage')
        page.click('#drawPresetSaveAs')
        page.fill('#drawPresetName', 'Shared')
        page.keyboard.press('Enter')
        if not page.evaluate('MSASDraw.state().presets.length'):
            page.click('#drawPresetSave')
        self.p2.wait_for_function("MSASDraw.state().presets.some(p=>p.name==='Shared')", timeout=3000)
        self.p2.select_option('#dataTimeframe', 'H1')
        self.p2.wait_for_function("MSASStudio.pane.info().tf==='H1'&&MSASDraw.state().count===0")
        self.assertEqual(n(page), 2, 'another timeframe has its own drawings')

    def test_cover_hides_everything_drawn_over_the_chart(self):
        page = self.open('2v', extra="localStorage.setItem('msas.prefs.v1',JSON.stringify({v:2,layers:{drawTools:true}}));", b=('a', 'H1'), index=80)
        self.goto(self.p2, 15)
        self.draw(self.p2)
        self.assertTrue(self.p2.locator('.draw-bar').is_visible())
        self.switch('Range')
        page.evaluate("MSASLayout.setSync('range',true)")
        self.goto(page, 0)
        self.assertEqual(self.close(self.p2)['cover'], 'none')
        top = self.p2.evaluate("""()=>{const b=document.getElementById('chartBox').getBoundingClientRect(),bad=new Set();
          document.querySelectorAll('#chartBox *').forEach(e=>e.style.pointerEvents='auto');
          for(let x=4;x<b.width;x+=9)for(let y=4;y<b.height;y+=9){const e=document.elementFromPoint(b.x+x,b.y+y);if(e&&!e.closest('#rangeCover,#importToast'))bad.add(e.id||e.className);}return [...bad];}""")
        self.assertEqual(top, [])


class Live(unittest.TestCase):
    """The simulated feed: a real gateway, SSE and polling, no internet. 30 s of market time per second."""

    def test_live_panes_sync_stream_and_release(self):
        import server
        from desktop_service import desktop_config
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        cfg = desktop_config(Path(tmp.name), 'simulated')
        server.start_services(cfg, notifications=False)
        self.addCleanup(server.stop_services)
        http = server.Server(('127.0.0.1', 0), server.Handler)
        http.handle_error = lambda *a: None
        Thread(target=http.serve_forever, daemon=True).start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        ctx, page = U.open_live(BROWSER, f'http://127.0.0.1:{http.server_port}', 1366, 768)
        self.addCleanup(ctx.close)
        page.click('#layoutMenu')
        page.click('[data-layout="2v"]')
        page.wait_for_function(READY, timeout=20000)
        page.keyboard.press('Escape')
        p2 = next(f for f in page.frames if 'pane=2' in f.url)
        self.assertTrue(p2.evaluate('MSASStudio.isLive()'))
        p2.select_option('#liveTimeframe', 'M5')
        p2.wait_for_function("MSASStudio.pane.info().tf==='M5'", timeout=20000)
        self.assertEqual(page.evaluate('MSASStudio.pane.info().tf'), 'M1', 'chart 1 keeps its own timeframe')
        series = server.LIVE.series
        count = lambda k: len(series[k].listeners) if k in series else 0
        end = time.time() + 40                                              # the server notices a closed stream at its next write
        while (count('simulated:BTCUSDT:M1'), count('simulated:BTCUSDT:M5')) != (1, 1) and time.time() < end:
            page.wait_for_timeout(200)
        self.assertEqual((count('simulated:BTCUSDT:M1'), count('simulated:BTCUSDT:M5')), (1, 1))
        page.evaluate("MSASLayout.setSync('range',true)")
        page.wait_for_timeout(400)
        following = 'MSASStudio.pane.view().live'
        self.assertTrue(page.evaluate(following) and p2.evaluate(following))
        n0, sent = page.evaluate('MSASStudio.pane.candles().length'), p2.evaluate('MSASLayout.stats().sent.range||0') + page.evaluate('MSASLayout.stats().sent.range||0')
        page.wait_for_function('n=>MSASStudio.pane.candles().length>=n+3', arg=n0, timeout=30000)
        self.assertTrue(page.evaluate(following) and p2.evaluate(following), 'new candles must not throw a chart out of LIVE')
        self.assertEqual(p2.evaluate('MSASLayout.stats().sent.range||0') + page.evaluate('MSASLayout.stats().sent.range||0'), sent, 'a closing candle is not a user action')
        # Empty future time (C5): it follows into the other chart, both keep following the feed, and new candles send nothing.
        box, g = page.locator('#chart').bounding_box(), page.evaluate('({s:MSASStudio.pane.geo().step})')
        U.drag(page, box['x'] + 330, box['y'] + 200, -g['s'] * 10, 0)
        page.mouse.move(5, 5)
        p2.wait_for_function('MSASStudio.viewport().ahead===2', timeout=5000)
        sent, n0 = page.evaluate('MSASLayout.stats().sent.range'), page.evaluate('MSASStudio.pane.candles().length')
        page.wait_for_function('n=>MSASStudio.pane.candles().length>=n+3', arg=n0, timeout=30000)
        self.assertEqual([f.evaluate('MSASStudio.viewport().ahead') for f in (page, p2)], [10, 2])
        self.assertTrue(page.evaluate(following) and p2.evaluate(following))
        self.assertEqual((page.evaluate('MSASLayout.stats().sent.range'), p2.evaluate('MSASLayout.stats().sent.range||0')), (sent, 0))
        page.click('#goLive')
        p2.wait_for_function('MSASStudio.viewport().ahead===0', timeout=5000)
        U.drag(page, box['x'] + 300, box['y'] + 200, g['s'] * 23, 0)      # a pan back in live mode moves the cursor
        page.wait_for_timeout(300)
        for _ in range(12):
            a, b = page.evaluate(CLOSE), p2.evaluate(CLOSE)
            self.assertLessEqual(b['close'], a['close'])
            self.assertGreater(b['close'] + 5 * MIN, a['close'])
            page.wait_for_timeout(300)
        self.assertEqual(p2.evaluate("MSASStudio.viewport().live&&MSASStudio.pane.view().live"), False)
        page.click('#goLive')
        p2.wait_for_function(following)
        # The hard case: chart 1 goes back a little, chart 2 stands on its newest closed candle, then a newer one closes.
        for _ in range(20):
            p2.wait_for_function("()=>{const h=parent.MSASStudio.pane,m=MSASStudio.pane;return h.times().close.at(-1)-m.times().close.at(-1)>=120000;}", timeout=30000)
            page.focus('#chart')
            page.keyboard.press('ArrowLeft')
            page.wait_for_timeout(150)
            n = p2.evaluate('MSASStudio.pane.candles().length')
            if p2.evaluate('MSASStudio.pane.cursor()') == n - 1:
                break
            page.click('#goLive')
            page.wait_for_timeout(300)
        p2.wait_for_function('n=>MSASStudio.pane.candles().length>n', arg=n, timeout=40000)
        page.wait_for_timeout(300)
        self.assertEqual(p2.evaluate('MSASStudio.pane.cursor()'), n - 1, 'chart 2 ran ahead of the replay cursor of chart 1')
        page.click('#goLive')
        p2.wait_for_function(following)
        page.evaluate("MSASLayout.setSync('interval',true)")                # provider timeframes, chart 1 is active
        p2.wait_for_function("MSASStudio.pane.info().tf==='M1'", timeout=20000)
        page.evaluate("MSASLayout.setSync('interval',false)")
        p2.select_option('#liveTimeframe', 'M5')
        p2.wait_for_function("MSASStudio.pane.info().tf==='M5'", timeout=20000)
        page.reload()
        page.wait_for_function(READY, timeout=20000)
        p2 = next(f for f in page.frames if 'pane=2' in f.url)
        self.assertEqual(p2.evaluate('MSASStudio.pane.info().id+MSASStudio.pane.info().tf'), 'live:simulated:BTCUSDTM5')
        page.evaluate("MSASLayout.setLayout('1')")
        end = time.time() + 40
        while count('simulated:BTCUSDT:M5') and time.time() < end:
            page.wait_for_timeout(500)
        self.assertEqual((count('simulated:BTCUSDT:M1'), count('simulated:BTCUSDT:M5')), (1, 0), 'closing chart 2 must release its stream')
        self.assertEqual(page.errs, [])


class Held(unittest.TestCase):
    """A live chart (pane 2) held at the replay moment of a dataset (pane 1). The gateway is stepped by hand: one candle per call."""

    def setUp(self):
        import server
        from test_v71_ui_live import Live as Gateway
        data = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)       # own folder: the staged desktop test points this module at one it deletes
        self.addCleanup(data.cleanup)
        patch = mock.patch.object(server, 'DATA', Path(data.name))
        patch.start()
        self.addCleanup(patch.stop)
        self.live = Gateway(60)
        self.addCleanup(self.live.stop)
        t0 = datetime.fromtimestamp(self.live.T0 / 1000, timezone.utc)
        ids = {k: U.import_csv(self.live.base, csv(rows(90, 1, start=t0), z), k + '.csv') for k, z in (('utc', '+00:00'), ('naive', ''))}
        self.addCleanup(lambda: [H_delete(self.live.base, i) for i in ids.values()])
        self.ids = ids
        st = {'v': 1, 'layout': '2v', 'ratio': 50, 'sync': {'range': True}, 'pane1': {'id': ids['utc'], 'tf': 'M1'}, 'pane2': {'id': 'live:binance:BTCUSDT', 'tf': 'M1'}}
        self.ctx = BROWSER.new_context(viewport={'width': 1366, 'height': 768}, reduced_motion='reduce', locale='en-US')
        self.addCleanup(self.ctx.close)
        self.page = self.ctx.new_page()
        self.errs = []
        self.page.on('pageerror', lambda e: self.errs.append(str(e)))
        self.page.add_init_script("if(window===parent&&!sessionStorage.getItem('fb4')){localStorage.setItem('msas.layout.v1',%s);localStorage.setItem('msas.feedCollapsed','1');sessionStorage.setItem('fb4','1');}" % json.dumps(json.dumps(st)))
        self.load()

    def load(self, reload=False):
        self.page.reload() if reload else self.page.goto(self.live.base + '/?diagnostics=1')
        self.page.wait_for_function(READY, timeout=20000)
        self.page.wait_for_timeout(300)
        self.p2 = next(f for f in self.page.frames if 'pane=2' in f.url)

    def tearDown(self):
        self.assertEqual(self.errs, [])

    def both(self, index):
        self.page.evaluate("i=>{const s=document.getElementById('scrubber');s.value=String(i);s.dispatchEvent(new Event('input',{bubbles:true}));}", index)
        self.page.wait_for_timeout(250)
        return self.page.evaluate(CLOSE), self.p2.evaluate(CLOSE)

    def test_reconnect_keeps_a_held_chart_at_its_moment(self):
        a, b = self.both(59)                                                # exactly the newest closed live candle
        self.assertEqual(b['close'], a['close'])
        n = self.p2.evaluate('MSASStudio.pane.candles().length')
        self.assertEqual(self.p2.evaluate('MSASStudio.pane.cursor()'), n - 1)
        last = self.p2.evaluate('MSASStudio.pane.candles().at(-1).time')
        lost = list(self.live.series.listeners)                             # the stream is cut, a candle closes meanwhile, it reconnects
        self.assertEqual(len(lost), 1)
        self.live.series.listeners.clear()
        self.live.advance(1)
        for listener in lost:
            listener.overflow = True
        self.p2.wait_for_function('t=>MSASStudio.pane.candles().at(-1).time!==t', arg=last, timeout=20000)
        self.page.wait_for_timeout(500)
        self.assertEqual((self.page.evaluate(CLOSE)['close'], self.p2.evaluate(CLOSE)['close']), (a['close'], a['close']))
        self.assertFalse(self.p2.evaluate('MSASStudio.pane.view().live'))
        self.assertEqual(self.p2.evaluate('MSASLayout.stats().sent.range||0'), 0, 'the reconnect drove the other chart')
        a, b = self.both(60)                                                # and it still follows
        self.assertEqual(b['close'], a['close'])

    def test_a_background_tab_frees_the_connection_of_chart_two(self):
        # A browser has six connections per server for all tabs: three tabs with two live charts would leave none for a fourth.
        hide = "h=>{Object.defineProperty(document,'hidden',{configurable:true,get:()=>h});document.dispatchEvent(new Event('visibilitychange'));}"
        listeners = lambda: len(self.live.series.listeners)
        self.assertEqual(listeners(), 1)
        self.p2.evaluate(hide, True)
        self.page.wait_for_timeout(1000)
        self.p2.evaluate(hide, False)
        self.page.wait_for_timeout(4500)
        self.assertEqual(listeners(), 1, 'a short look at another tab costs nothing')
        a, b = self.both(40)
        self.p2.evaluate(hide, True)
        for _ in range(40):
            self.page.wait_for_timeout(250)
            if not listeners():
                break
        n = self.p2.evaluate('MSASStudio.pane.candles().length')
        self.live.advance(2)
        self.page.wait_for_timeout(300)
        self.assertEqual(self.p2.evaluate('MSASStudio.pane.candles().length'), n, 'the stream is still open')
        self.p2.evaluate(hide, False)
        self.p2.wait_for_function('n=>MSASStudio.pane.candles().length===n+2', arg=n, timeout=10000)
        self.page.wait_for_timeout(300)
        self.assertEqual(self.p2.evaluate(CLOSE)['close'], b['close'], 'the held chart moved')
        self.live.advance(1)
        self.p2.wait_for_function('n=>MSASStudio.pane.candles().length===n+3', arg=n, timeout=10000)

    def test_viewport_pan_of_the_replay_leaves_the_cursor_of_the_live_chart(self):
        a, b = self.both(55)
        self.assertEqual(b['close'], a['close'])
        box, g = self.page.locator('#chart').bounding_box(), self.page.evaluate('MSASStudio.pane.geo().step')
        U.drag(self.page, box['x'] + 200, box['y'] + 200, g * 5, 0)
        a2, b2 = self.page.evaluate(CLOSE), self.p2.evaluate(CLOSE)
        self.assertEqual(a2['close'], a['close'])
        self.assertLess(a2['view']['to'], a['view']['to'])
        self.assertEqual(b2['close'], a['close'], 'the live chart moved its cursor with the window of the replay')
        self.assertEqual(b2['view']['to'], a2['view']['to'])
        want = self.p2.evaluate("(c=>Number(c.close).toFixed(2))(MSASStudio.pane.candles()[MSASStudio.pane.cursor()])")
        self.assertEqual(self.p2.locator('#closeVal').inner_text(), want)
        box = self.p2.locator('#chart').bounding_box()                       # its own pan works from there and drives chart 1
        U.drag(self.page, box['x'] + 200, box['y'] + 200, g * 3, 0)
        self.page.wait_for_timeout(300)
        self.assertLess(self.p2.evaluate(CLOSE)['close'], b['close'])
        self.assertEqual(self.page.evaluate(CLOSE)['close'], self.p2.evaluate(CLOSE)['close'])
        self.p2.click('#goLive')
        self.page.wait_for_timeout(300)
        self.assertTrue(self.p2.evaluate('MSASStudio.pane.view().live'))

    def test_hold_ends_when_the_clocks_can_no_longer_be_compared(self):
        self.both(59)
        self.page.select_option('#datasetSelect', self.ids['naive'])
        self.page.wait_for_function('i=>MSASStudio.datasetId()===i', arg=self.ids['naive'])
        self.page.wait_for_timeout(300)
        n = self.p2.evaluate('MSASStudio.pane.candles().at(-1).time')
        self.live.advance(1)
        self.p2.wait_for_function('t=>MSASStudio.pane.candles().at(-1).time!==t', arg=n, timeout=10000)
        self.page.wait_for_timeout(300)
        self.assertTrue(self.p2.evaluate('MSASStudio.pane.view().live'), 'chart 2 stayed held by a chart it cannot be compared with')

    def test_saved_live_chart_returns_without_autostart_and_survives_a_failed_start(self):
        saved = "JSON.parse(localStorage.getItem('msas.layout.v1')).pane2"
        want = {'id': 'live:binance:BTCUSDT', 'tf': 'M1'}

        def bare(route):                                                    # what a restarted server with `autostart: []` answers
            body = route.fetch().json()
            route.fulfill(json={**body, 'series': [], 'autostart': []})
        self.ctx.route('**/api/live/config', bare)
        self.load(reload=True)
        self.assertEqual([self.p2.evaluate('MSASStudio.pane.info()')[k] for k in ('id', 'tf')], ['live:binance:BTCUSDT', 'M1'])
        self.ctx.route('**/api/live/subscriptions', lambda r: r.fulfill(status=503, json={'error': 'down', 'code': 'X'}))
        self.load(reload=True)
        self.assertEqual(self.p2.evaluate('MSASStudio.pane.info().id'), 'btcusd-sample')
        self.assertEqual(self.page.evaluate(saved), want, 'a failed start must not replace the saved selection')
        self.ctx.unroute('**/api/live/subscriptions')
        self.load(reload=True)
        self.assertEqual(self.p2.evaluate('MSASStudio.pane.info().id'), want['id'])
        self.p2.select_option('#datasetSelect', self.ids['utc'])            # a choice of the user does replace it
        self.page.wait_for_function('i=>%s.id===i' % saved, arg=self.ids['utc'])


class LiveFrames(unittest.TestCase):
    """Live charts of several timeframes, stepped by hand, with Range sync: nobody jumps to the live head unasked."""
    MINUTES = {'1m': 1, '5m': 5, '15m': 15}

    def start(self, pane1, pane2, count=63):
        import server
        from test_live_gateway import FakeExchange
        from test_v71_ui_live import Live as Gateway
        minutes = self.MINUTES

        class Frames(FakeExchange):
            """The M1 candles of the fake exchange, put together for the other intervals."""
            def __call__(self, url, timeout):
                q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
                size = minutes.get(q.get('interval'), 1) * MIN
                if size == MIN:
                    return super().__call__(url, timeout)
                out, start = {}, int(q.get('startTime') or 0)
                for k in sorted(k for k in self.candles if k <= self.now):
                    o, h, l, c, v = self.candles[k]
                    r = out.setdefault(k // size * size, [o, h, l, c, 0])
                    out[k // size * size] = [r[0], max(r[1], h), min(r[2], l), c, r[4] + v]
                keys = [k for k in out if k >= start]
                keys = keys[:int(q['limit'])] if start else keys[-int(q['limit']):]
                return [[k, *map(str, out[k]), k + size - 1, '0', 1, '0', '0', '0'] for k in keys]
        data = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(data.cleanup)
        patch = mock.patch.object(server, 'DATA', Path(data.name))
        patch.start()
        self.addCleanup(patch.stop)
        self.live = Gateway(count)
        self.addCleanup(self.live.stop)
        self.live.fx.__class__ = Frames
        self.others = [self.live.manager.subscribe('binance', 'BTCUSDT', tf) for tf in ('M5', 'M15')]
        self.advance(0)
        self.t0 = self.live.T0
        utc = U.import_csv(self.live.base, csv(rows(90, 1, start=datetime.fromtimestamp(self.t0 / 1000, timezone.utc) + timedelta(minutes=45))), 'late.csv')
        ids = {'live': 'live:binance:BTCUSDT', 'late': utc}
        st = {'v': 1, 'layout': '2v', 'ratio': 50, 'sync': {'range': True},
              'pane1': {'id': ids[pane1[0]], 'tf': pane1[1]}, 'pane2': {'id': ids[pane2[0]], 'tf': pane2[1]}}
        ctx = BROWSER.new_context(viewport={'width': 1366, 'height': 768}, reduced_motion='reduce', locale='en-US')
        self.addCleanup(ctx.close)
        self.page = page = ctx.new_page()
        self.errs = []
        page.on('pageerror', lambda e: self.errs.append(str(e)))
        page.add_init_script("if(window===parent){localStorage.setItem('msas.layout.v1',%s);localStorage.setItem('msas.feedCollapsed','1');}" % json.dumps(json.dumps(st)))
        page.goto(self.live.base + '/?diagnostics=1')
        page.wait_for_function(READY, timeout=20000)
        page.wait_for_timeout(400)
        self.p2 = next(f for f in page.frames if 'pane=2' in f.url)
        return page

    def tearDown(self):
        self.assertEqual(self.errs, [])

    def advance(self, n=1):
        self.live.advance(n)
        for s in self.others:
            s.step()

    def minute(self, frame):
        """The replay moment of a chart, in minutes after the first candle."""
        return (frame.evaluate('MSASStudio.pane.view().cursor') - self.t0) / MIN

    def goto(self, frame, minute):
        i = frame.evaluate('t=>MSASStudio.pane.times().close.indexOf(t)', self.t0 + minute * MIN)
        self.assertGreaterEqual(i, 0)
        frame.evaluate("i=>{const s=document.getElementById('scrubber');s.value=String(i);s.dispatchEvent(new Event('input',{bubbles:true}));}", i)
        self.page.wait_for_timeout(300)

    def test_b7_a_look_at_the_future_space_does_not_release_a_held_live_chart(self):
        page = self.start(('live', 'M1'), ('live', 'M5'))
        self.goto(page, 61)
        head = self.p2.evaluate('MSASStudio.pane.candles().length-1')
        self.assertEqual((self.minute(self.p2), self.p2.evaluate('MSASStudio.pane.cursor()')), (60, head), 'M5 is held on its newest closed candle')
        box, g = self.p2.locator('#chart').bounding_box(), self.p2.evaluate('MSASStudio.pane.geo().step')
        U.drag(page, box['x'] + box['width'] * .7, box['y'] + 200, -g * 3, 0)
        page.wait_for_timeout(300)
        self.assertGreater(self.p2.evaluate('MSASStudio.viewport().ahead'), 0, 'the drag must have opened future space')
        self.assertFalse(self.p2.evaluate('MSASStudio.pane.view().live'), 'still held')
        self.assertEqual((self.minute(page), page.evaluate('MSASStudio.pane.view().live')), (60, False), 'the other chart was sent back to live')
        self.advance(1)
        page.wait_for_timeout(500)
        self.advance(4)
        self.p2.wait_for_function('n=>MSASStudio.pane.candles().length-1>n', arg=head, timeout=10000)
        page.wait_for_timeout(400)
        self.assertEqual((self.minute(page), self.minute(self.p2)), (60, 60), 'a new candle moved a held chart')
        self.p2.click('#goLive')
        page.wait_for_timeout(400)
        self.assertEqual([f.evaluate('MSASStudio.pane.view().live') for f in (page, self.p2)], [True, True])

    def test_b7_a_live_timeframe_change_keeps_the_moment_while_the_other_chart_is_covered(self):
        page = self.start(('live', 'M1'), ('late', 'M1'))
        self.goto(page, 32)
        cover = lambda f: f.evaluate('document.documentElement.dataset.cover||""')
        self.assertEqual(cover(self.p2), 'none')
        self.p2.evaluate("()=>{window.__c=[];addEventListener('message',e=>{if(e.data?.type==='range'&&e.data.view)window.__c.push(e.data.view.cursor);});}")
        page.select_option('#liveTimeframe', 'M5')
        page.wait_for_function("MSASStudio.pane.info().tf==='M5'", timeout=10000)
        page.wait_for_timeout(600)
        self.assertEqual((self.minute(page), cover(page), cover(self.p2)), (30, '', 'none'))
        self.assertTrue(all(c <= self.t0 + 32 * MIN for c in self.p2.evaluate('window.__c')), 'a later moment was sent')
        self.advance(5)
        page.wait_for_timeout(500)
        self.assertEqual(self.minute(page), 30)

    def test_b7_a_live_timeframe_without_a_closed_candle_at_the_moment_is_covered(self):
        page = self.start(('live', 'M1'), ('late', 'M1'))
        self.goto(page, 14)
        page.select_option('#liveTimeframe', 'M15')
        page.wait_for_function("MSASStudio.pane.info().tf==='M15'", timeout=10000)
        page.wait_for_timeout(600)
        self.assertEqual(page.evaluate("[MSASStudio.pane.early(),MSASStudio.pane.cursor(),document.documentElement.dataset.cover]"), [self.t0 + 14 * MIN, 0, 'none'])
        self.assertEqual(self.p2.evaluate("document.documentElement.dataset.cover"), 'none')
        page.select_option('#liveTimeframe', 'M1')                              # and back: the moment was not lost
        page.wait_for_function("MSASStudio.pane.info().tf==='M1'", timeout=10000)
        page.wait_for_timeout(600)
        self.assertEqual((self.minute(page), page.evaluate("document.documentElement.dataset.cover||''")), (14, ''))

    def test_b7_a_chart_that_would_stand_on_its_newest_candle_stays_at_the_moment(self):
        page = self.start(('live', 'M1'), ('late', 'M1'), count=43)
        self.goto(page, 41)
        page.select_option('#liveTimeframe', 'M5')                              # its newest closed candle ends at minute 40
        page.wait_for_function("MSASStudio.pane.info().tf==='M5'", timeout=10000)
        page.wait_for_timeout(600)
        self.assertEqual((self.minute(page), page.evaluate('MSASStudio.pane.view().live')), (40, False))
        self.advance(5)
        page.wait_for_timeout(700)
        self.assertEqual(self.minute(page), 40, 'it followed the live stream')


def H_delete(base, ident):
    import urllib.request
    urllib.request.urlopen(urllib.request.Request(f'{base}/api/datasets/{ident}', method='DELETE'), timeout=10).close()


class Builds(unittest.TestCase):
    def two(self, page):
        page.click('#layoutMenu')
        page.click('[data-layout="2v"]')
        page.wait_for_function("MSASLayout.stats().got.source>0", timeout=20000)
        for k in ('Crosshair', 'Range'):
            page.click('#sync' + k)
        page.keyboard.press('Escape')
        page.wait_for_timeout(400)
        return next(f for f in page.frames if 'pane=2' in f.url)

    def test_b10_single_file_on_file_url(self):
        import build_standalone
        out = ROOT / 'qa-artifacts' / f'fb4_offline_{os.getpid()}.html'
        out.parent.mkdir(exist_ok=True)
        out.write_text(build_standalone.build(), encoding='utf-8')
        self.addCleanup(out.unlink)
        ctx = BROWSER.new_context(viewport={'width': 1366, 'height': 768}, offline=True, reduced_motion='reduce')
        self.addCleanup(ctx.close)
        page, errs, reqs = ctx.new_page(), [], []
        page.on('pageerror', lambda e: errs.append(str(e)))
        page.on('console', lambda m: errs.append(m.text) if m.type == 'error' else None)
        page.on('request', lambda r: reqs.append(r.url) if not r.url.startswith(('file:', 'data:', 'blob:')) else None)
        page.goto(out.as_uri() + '?diagnostics=1')
        page.wait_for_function('window.MSASStudio&&MSASStudio.pane.candles().length>0')
        page.set_input_files('#csvFile', {'name': 'mine.csv', 'mimeType': 'text/csv', 'buffer': csv(rows(300))})
        page.wait_for_function('MSASStudio.pane.candles().length===300')
        page.evaluate("i=>{const s=document.getElementById('scrubber');s.value='200';s.dispatchEvent(new Event('input'));}")
        p2 = self.two(page)
        self.assertEqual(p2.evaluate('MSASStudio.pane.candles().length'), 300, 'an import of the offline page is available in chart 2')
        self.assertEqual(p2.evaluate(CLOSE)['close'], page.evaluate(CLOSE)['close'])
        p2.select_option('#dataTimeframe', 'H4')
        p2.wait_for_function("MSASStudio.pane.info().tf==='H4'")
        page.wait_for_timeout(300)
        a, b = page.evaluate(CLOSE), p2.evaluate(CLOSE)
        self.assertTrue(a['close'] - 240 * MIN < b['close'] <= a['close'])
        box = page.locator('#chart').bounding_box()
        page.mouse.move(box['x'] + box['width'] * .5, box['y'] + 200)
        page.wait_for_timeout(200)
        self.assertTrue(p2.locator('#syncCross').is_visible())
        page.select_option('#languageSelect', 'vi')
        p2.wait_for_function("document.documentElement.lang==='vi'")
        page.reload()                                                 # the import is gone with the page: chart 2 says so and shows the sample
        page.wait_for_function("MSASLayout.stats().got.source>0")
        p2 = next(f for f in page.frames if 'pane=2' in f.url)
        self.assertEqual(p2.evaluate('MSASStudio.pane.info().id'), 'btcusd-sample')
        self.assertEqual((errs, reqs), ([], []))
        page.set_input_files('#csvFile', {'name': 'mine.csv', 'mimeType': 'text/csv', 'buffer': csv(rows(300))})
        have = "[...document.getElementById('datasetSelect').options].filter(o=>o.value.startsWith('local-')).length"
        p2.wait_for_function(have + '===1')
        p2.evaluate("()=>{for(const data of [[{}],[null],'x'])window.parent.postMessage({msas:'pane',v:1,type:'list',data},'*');}")
        page.wait_for_timeout(400)
        page.evaluate("async()=>{await MSASStudio.pane.refreshList();}")
        self.assertEqual(page.evaluate(have), 1, 'a malformed list removed the imports')

    def test_b10_staged_desktop_page(self):
        import build_desktop_windows as B
        import desktop_service as D
        import server
        from engine_worker.native_session import node_command
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        keep = (server.STATIC, server.SAMPLES, dict(server.BUILTIN))
        B.stage_payload(Path(tmp.name) / 'stage')
        svc = D.DesktopService(Path(tmp.name) / 'stage', Path(tmp.name) / 'home', node_command(), mode='replay', port=H.free_port())
        try:
            url = svc.start()
            ctx, page = H.open_page(BROWSER, url, 1366, 768)
            try:
                H.load_dataset(page, 'btcusd-sample', 34)
                p2 = self.two(page)
                p2.select_option('#dataTimeframe', 'H1')
                p2.wait_for_function("MSASStudio.pane.info().tf==='H1'")
                page.wait_for_timeout(800)
                self.assertEqual(p2.evaluate('MSASStudio.pane.cursor()'), 7)          # 08:45 closed on M15 -> 07:00-08:00 on H1
                got = p2.evaluate('()=>{const a=MSASStudio.snapshot().analysis;return [!!a.pending,a.end,MSASNativeBridge.stats().errors];}')
                self.assertEqual(got, [False, 7, 0], 'chart 2 has its own native engine session')
                self.assertEqual(page.evaluate('MSASStudio.snapshot().analysis.end'), 34)
                self.assertEqual(page.errs, [])
            finally:
                ctx.close()
        finally:
            svc.stop()
            server.STATIC, server.SAMPLES, server.BUILTIN = keep


if __name__ == '__main__':
    unittest.main()
