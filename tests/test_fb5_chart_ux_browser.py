"""Feedback 5 F1 / F2 / F3 / F5 (docs/v7/FEEDBACK5_SPEC.md) in real Chromium against the real server.

F1  no "Y: Manual" chip; the follow chip never covers a gutter badge, a price-axis label or the last-price pill
F2  a left click (mouse, pen, touch, double) in the plot moves nothing; drag, the price axis and list rows keep working
F3  the candle border is one CSS pixel (pixel reads at deviceScaleFactor 1 and 2)
F5  with crosshair sync the other chart shows the box and O/H/L/C of its own candle, and drops them with the sync line
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / p) for p in ('tests', 'scripts', 'app', '.')]
import fb_u1_support as U  # noqa: E402
import v71_ui_harness as H  # noqa: E402
import test_fb4_layout_browser as LB  # noqa: E402  (module import: its test classes are not collected here)
import test_v71_ui_live as L  # noqa: E402

os.environ.setdefault('DATA_DIR', tempfile.mkdtemp(prefix='msas_fb5_'))
MIN = LB.MIN
SHAPES: dict = {}


def setUpModule():
    LB.setUpModule()
    SHAPES['id'] = U.import_csv(LB.SERVER.base, U.shapes_csv(), 'shapes.csv')
    SHAPES['walk'] = H.import_dataset(LB.SERVER.base, 600)


def tearDownModule():
    LB.tearDownModule()


class One(unittest.TestCase):
    """One chart."""

    def open(self, w=1440, h=900, dpr=1, touch=False, dataset='btcusd-sample', index=None, storage=None):
        ctx, page = U.open_page(LB.BROWSER, LB.SERVER.base, w, h, dpr, touch=touch, storage=storage or "localStorage.setItem('msas.feedCollapsed','1')")
        self.addCleanup(ctx.close)
        self.page = page
        if dataset != 'btcusd-sample':
            page.select_option('#datasetSelect', dataset)
            page.wait_for_function('d=>MSASStudio.datasetId()===d', arg=dataset)
            page.wait_for_timeout(200)
        if index is not None:
            U.goto_index(page, index)
        return page

    def tearDown(self):
        if getattr(self, 'page', None):
            self.assertEqual(self.page.errs, [])

    def at(self, slot, fy=.5):
        """Client position of the middle of a visible slot."""
        v, b = U.vp(self.page), U.box(self.page)
        return b['x'] + v['left'] + (slot + .5) * v['step'], b['y'] + v['top'] + (v['bottom'] - v['top']) * fy


class F1Chip(One):
    def test_no_manual_scale_notice_but_the_button_shows_the_state_and_every_reset_works(self):
        page = self.open(index=30)
        pressed = lambda: page.get_attribute('#autoScale', 'aria-pressed')
        for reset in ('button', 'key', 'axis'):
            x, y = self.at(20)
            U.drag(page, x, y, 0, 70)
            self.assertTrue(U.vp(page)['yManual'])
            self.assertEqual(pressed(), 'false')
            self.assertEqual(page.locator('#yManual,.y-manual').count(), 0)
            self.assertEqual(page.evaluate("document.body.innerText.match(/Y: Manual|Reset Auto/)"), None)
            if reset == 'button':
                page.click('#autoScale')
            elif reset == 'key':
                page.focus('#chart')
                page.keyboard.press('r')
            else:
                page.mouse.dblclick(U.axis_x(page), y)
            page.wait_for_timeout(150)
            self.assertFalse(U.vp(page)['yManual'], reset)
            self.assertEqual(pressed(), 'true', reset)


RECORD = """(()=>{const P=CanvasRenderingContext2D.prototype;window.__boxes=[];
 const wrap=(n,f)=>{const o=P[n];P[n]=function(...a){if(this.canvas&&this.canvas.id==='chart')f(this,a);return o.apply(this,a);};};
 wrap('clearRect',()=>{window.__boxes=[];});
 wrap('roundRect',(c,a)=>window.__boxes.push(['pill',a[0],a[1],a[2],a[3]]));
 wrap('fillText',(c,a)=>{const m=c.measureText(String(a[0])),w=Math.min(m.width,a[3]||m.width),l=c.textAlign==='center'?a[1]-w/2:c.textAlign==='right'?a[1]-w:a[1];
  window.__boxes.push(['text',l,a[2]-m.actualBoundingBoxAscent,w,m.actualBoundingBoxAscent+m.actualBoundingBoxDescent,String(a[0])]);});
})();"""
COVERED = """()=>{const chip=document.getElementById('followLive'),c=document.getElementById('chart').getBoundingClientRect(),r=chip.getBoundingClientRect(),v=MSASStudio.viewport(),
 box=[r.left-c.left,r.top-c.top,r.right-c.left,r.bottom-c.top],hit=(x,y,w,h)=>x<box[2]&&x+w>box[0]&&y<box[3]&&y+h>box[1];
 const badges=MSASStudio.badges().placed,axis=v.left+v.innerW;
 return {shown:!chip.hidden&&r.width>0,inside:box[0]>=0&&box[2]<=c.width&&box[1]>=0,badges:badges.length,
  axisLabels:window.__boxes.filter(b=>b[0]==='text'&&b[1]>=axis).length,
  bad:[...badges.filter(b=>hit(b.x,b.y,b.w,b.h)).map(b=>b.text),...window.__boxes.filter(b=>(b[0]==='pill'||b[1]>=axis)&&hit(b[1],b[2],b[3],b[4])).map(b=>b.join(' '))]};}"""


class F1FollowChip(unittest.TestCase):
    def test_chip_never_covers_a_badge_axis_label_or_price_pill(self):
        for dpr in (1, 2):
            for w in (700, 1000, 1700):
                for layout in ('1', '2v'):
                    with self.subTest(dpr=dpr, w=w, layout=layout):
                        st = {'v': 1, 'layout': layout, 'ratio': 50, 'sync': {}, 'pane1': {'id': 'btcusd-sample', 'tf': 'M15'},
                              'pane2': None if layout == '1' else {'id': 'btcusd-sample', 'tf': 'M15'}}
                        ctx = LB.BROWSER.new_context(viewport={'width': w, 'height': 800}, device_scale_factor=dpr, reduced_motion='reduce', locale='en-US')
                        self.addCleanup(ctx.close)
                        page = ctx.new_page()
                        errs = []
                        page.on('pageerror', lambda e: errs.append(str(e)))
                        page.add_init_script(RECORD)
                        page.add_init_script("if(window===parent){localStorage.setItem('msas.layout.v1',%r);localStorage.setItem('msas.feedCollapsed','1');}" % LB.json.dumps(st))
                        page.goto(LB.SERVER.base + '/?diagnostics=1', wait_until='networkidle')
                        frames = [page]
                        if layout != '1':
                            page.wait_for_function(LB.READY)
                            frames.append(next(f for f in page.frames if 'pane=2' in f.url))
                        for f in frames:
                            f.wait_for_function("MSASStudio.datasetId()==='btcusd-sample'")
                            f.evaluate("()=>{const s=document.getElementById('scrubber');s.value='39';s.dispatchEvent(new Event('input',{bubbles:true}));}")
                            page.wait_for_timeout(150)
                            # pan into the empty future (the chip is offered) and move the price range, so that badges are pinned to the top edge of the plot
                            b, v = f.locator('#chart').bounding_box(), f.evaluate('MSASStudio.viewport()')
                            x, y = b['x'] + v['left'] + v['innerW'] * .4, b['y'] + (v['top'] + v['bottom']) / 2
                            for dy in (0, 140, -280):
                                page.mouse.move(x, y)
                                page.mouse.down()
                                page.mouse.move(x - (170 if dy == 0 else 0), y + dy, steps=6)
                                page.mouse.up()
                                page.wait_for_timeout(200)
                                got = f.evaluate(COVERED)
                                self.assertTrue(got['shown'], 'the follow chip must be offered after a pan')
                                self.assertTrue(got['inside'])
                                self.assertGreater(got['axisLabels'], 3, 'the recorder saw no axis labels')
                                self.assertEqual(got['bad'], [])
                        self.assertEqual(errs, [])


class F2Click(One):
    def state(self):
        v = U.vp(self.page)
        return {**v, 'scroll': self.page.evaluate('scrollY')}

    def test_no_kind_of_click_moves_anything(self):
        page = self.open(index=200, dataset=SHAPES['walk'])
        x, y = self.at(20)
        U.drag(page, x, y, 160, 60)                       # panned back with a manual price range: the most there is to lose
        before = self.state()
        self.assertIsNotNone(before['viewRight'])
        self.assertTrue(before['yManual'])
        cdp = page.context.new_cdp_session(page)
        for slot, fy in ((0, .5), (7, .02), (20, .5), (33, .98), (39, .5)):
            px, py = self.at(slot, fy)
            page.mouse.click(px, py)
            page.mouse.dblclick(px, py)
            page.mouse.move(px, py)                        # a click that jitters
            page.mouse.down()
            page.mouse.move(px + 3, py + 3)
            page.mouse.up()
            for kind in ('mousePressed', 'mouseReleased'):
                cdp.send('Input.dispatchMouseEvent', {'type': kind, 'x': px, 'y': py, 'button': 'left', 'buttons': 1 if kind == 'mousePressed' else 0, 'clickCount': 1, 'pointerType': 'pen'})
            page.wait_for_timeout(100)
            self.assertEqual(self.state(), before, (slot, fy))

    def test_touch_tap_moves_nothing(self):
        page = self.open(touch=True, index=30)
        before = self.state()
        for slot in (3, 18, 36):
            page.touchscreen.tap(*self.at(slot))
            page.touchscreen.tap(*self.at(slot))
        page.wait_for_timeout(250)
        self.assertEqual(self.state(), before)

    def test_a_click_does_not_stop_playback(self):
        page = self.open(index=5)
        page.click('#play')
        page.mouse.click(*self.at(3))
        page.mouse.dblclick(*self.at(2))
        at = U.vp(page)['current']
        page.wait_for_function('n=>MSASStudio.viewport().current>=n+2', arg=at, timeout=6000)
        self.assertIn('running', page.get_attribute('#play', 'class'))
        page.click('#play')

    def test_drag_axis_double_click_and_list_rows_still_work(self):
        page = self.open(index=200, dataset=SHAPES['walk'])
        v0 = U.vp(page)
        x, y = self.at(20)
        U.drag(page, x, y, 150, 0)
        self.assertLess(U.vp(page)['first'], v0['first'])
        U.drag(page, U.axis_x(page), y, 0, 60)
        self.assertTrue(U.vp(page)['yManual'])
        page.mouse.dblclick(U.axis_x(page), y)
        page.wait_for_timeout(200)
        self.assertFalse(U.vp(page)['yManual'])
        page.click('#feedToggle')
        row = page.locator('#events [data-candle]').last
        want = int(row.get_attribute('data-candle'))
        self.assertNotEqual(want, 200)
        row.click()
        page.wait_for_function('i=>MSASStudio.viewport().current===i', arg=want)

    def test_live_click_keeps_following(self):
        live = L.Live(60)
        self.addCleanup(live.stop)
        ctx, page = L.open_live(LB.BROWSER, live.base)
        self.addCleanup(ctx.close)
        self.page = page
        before = U.vp(page)
        page.mouse.click(*self.at(5))
        page.wait_for_timeout(200)
        self.assertEqual(U.vp(page), before)
        self.assertTrue(before['following'])


BORDER = """([i,up])=>{const s=MSASStudio.pane,c=document.getElementById('chart'),ctx=c.getContext('2d'),g=s.geo(),dpr=devicePixelRatio,k=s.candles()[i];
 const x=Math.round(g.xAt(i)*dpr),top=Math.round(g.yAt(Math.max(k.open,k.close))*dpr),h=Math.max(1,Math.round(g.yAt(Math.min(k.open,k.close))*dpr)-top),mid=top+Math.floor(h/2);
 const px=(a,b)=>[...ctx.getImageData(a,b,1,1).data].slice(0,3),bg=px(2,Math.round((g.top+8)*dpr)),same=(a,b)=>a.every((v,j)=>Math.abs(v-b[j])<=2),is=p=>!same(p,bg);
 let l=x,r=x;while(is(px(l-1,mid)))l--;while(is(px(r+1,mid)))r++;
 const row=[];for(let a=l;a<=r;a++)row.push(px(a,mid));
 const col=[],xm=l+Math.floor(row.length/2);for(let b=top;b<top+h;b++)col.push(px(xm,b));
 return {row,col,h,want:Math.max(1,Math.round(dpr)),corners:h>0?[px(l,top),px(r,top),px(l,top+h-1),px(r,top+h-1)]:[],above:px(xm,top-1),below:px(xm,top+h),bg};}"""
LAYERS_OFF = "()=>{for(const k of ['mhml','internal','fvg','fvgZones','inside','raw','reversal','volume','priceLabels'])MSASSettings.set(k,false);}"
# body: up #ffffff, down #66bb6a at 0.9 over #c6d2df; border: black at 0.6 over the body; wick: black
PAINT = {True: {'body': (255, 255, 255), 'border': (102, 102, 102)}, False: {'body': (112, 189, 117), 'border': (45, 76, 47)}}


def near(a, b):
    return all(abs(x - y) <= 2 for x, y in zip(a, b))


class F3Border(One):
    def check(self, w, dpr, dataset, keys=''):
        page = self.open(w=w, h=900, dpr=dpr, dataset=dataset)
        page.evaluate(LAYERS_OFF)
        U.goto_index(page, 59 if dataset == SHAPES['id'] else 500)
        page.focus('#chart')
        for k in keys:
            page.keyboard.press(k)
        page.wait_for_timeout(300)
        v = U.vp(page)
        data = page.evaluate('MSASStudio.pane.candles().map(c=>[c.open,c.close])')
        seen = {'wide': 0, 'short': 0, 'tall': 0, 'bodies': set()}
        for i in range(v['first'], v['current'] + 1):
            up = data[i][1] >= data[i][0]
            got = page.evaluate(BORDER, [i, up])
            body, border = PAINT[up]['body'], PAINT[up]['border']
            n, h, want = len(got['row']), got['h'], got['want']
            if n >= v['step'] * dpr:                       # bodies touch: nothing to measure
                continue
            bx, by = (max(1, min(want, (size - 1) // 2)) for size in (n, h))
            seen['bodies'].add(n)
            if h > 2 * by:                                 # there is an inside row
                expect = [border] * bx + [body] * (n - 2 * bx) + [border] * bx if n > 2 * bx else [border] * n
                self.assertTrue(all(map(near, got['row'], expect)) and len(got['row']) == len(expect), (i, n, h, got['row'], expect))
                if n >= 3:
                    self.assertGreaterEqual(n - 2 * bx, 1)
                    seen['wide'] += 1
            column = [border] * by + [body] * (h - 2 * by) + [border] * by if h > 2 * by else [border] * h
            if n >= 3:
                self.assertTrue(all(map(near, got['col'], column)), (i, n, h, got['col'], column))
            for corner in got['corners']:
                self.assertTrue(near(corner, border), ('a corner is not the colour of the edge', i, corner))
            for outside in (got['above'], got['below']):
                self.assertTrue(near(outside, (0, 0, 0)) or near(outside, got['bg']), ('the border grew outside the body', i, outside))
            seen['short' if h <= 4 else 'tall'] += 1
        return seen, v

    def test_one_css_pixel_on_tall_short_and_doji_bodies(self):
        for dpr in (1, 2):
            with self.subTest(dpr=dpr):
                seen, _ = self.check(1440, dpr, SHAPES['id'])
                self.assertGreater(seen['wide'], 10)
                self.assertGreater(seen['short'], 3)
                self.assertGreater(seen['tall'], 10)

    def test_very_narrow_candles_keep_a_body_colour(self):
        for dpr, w in ((1, 1440), (1, 1000), (2, 1440), (2, 800)):
            with self.subTest(dpr=dpr, w=w):
                seen, v = self.check(w, dpr, SHAPES['walk'], keys='-' * 12)
                self.assertEqual(v['count'], 200)
                self.assertGreater(seen['short'] + seen['tall'], 40, seen)

    def test_the_running_candle_is_drawn_like_a_closed_one(self):
        """Feedback 6, D replaces the dashed ghost: the same rectangles in the same colours and opacities, one slot to the right."""
        live = L.Live(60)
        self.addCleanup(live.stop)
        ctx, page = U.open_live(LB.BROWSER, live.base, init=[U.TRACE])
        self.addCleanup(ctx.close)
        self.page = page
        page.evaluate("()=>{const c=MSASStudio.pane.candles().at(-1);MSASStudio.setPartial({...c,time:new Date(Date.parse(c.time)+60000).toISOString()});}")
        page.wait_for_function('!!MSASStudio.pane.forming()', timeout=3000)
        page.wait_for_timeout(200)
        v, ops = U.vp(page), page.evaluate('window.__ops')
        at = lambda i: v['left'] + (i - v['first'] + .5) * v['step']
        parts = lambda i: [(o[1], o[6], round(o[2] - at(i)), round(o[3], 2), round(o[4], 2), round(o[5], 2)) for o in ops
                           if o[0] == 'rect' and at(i) - v['step'] / 2 < o[2] + o[4] / 2 < at(i) + v['step'] / 2 and o[4] < v['step']]
        closed, running = parts(v['head']), parts(v['head'] + 1)
        self.assertGreaterEqual(len(running), 5, 'wick, body and border')
        self.assertEqual([(p[0], p[1], p[3], p[5]) for p in running], [(p[0], p[1], p[3], p[5]) for p in closed])
        self.assertEqual([o for o in ops if o[0] == 'text' and ('FORMING' in o[1] or 'ĐANG' in o[1])], [])


PANE = """()=>{const s=MSASStudio.pane,tip=document.getElementById('tooltip'),line=document.getElementById('syncCross'),shown=e=>!!e&&!e.hidden&&getComputedStyle(e).display!=='none'&&getComputedStyle(e).visibility!=='hidden';
 const num=t=>Number(String(t).replace(/,/g,'')),box=shown(tip)?{time:tip.querySelector('header').textContent,values:[...tip.querySelectorAll('b')].map(b=>num(b.textContent))}:null;
 const out={box,line:shown(line)?Number(line.dataset.index):null,readout:['openVal','highVal','lowVal','closeVal'].map(id=>num(document.getElementById(id).textContent)),
  cursor:s.cursor(),candles:s.candles().length};
 // The browser's own New York clock, not the app's converter. A time without an offset has no known zone and is shown as written.
 const ny=t=>/(Z|[+-]\d\d:?\d\d)$/.test(t)?new Intl.DateTimeFormat('sv-SE',{timeZone:'America/New_York',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}).format(new Date(t.replace(' ','T'))):t.slice(0,16).replace('T',' ');
 const own=i=>{const k=s.candles()[i];return {time:ny(k.time),values:[k.open,k.high,k.low,k.close,...(k.volume==null?[]:[k.volume])]};};
 out.atCursor=own(s.cursor());
 if(out.line!==null){out.marked=own(out.line);const g=s.geo(),k=s.candles()[out.line],c=document.getElementById('chart').getBoundingClientRect(),r=tip.getBoundingClientRect();
  out.geometry={tip:[r.left-c.left,r.top-c.top,r.right-c.left,r.bottom-c.top],candle:[g.xAt(out.line)-g.step*.4,g.yAt(k.high),g.xAt(out.line)+g.step*.4,g.yAt(k.low)],w:c.width,h:c.height};}
 return out;}"""


class F5Synced(LB.Base):
    def pane(self, f):
        return f.evaluate(PANE)

    def hover(self, frame, index, settle=250):
        x, y = self.point(frame, index)
        self.page.mouse.move(x - 3, y)
        self.page.mouse.move(x, y)
        self.page.wait_for_timeout(settle)

    def assertSynced(self, got, index=None):
        self.assertIsNotNone(got['line'], 'no sync line')
        if index is not None:
            self.assertEqual(got['line'], index)
        self.assertIsNotNone(got['box'], 'no tooltip box in the chart that only receives the pointer')
        self.assertEqual(got['box']['time'], got['marked']['time'])
        for a, b in zip(got['box']['values'], got['marked']['values']):
            self.assertAlmostEqual(a, b, delta=.005)
        self.assertEqual(len(got['box']['values']), len(got['marked']['values']))
        for a, b in zip(got['readout'], got['marked']['values']):
            self.assertAlmostEqual(a, b, delta=.005)

    def assertPlain(self, got):
        self.assertIsNone(got['line'])
        self.assertIsNone(got['box'], 'a box without a sync line')
        for a, b in zip(got['readout'], got['atCursor']['values']):
            self.assertAlmostEqual(a, b, delta=.005)

    def two(self, index=200, **kw):
        page = self.open(sync=kw.pop('sync', ('crosshair',)), **{'b': ('a', 'H1'), **kw})
        self.goto(page, index)
        self.goto(self.p2, 60)
        return page

    def test_both_directions_each_chart_shows_its_own_candle_and_no_canvas_is_redrawn(self):
        page = self.two()
        count = "()=>{window.__n=0;const o=CanvasRenderingContext2D.prototype.clearRect;CanvasRenderingContext2D.prototype.clearRect=function(...a){if(this.canvas.id==='chart')window.__n++;return o.apply(this,a);};}"
        page.wait_for_timeout(400)
        page.evaluate(count)
        self.p2.evaluate(count)
        for i in (195, 180, 170):
            self.hover(page, i)
            got = self.pane(self.p2)
            self.assertSynced(got, i // 4)               # M15 candle i lies in H1 candle i // 4
            self.assertNotEqual(got['marked']['values'], self.pane(page)['box']['values'])
        for j in (47, 43):
            self.hover(self.p2, j)
            self.assertSynced(self.pane(page), j * 4)     # the H1 candle starts with M15 candle 4 j
        self.assertEqual((page.evaluate('window.__n'), self.p2.evaluate('window.__n')), (0, 0))

    def test_box_stays_inside_and_beside_the_marked_candle_at_every_size(self):
        for layout in ('2v', '2h'):
            for w in (700, 1000, 1700):
                with self.subTest(layout=layout, w=w):
                    page = self.two(layout=layout, w=w, h=900, b=('a', 'M15'))
                    self.goto(self.p2, 200)
                    for source, target in ((page, self.p2), (self.p2, page)):
                        v = source.evaluate('MSASStudio.viewport()')
                        for i in (v['first'], v['first'] + v['count'] // 2, v['current']):
                            self.hover(source, i)
                            got = self.pane(target)
                            if got['line'] is None:       # outside the other chart's window: then nothing at all
                                self.assertPlain(got)
                                continue
                            self.assertSynced(got, i)
                            (l, t, r, b), (cl, ct, cr, cb), g = got['geometry']['tip'], got['geometry']['candle'], got['geometry']
                            self.assertTrue(l >= 0 and t >= 0 and r <= g['w'] + .5 and b <= g['h'] + .5, ('outside the chart', g))
                            self.assertFalse(l < cr and r > cl and t < cb and b > ct, ('covers its candle', g))

    def test_own_box_never_lies_under_the_price_tag_of_the_pointer(self):
        rects = """()=>['tooltip','crossPrice'].map(id=>{const e=document.getElementById(id),r=e.getBoundingClientRect(),b=document.getElementById('chart').getBoundingClientRect();
         return {shown:r.width>0,l:r.left,r:r.right,t:r.top,b:r.bottom,L:b.left};})"""
        for w in (1000, 1440):
            page = self.two(layout='2v', w=w, h=900)
            for frame, last in ((page, 200), (self.p2, 60)):
                for back in (0, 1, 3, 6, 12, 25):
                    with self.subTest(w=w, chart=1 if frame is page else 2, back=back):
                        self.hover(frame, last - back)
                        tip, tag = frame.evaluate(rects)
                        self.assertTrue(tip['shown'] and tag['shown'])
                        self.assertGreaterEqual(tip['l'], tip['L'])
                        self.assertFalse(tip['r'] > tag['l'] and tip['l'] < tag['r'] and tip['b'] > tag['t'] and tip['t'] < tag['b'], (tip, tag))

    def test_box_goes_with_the_line(self):
        page = self.two()
        self.hover(page, 190)
        self.assertSynced(self.pane(self.p2), 47)
        page.mouse.move(*[(r := self.rect('#datasetSelect'))['x'] + 3, r['y'] + 3])      # the pointer leaves
        page.wait_for_timeout(250)
        self.assertPlain(self.pane(self.p2))
        self.hover(page, 190)
        self.switch('Crosshair')                          # sync off
        self.assertPlain(self.pane(self.p2))
        self.switch('Crosshair')
        self.hover(page, 190)
        self.assertSynced(self.pane(self.p2), 47)
        self.p2.evaluate("document.getElementById('toolCrosshair').click()")             # crosshair off in the receiving chart
        page.wait_for_timeout(250)
        self.assertPlain(self.pane(self.p2))
        self.p2.evaluate("document.getElementById('toolCrosshair').click()")
        self.goto(self.p2, 20)                            # its replay cursor is before the instant: nothing later is shown
        self.hover(page, 190)
        self.assertPlain(self.pane(self.p2))
        self.goto(self.p2, 60)
        self.hover(page, 190)
        self.assertSynced(self.pane(self.p2), 47)
        self.p2.select_option('#datasetSelect', LB.IDS['late'])        # other data: no candle at that instant
        self.p2.wait_for_function('d=>MSASStudio.datasetId().startsWith(d)', arg=LB.IDS['late'])
        page.wait_for_timeout(300)
        self.hover(page, 188)
        self.assertPlain(self.pane(self.p2))

    def test_layout_back_to_one_leaves_no_box(self):
        page = self.two()
        self.hover(self.p2, 45)
        self.assertSynced(self.pane(page), 180)
        page.evaluate("MSASLayout.setLayout('1')")
        page.wait_for_timeout(300)
        self.assertPlain(self.pane(page))

    def test_covered_chart_shows_no_box(self):
        page = self.two(sync=('crosshair', 'range'), b=('a', 'H4'))
        self.hover(page, 190)
        self.goto(page, 1)
        page.wait_for_timeout(300)
        self.assertEqual(self.close(self.p2)['cover'], 'none')
        self.hover(page, 1)
        self.assertIsNone(self.pane(self.p2)['box'])

    def test_pan_zoom_and_steps_under_a_resting_pointer_keep_them_together(self):
        page = self.two(b=('a', 'M15'))
        self.goto(self.p2, 200)
        self.hover(page, 190)
        first = self.pane(self.p2)['line']
        self.p2.evaluate("document.getElementById('zoomOut').click()")                   # zoom of the receiving chart
        page.wait_for_timeout(300)
        self.assertSynced(self.pane(self.p2), first)
        page.keyboard.press('-')                                                        # zoom of the hovered chart: another candle may be under the pointer
        page.wait_for_timeout(300)
        under, got = page.evaluate("()=>document.getElementById('tooltip').querySelector('header').textContent"), self.pane(self.p2)
        self.assertSynced(got)
        self.assertEqual(got['box']['time'], under)
        self.p2.evaluate("document.getElementById('prev').click()")                     # the receiving chart steps: same candle
        page.wait_for_timeout(300)
        self.assertSynced(self.pane(self.p2), got['line'])

    def test_box_is_back_after_a_drag_without_another_move(self):
        page = self.two()
        self.hover(page, 190)
        x, y = self.point(page, 190)
        page.mouse.down()
        page.mouse.move(x + 60, y, steps=6)
        page.mouse.up()
        page.wait_for_timeout(500)
        self.assertSynced(self.pane(self.p2))
        self.assertIsNotNone(self.pane(page)['box'])

    def test_box_stays_during_playback_under_a_resting_pointer(self):
        page = self.two()
        self.hover(page, 170)
        page.evaluate("document.getElementById('play').click()")
        for _ in range(12):
            page.wait_for_timeout(230)
            self.assertIsNotNone(self.pane(page)['box'])
            self.assertSynced(self.pane(self.p2))
        page.evaluate("document.getElementById('play').click()")

    def test_drawing_tool_in_the_receiving_chart_keeps_the_box(self):
        page = self.two(b=('a', 'M15'), extra="localStorage.setItem('msas.prefs.v1',JSON.stringify({v:2,layers:{drawTools:true}}));")
        self.goto(self.p2, 200)
        self.p2.evaluate("MSASDraw.setTool('trend')")
        self.hover(page, 190)
        self.assertSynced(self.pane(self.p2), 190)
        self.p2.evaluate("document.body.classList.add('draw-tip-off')")        # left over from the receiving chart's own pointer
        self.assertSynced(self.pane(self.p2), 190)


class F5Live(unittest.TestCase):
    def test_tick_new_candle_and_correction_under_a_resting_pointer(self):
        live = L.Live(60)
        self.addCleanup(live.stop)
        ctx, page = U.open_live(LB.BROWSER, live.base, 1366, 768)
        self.addCleanup(ctx.close)
        page.click('#layoutMenu')
        page.click('[data-layout="2v"]')
        page.wait_for_function(LB.READY, timeout=20000)
        page.click('#syncCrosshair')
        page.keyboard.press('Escape')
        page.wait_for_timeout(500)
        p2 = next(f for f in page.frames if 'pane=2' in f.url)
        box, v = page.locator('#chart').bounding_box(), U.vp(page)
        page.mouse.move(box['x'] + v['left'] + v['step'] * 30.5, box['y'] + 200)
        page.wait_for_timeout(400)

        def together():
            under = page.evaluate("()=>document.querySelector('#tooltip:not(.hidden) header')?.textContent||null")
            got = p2.evaluate(PANE)
            self.assertIsNotNone(under, 'the hovered chart lost its own box')
            self.assertIsNotNone(got['box'], 'the synced box disappeared')
            self.assertEqual(got['box']['time'], under)
            self.assertEqual(got['box']['time'], got['marked']['time'])
            for a, b in zip(got['readout'] + got['box']['values'], got['marked']['values'][:4] + got['marked']['values']):
                self.assertAlmostEqual(a, b, delta=.005)
            return got

        first = together()
        p2.evaluate("()=>{const c=MSASStudio.pane.candles().at(-1);MSASStudio.setPartial({...c,time:new Date(Date.parse(c.time)+60000).toISOString()});}")
        page.wait_for_timeout(300)
        together()
        head = page.evaluate('MSASStudio.viewport().head')
        live.advance(2)
        page.wait_for_function('n=>MSASStudio.viewport().head>=n+2', arg=head, timeout=15000)
        p2.wait_for_function('n=>MSASStudio.viewport().head>=n+2', arg=head, timeout=15000)
        page.wait_for_timeout(500)
        together()
        i = p2.evaluate(PANE)['line']
        want = p2.evaluate("""i=>{const c=MSASStudio.pane.candles()[i];const n={...c,high:c.high+7,revision:(c.revision||0)+1};
          if(MSASStudio.correct(n)!=='ok')return null;return n.high;}""", i)
        self.assertIsNotNone(want)
        page.wait_for_timeout(300)
        self.assertAlmostEqual(p2.evaluate(PANE)['box']['values'][1], want, delta=.005)
        self.assertGreaterEqual(first['line'], 0)


class F5Forming(LB.LiveFrames):
    """The newest M1 candles lie in an M15 candle that is still open: the box shows its values so far (Feedback 6: without a "forming" label)."""

    def test_the_open_candle_of_the_larger_timeframe(self):
        page = self.start(('live', 'M1'), ('live', 'M15'), count=67)
        page.evaluate("MSASLayout.setSync('crosshair',true)")
        self.p2.wait_for_function('!!MSASStudio.pane.forming()', timeout=15000)
        box, n = page.locator('#chart').bounding_box(), page.evaluate('MSASStudio.pane.cursor()')
        read = """()=>{const t=document.getElementById('tooltip'),s=MSASStudio.pane,p=s.at(s.cursor()+1),num=x=>Number(x.replace(/,/g,'')),l=document.getElementById('syncCross');
          return {box:t.classList.contains('hidden')?null:[t.querySelector('header').textContent,...[...t.querySelectorAll('b')].slice(0,4).map(b=>num(b.textContent))],
            forming:p&&[p.open,p.high,p.low,p.close],cursor:s.cursor(),line:l&&!l.hidden?+l.dataset.index:null,o:num(document.getElementById('openVal').textContent),h:num(document.getElementById('highVal').textContent)};}"""

        def hover(i):
            x = page.evaluate('i=>MSASStudio.pane.geo().xAt(i)', i)
            page.mouse.move(box['x'] + x - 2, box['y'] + 200)
            page.mouse.move(box['x'] + x, box['y'] + 200)
            page.wait_for_timeout(300)
            return self.p2.evaluate(read)
        got = hover(n)
        self.assertEqual(got['line'], got['cursor'] + 1)
        self.assertRegex(got['box'][0], r'^\d{4}-\d\d-\d\d \d\d:\d\d$')
        for a, b in zip(got['box'][1:] + [got['o'], got['h']], got['forming'] + got['forming'][:2]):
            self.assertAlmostEqual(a, b, delta=.005)
        closed = hover(n - 20)                                                 # a candle whose M15 candle is closed is not touched by it
        self.assertLessEqual(closed['line'], closed['cursor'])
        self.assertNotIn(' · ', closed['box'][0])
        self.goto(self.p2, 45)                                                 # chart 2 in the past: nothing after its cursor
        self.assertIsNone(hover(n)['box'])


for _name in [x for x in dir(LB.LiveFrames) if x.startswith('test_')]:         # only the helpers are inherited
    setattr(F5Forming, _name, None)


class F5Offline(unittest.TestCase):
    def test_single_file_build_shows_the_synced_box_in_both_directions(self):
        import build_standalone
        out = ROOT / 'qa-artifacts' / f'fb5_offline_{os.getpid()}.html'
        out.parent.mkdir(exist_ok=True)
        out.write_text(build_standalone.build(), encoding='utf-8')
        self.addCleanup(out.unlink)
        ctx = LB.BROWSER.new_context(viewport={'width': 1366, 'height': 768}, offline=True, reduced_motion='reduce')
        self.addCleanup(ctx.close)
        page, errs = ctx.new_page(), []
        page.on('pageerror', lambda e: errs.append(str(e)))
        page.goto(out.as_uri() + '?diagnostics=1')
        page.wait_for_function('window.MSASStudio&&MSASStudio.pane.candles().length>0')
        page.click('#layoutMenu')
        page.click('[data-layout="2v"]')
        page.wait_for_function('MSASLayout.stats().got.source>0', timeout=20000)
        page.click('#syncCrosshair')
        page.keyboard.press('Escape')
        page.wait_for_timeout(500)
        p2 = next(f for f in page.frames if 'pane=2' in f.url)
        for source, target in ((page, p2), (p2, page)):
            box = source.locator('#chart').bounding_box()
            x, y = source.evaluate('(g=>[g.xAt(g.first+8),(g.top+g.bottom)/2])(MSASStudio.pane.geo())')
            page.mouse.move(box['x'] + x, box['y'] + y)
            page.wait_for_timeout(400)
            got = target.evaluate(PANE)
            self.assertIsNotNone(got['box'])
            self.assertEqual(got['box']['time'], got['marked']['time'])
        self.assertEqual(errs, [])


if __name__ == '__main__':
    unittest.main()
