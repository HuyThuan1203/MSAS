"""Feedback 6 (owner deck of 28 December 2026) in real Chromium: price axis (A), session lines (C), running candle and last price (D), daily use (X).

Test names carry the case ids of docs/v7/FEEDBACK6_TRACE.md. All candles are synthetic. Drawings (B, E): tests/test_fb6_drawings_browser.py.
"""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / p) for p in ('tests', 'scripts', 'app', '.')]
import fb_u1_support as U  # noqa: E402
import test_fb4_layout_browser as L  # noqa: E402
import test_fb5_sessions_browser as S  # noqa: E402
import test_v71_ui_live as V  # noqa: E402
import v71_ui_harness as H  # noqa: E402

MIN = 60_000
SETS = {f'm{m}': S.feed('2026-12-14T00:00', 3 * 1440 // m + 8, m, {'2026-12-16T01:30': (105, 99), '2026-12-16T03:00': (101, 95), '2026-12-16T07:00': (104.5, 97)})
        for m in (1, 3, 5, 15, 30)}
SETS['short'] = S.feed('2026-12-14T00:00', 12, 15)
SETS['trend'] = S.SETS['trend']
SETS['a'] = L.SETS['a']
COLORS = set(S.COLORS.values())

# Every text of a frame with the room it really takes, every stroke with its dashes and cap, every rectangle with its opacity.
FRAME = r"""
window.__ops=[];window.__layer=[];window.__frames=0;                       // __layer: the drawing in hand, on its own canvas
(()=>{const P=CanvasRenderingContext2D.prototype,wrap=(n,f)=>{const o=P[n];P[n]=function(...a){const id=this.canvas?.id;if(id==='chart'||id==='drawLayer')f(this,a,id==='chart');return o.apply(this,a);};};
 let path=[];
 const add=(c,o)=>(c.canvas.id==='chart'?window.__ops:window.__layer).push(o);
 wrap('clearRect',(c,a,chart)=>{if(chart){window.__ops=[];window.__frames++;}else window.__layer=[];path=[];});
 wrap('beginPath',()=>{path=[];});
 wrap('moveTo',(c,a)=>path.push(a));wrap('lineTo',(c,a)=>path.push(a));
 wrap('stroke',c=>add(c,{k:'line',color:String(c.strokeStyle),w:c.lineWidth,p:path.slice(),dash:[...c.getLineDash()].map(x=>+x.toFixed(3)),cap:c.lineCap,alpha:c.globalAlpha}));
 wrap('fillRect',(c,a)=>add(c,{k:'rect',color:String(c.fillStyle),x:a[0],y:a[1],w:a[2],h:a[3],alpha:c.globalAlpha}));
 wrap('fillText',(c,a)=>{const w=c.measureText(a[0]).width,x=c.textAlign==='center'?a[1]-w/2:c.textAlign==='right'||c.textAlign==='end'?a[1]-w:a[1];
  add(c,{k:'text',text:String(a[0]),x1:x,x2:x+w,y:a[2]});});
})();
"""


def setUpModule():
    L.PW, L.BROWSER = H.require_browser()
    L.SERVER = H.Server().__enter__()
    for k, body in SETS.items():
        L.IDS[k] = S.IDS[k] = U.import_csv(L.SERVER.base, body, k + '.csv')


def tearDownModule():
    L.tearDownModule()


ops = lambda frame, kind=None: [o for o in frame.evaluate('window.__ops') if not kind or o['k'] == kind]
reserve = lambda v: v['w'] - v['left'] - v['innerW']


def payload(closes, minutes=1, start='2026-12-16T13:00:00', name='live:test:KIT:M1', live=True, wick=1.0, **meta):
    """A chart payload for MSASStudio.load: synthetic candles around the given closes."""
    rows, p, t0 = [], closes[0], S.ms(start)
    for i, c in enumerate(closes):
        at = S.datetime.fromtimestamp((t0 + i * minutes * MIN) / 1000, S.UTC)
        rows.append({'index': i, 'time': f'{at:%Y-%m-%d %H:%M:%S}+00:00', 'open': p, 'high': max(p, c) + wick, 'low': min(p, c) - wick, 'close': c, 'volume': None})
        p = c
    return {'candles': rows, 'dataset': {'id': name, 'name': 'KIT', 'filename': 'kit', 'live': live},
            'meta': {'timeframe': f'M{minutes}', 'interval_seconds': minutes * 60, 'rows': len(rows), 'volume_present': False, 'timezone': 'UTC', **meta}, 'warnings': []}


class One(unittest.TestCase):
    def open(self, w=1440, h=900, **kw):
        kw.setdefault('init', (FRAME,))
        ctx, self.page = U.open_page(L.BROWSER, L.SERVER.base, w, h, **kw)
        self.addCleanup(ctx.close)
        return self.page

    def tearDown(self):
        if getattr(self, 'page', None):
            self.assertEqual(self.page.errs, [])

    def width(self, w):
        """The canvas itself gets this width; the page around it stays as it is."""
        self.page.evaluate("w=>{const b=document.getElementById('chartBox');b.style.width=w+'px';b.style.maxWidth='none';b.style.minWidth='0';}", w)
        self.page.wait_for_function('w=>Math.abs(MSASStudio.viewport().w-w)<.6', arg=w, timeout=5000)
        self.page.wait_for_timeout(120)
        return U.vp(self.page)

    def load(self, data):
        if data['dataset']['live']:                                          # this server has no feed to answer the question for M15 history
            self.page.route('**/api/live/**', lambda r: r.fulfill(json={'provider': 'test', 'symbol': 'KIT', 'rows': [], 'stale': False, 'next_ms': 0}))
        self.page.evaluate('p=>MSASStudio.load(p)', data)
        U.goto_index(self.page, len(data['candles']) - 1)
        return U.vp(self.page)

    def axis_is_clean(self, v, tag=''):
        """Nothing on the price axis is cut, stands in the plot or on another label."""
        right, texts = v['left'] + v['innerW'], [o for o in ops(self.page, 'text') if o['x1'] >= v['left'] + v['innerW'] - .5]
        self.assertTrue(texts, tag)
        for o in texts:
            self.assertGreaterEqual(o['x1'], right + (5.9 if o['y'] <= v['bottom'] + 4 else 2), (tag, o))       # below: the name of the clock
            self.assertLessEqual(o['x2'], v['w'] - 3.9, (tag, o))
        rows = sorted((o for o in texts if o['y'] <= v['bottom'] + 4), key=lambda o: o['y'])
        for a, b in zip(rows, rows[1:]):
            self.assertGreaterEqual(b['y'] - a['y'], 9, (tag, a, b))
        return texts


class A_PriceAxis(One):
    def test_a01_the_plot_ends_where_the_axis_begins(self):
        page = self.open()
        for layers in ({}, {'mhml': False, 'reversal': False, 'internal': False}):
            for k, on in layers.items():
                page.evaluate('([k,v])=>MSASSettings.set(k,v)', [k, on])
            v = self.width(1280)
            self.assertLess(reserve(v), 100, 'was 196: 104 px of an empty strip and 92 px of axis')
            texts = self.axis_is_clean(v)
            self.assertLess(min(o['x1'] for o in texts) - v['left'] - v['innerW'], 18, 'the widest label uses the whole axis')
            self.assertEqual(max(o['x2'] for o in texts), v['w'] - 8, 'prices stand right')
            self.assertGreater(v['innerW'] / v['w'], .9)

    def test_a03_one_layout_at_every_width(self):
        self.open()
        seen = {}
        for w in (360, 479, 480, 481, 759, 760, 761, 1024, 1280):
            v = self.width(w)
            seen[w] = (reserve(v), v['left'])
            self.axis_is_clean(v, w)
            x, y = v['left'] + 20.3 * v['step'], v['top'] + 60                  # the pointer finds the slot that is drawn there
            b = U.box(self.page)
            self.page.mouse.move(b['x'] + x, b['y'] + y)
            self.page.wait_for_timeout(60)
            at = self.page.evaluate("()=>{const a=document.getElementById('crosshair').getBoundingClientRect(),c=document.getElementById('chart').getBoundingClientRect();return a.left+.5-c.left;}")
            slot = v['left'] + (int((x - v['left']) / v['step']) + .5) * v['step']
            self.assertAlmostEqual(at, slot, delta=1, msg=w)
        self.assertEqual(len(set(seen.values())), 1, seen)

    def test_a05_prices_of_every_size_are_whole_and_levels_stay_on_their_price(self):
        self.open()
        wave = [((i * 7919) % 23 - 11) * .5 + (9 if i // 9 % 2 else -9) for i in range(80)]
        for tag, f, wick in (('long', lambda d: 1234567.89 + d * 100, 30), ('negative', lambda d: -37.63 + d, .5), ('across zero', lambda d: d, .5), ('tiny', lambda d: .00001234 + d * 1e-7, 2e-8), ('usual', lambda d: 3000 + d, 1)):
            for w in (360, 1280):
                with self.subTest(tag, w=w):
                    self.load(payload([round(f(d), 10) for d in wave], 15, name='kit-' + tag, live=False, wick=wick))
                    v = self.width(w)
                    texts = self.axis_is_clean(v, tag)
                    last = self.page.evaluate('MSASStudio.snapshot().candles.at(-1).close')
                    self.assertTrue(any(re.fullmatch(r'-?[\d,]+(\.\d+)?', o['text']) and abs(float(o['text'].replace(',', '')) - last) <= abs(last) * 1e-4 + 1e-12 for o in texts), (last, [o['text'] for o in texts]))
                    self.assertGreater(len({o['text'] for o in texts}), 3, 'the scale is readable: no two equal ticks')
                    badges = self.page.evaluate('MSASStudio.badges()')['placed']
                    ex = self.page.evaluate('MSASStudio.snapshot().analysis.advanced.external')
                    for b in badges:
                        p = {'MH': ex['majorHigh'], 'ML': ex['majorLow']}.get(b['id'])
                        if p:
                            self.assertAlmostEqual(b['anchorY'], v['top'] + (v['max'] - p['price']) / (v['max'] - v['min']) * v['innerH'], delta=.01)

    def test_a06_reading_place_and_scale_survive_a_resize_and_reset_on_their_own(self):
        page = self.open()
        self.load(payload([100 + (i * 7919 % 23 - 11) * .3 for i in range(90)]))
        v, b = U.vp(page), U.box(page)
        page.mouse.move(b['x'] + v['left'] + v['innerW'] * .7, b['y'] + 200)
        page.mouse.wheel(300, 0)                                             # into the future space
        page.wait_for_timeout(200)
        v = U.vp(page)
        self.assertGreater(v['ahead'], 0)
        page.mouse.wheel(0, 120)                                             # a zoom keeps what the pointer stands on
        page.wait_for_timeout(200)
        z = U.vp(page)
        under = lambda q: q['first'] + (v['left'] + v['innerW'] * .7 - q['left']) / q['step']
        self.assertGreater(z['count'], v['count'])
        self.assertAlmostEqual(under(z), under(v), delta=1.01)
        n, cur = z['ahead'], z['current']
        for w in (700, 480, 1160):
            self.assertEqual((self.width(w)['ahead'], U.vp(page)['current']), (n, cur), w)
        page.mouse.move(U.axis_x(page), b['y'] + 250)                        # the axis is where the plot ends
        page.mouse.down()
        page.mouse.move(U.axis_x(page), b['y'] + 310, steps=4)
        page.mouse.up()
        page.wait_for_timeout(150)
        self.assertTrue(U.vp(page)['yManual'])
        page.keyboard.press('r')
        page.wait_for_timeout(250)
        v = U.vp(page)
        self.assertEqual((v['yManual'], v['ahead']), (False, n), 'the price reset does not touch the time')
        page.keyboard.press('End')
        page.wait_for_timeout(250)
        self.assertEqual((U.vp(page)['ahead'], U.vp(page)['following']), (0, True))

    def test_a07_few_candles_keep_their_width(self):
        page = self.open()
        H.load_dataset(page, L.IDS['short'], 11)
        for w in (1280, 480):
            v = self.width(w)
            self.assertAlmostEqual(v['step'], v['innerW'] / v['count'], places=6)
            self.assertEqual((v['count'], v['rows']), (40, 12))
            mid = lambda o: o['x'] + o['w'] / 2
            slots = {round((mid(o) - v['left']) / v['step'] - .5) for o in ops(page, 'rect') if v['step'] / 3 < o['w'] < v['step'] and o['color'] in ('#ffffff', '#66bb6a')}
            self.assertEqual(slots, set(range(12)), 'only the candles that exist')


class A_Split(L.Base):
    def test_a02_two_charts_of_one_size_have_one_layout(self):
        page = self.open('2v', sync=('symbol', 'crosshair'), w=1920, a=('trend', 'M15'), index=150)
        self.goto(self.p2, 150)
        a, b = U.vp(page), self.p2.evaluate('MSASStudio.viewport()')
        self.assertAlmostEqual(a['w'], b['w'], delta=2)
        self.assertAlmostEqual(reserve(a), reserve(b), delta=2)
        self.assertEqual((a['left'], a['first'], a['count']), (b['left'], b['first'], b['count']))
        x, y = self.point(page, 140)
        page.mouse.move(x, y)
        page.wait_for_timeout(250)
        own = page.evaluate("document.getElementById('crosshair').getBoundingClientRect().left-document.getElementById('chart').getBoundingClientRect().left")
        there = self.p2.evaluate("document.getElementById('syncCross').querySelector('i').getBoundingClientRect().left-document.getElementById('chart').getBoundingClientRect().left")
        self.assertAlmostEqual(own, there, delta=2)

    def test_a04_the_divider_gives_each_chart_its_own_size(self):
        for layout, k in (('2v', 'x'), ('2h', 'y')):
            with self.subTest(layout):
                page = self.open(layout, w=1920, h=1000)
                size = {'x': 'width', 'y': 'height'}[k]
                for want in (20, 50, 80):
                    d, a, b = self.rect('#paneDivider'), self.rect('.chart-panel'), self.rect('#pane2')
                    at, total = [d['x'] + d['width'] / 2, d['y'] + d['height'] / 2], a[size] + b[size]
                    page.mouse.move(*at)
                    page.mouse.down()
                    at[k == 'y'] += (want / 100 - a[size] / total) * total
                    page.mouse.move(*at, steps=6)
                    page.mouse.up()
                    page.wait_for_timeout(300)
                    self.assertAlmostEqual(page.evaluate('MSASLayout.state().ratio'), want, delta=3)
                    for f in (page, self.p2):
                        v, r = f.evaluate('MSASStudio.viewport()'), f.evaluate("(r=>[r.width,r.height])(document.getElementById('chart').getBoundingClientRect())")
                        self.assertAlmostEqual(v['w'], r[0], delta=1)
                        self.assertAlmostEqual(v['h'], r[1], delta=1)
                        self.assertGreater(v['innerH'], 30, 'the smallest chart still shows its candles')
                    small = self.p2 if want == 80 else page
                    self.assertTrue(small.evaluate("['datasetSelect','dataTimeframe'].every(i=>{const e=document.getElementById(i);if(!e.offsetParent)return true;const r=e.getBoundingClientRect();return r.left>=-1&&r.right<=innerWidth+1;})"))
                page.reload(wait_until='networkidle')
                page.wait_for_function(L.READY)
                self.assertAlmostEqual(page.evaluate('MSASLayout.state().ratio'), 80, delta=1)


class C_Sessions(One):
    lines = lambda self: [o for o in ops(self.page, 'line') if o['color'] in COLORS]

    def test_c01_solid_lines_without_names_on_every_valid_timeframe(self):
        page = self.open()
        for m in (1, 3, 5, 15, 30):
            H.load_dataset(page, L.IDS[f'm{m}'], (2 * 1440 + 720) // m - 1)     # closes 16 December 12:00Z
            for lang in ('en', 'vi'):
                page.select_option('#languageSelect', lang)
                page.wait_for_timeout(200)
                st = page.evaluate('MSASSessions.state()')
                got = {(x['session'], x['side']): x['level'] for x in st['levels'] if x['start'] >= S.ms('2026-12-16T00:00')}
                self.assertEqual(got, {('asia', 'high'): 105, ('asia', 'low'): 95, ('london', 'high'): 104.5, ('london', 'low'): 97}, m)
                drawn, v = self.lines(), U.vp(page)
                self.assertEqual(len(drawn), len(st['lines']))
                self.assertTrue(all(o['dash'] == [] and o['w'] == 1 for o in drawn), drawn)
                for q in st['lines']:
                    self.assertAlmostEqual(q['y'], v['top'] + (v['max'] - q['level']) / (v['max'] - v['min']) * v['innerH'], delta=.51)
                self.assertFalse([o for o in ops(page, 'text') if re.search(r'asia|london|NY (AM|PM)|(Á|Âu) ', o['text'], re.I)])

    def test_c02_nothing_above_30_minutes_and_everything_is_back(self):
        page = self.open()
        H.load_dataset(page, L.IDS['m30'], 119)
        full = page.evaluate('MSASSessions.state().levels')
        self.assertTrue(full and self.lines())
        seen = []
        page.on('request', lambda r: seen.append(r.url) if 'companion' in r.url else None)
        for tf in ('H1', 'H2', 'H4', 'D1'):
            if not page.locator(f'#dataTimeframe option[value={tf}]').count():
                continue
            page.select_option('#dataTimeframe', tf)
            page.wait_for_function('tf=>MSASStudio.pane.info().tf===tf', arg=tf)
            page.wait_for_timeout(200)
            st = page.evaluate('MSASSessions.state()')
            self.assertEqual((st['levels'], st['lines'], st['reason'], self.lines()), ([], [], 'tf', []), tf)
        page.select_option('#dataTimeframe', 'M30')
        page.wait_for_function("MSASStudio.pane.info().tf==='M30'")
        U.goto_index(page, 119)
        self.assertEqual(page.evaluate('MSASSessions.state().levels'), full)
        self.assertTrue(self.lines())
        self.assertEqual(seen, [])

    def test_c04_an_old_configuration_with_names(self):
        old = {'v': 1, 'days': 3, 'labels': True, 'stop': True, 'asia': {'on': False, 'color': '#112233'}, 'london': {'on': True, 'color': '#aa5500'}}
        page = self.open(storage=f"localStorage.setItem('msas.sessions.v1',{json.dumps(json.dumps(old))})")
        H.load_dataset(page, L.IDS['m15'], 239)
        got = page.evaluate('MSASSessions.get()')
        self.assertEqual((got['days'], got['stop'], got['asia'], got['london'], 'labels' in got), (3, True, old['asia'], old['london'], False))
        drawn = [o for o in ops(page, 'line') if o['color'] == '#aa5500']
        self.assertTrue(drawn and all(o['dash'] == [] for o in drawn))
        self.assertFalse([o for o in ops(page, 'text') if 'London' in o['text']])
        page.click('#openSettings')
        page.locator('details[data-group="sessions"] summary').click()
        self.assertEqual(page.locator('#sessLabels').count(), 0)
        self.assertNotRegex(page.inner_text('details[data-group="sessions"]'), r'(?i)line name|label')
        page.select_option('#sessDays', '2')
        page.keyboard.press('Escape')
        page.reload(wait_until='networkidle')
        got = page.evaluate('MSASSessions.get()')
        self.assertEqual((got['days'], got['stop'], got['london']['color'], got['asia']['on']), (2, True, '#aa5500', False))

    def test_c06_other_lines_keep_their_own_look(self):
        """Session line, MH/ML, S+ and last price in one frame, also while the start of a level is panned out of the view."""
        page = self.open()
        H.load_dataset(page, L.IDS['trend'], 200)
        kinds = set()
        for index in (150, 171, 200, 235):
            U.goto_index(page, index)
            page.evaluate('MSASStudio.redraw()')
            page.wait_for_timeout(100)
            for o in ops(page, 'line'):
                if o['color'] in COLORS:
                    self.assertEqual((o['dash'], o['w'], o['cap']), ([], 1, 'butt'))
                    kinds.add('session')
                elif o['color'] in ('#1c529a', '#00745a') and o['dash']:
                    self.assertEqual((o['dash'], o['cap']), ([7, 4], 'butt'))
                    kinds.add('major')
                elif o['cap'] == 'round':
                    self.assertEqual((o['dash'], o['w']), ([.01, 4], 1.5))
                    kinds.add('price')
        self.assertEqual(kinds, {'session', 'major', 'price'})

    def test_c07_an_unknown_step_draws_nothing_and_says_why(self):
        page = self.open()
        for secs in (None, 0):
            p = payload([100 + i % 5 for i in range(300)], 15, '2026-12-14T00:00:00', name=f'kit-step-{secs}', live=False)
            p['meta'].update(interval_seconds=secs, timeframe='')
            for c in p['candles']:
                c.pop('open_ms', None)
            self.load(p)
            st = page.evaluate('MSASSessions.state()')
            if st['reason'] == '':                                           # the candles themselves say 15 minutes
                self.assertTrue(st['levels'])
                continue
            self.assertEqual((st['reason'], st['lines']), ('step', []))
            page.click('#openSettings')
            page.locator('details[data-group="sessions"]').evaluate('e=>{e.open=true;}')
            self.assertTrue(page.inner_text('#sessStatus').strip())
            page.keyboard.press('Escape')


class C_Live(S.LiveCharts):
    """Only the case below: the inherited ones run in their own module."""

    def test_c03_only_the_valid_chart_asks_and_a_late_answer_is_dropped(self):
        page = self.start('M15', 'H4', others=('M5', 'M15', 'M30', 'H1', 'H4'))
        p2 = next(f for f in page.frames if 'pane=2' in f.url)
        self.assertEqual(self.got(page), self.expect(self.live.T0 + 60 * MIN))
        self.assertEqual((self.got(p2), p2.evaluate('MSASSessions.state().asks')), ([], 0))
        held = []
        page.route('**/api/live/companion*', lambda r: held.append(r))
        page.evaluate('MSASSessions.refresh()')
        page.wait_for_function('MSASSessions.state().asking')
        page.select_option('#liveTimeframe', 'H1')                           # the chart leaves the valid timeframes while its question is open
        page.wait_for_function("MSASStudio.pane.info().tf==='H1'", timeout=15000)
        page.unroute('**/api/live/companion*')
        for r in held:
            try:
                r.continue_()
            except Exception:
                pass                                                         # the page had given it up
        p2.select_option('#liveTimeframe', 'M30')
        p2.wait_for_function("MSASStudio.pane.info().tf==='M30'&&MSASSessions.state().last!==null", timeout=20000)
        page.wait_for_timeout(300)
        self.assertEqual((self.got(page), page.evaluate('MSASSessions.state().reason')), ([], 'tf'))
        self.assertEqual(self.got(p2), self.expect(self.live.T0 + 60 * MIN))


for _name in [n for n in dir(S.LiveCharts) if n.startswith('test_')]:
    setattr(C_Live, _name, None)


# The sequence of the feedback kit (03_DATA.json): rising, falling, doji, long wicks; then the close, sent twice; then the next minute.
SEED = {'time': '2026-12-16 14:29:00+00:00', 'open': 99, 'high': 102, 'low': 98, 'close': 100, 'volume': None}
PARTIALS = [{'time': '2026-12-16T14:30:00.000Z', 'open': 100, 'high': h, 'low': lo, 'close': c} for h, lo, c in ((102, 100, 101), (103, 97, 98), (104, 96, 100), (105, 96, 104))]
NEXT = {'time': '2026-12-16T14:31:00.000Z', 'open': 104, 'high': 104, 'low': 102, 'close': 103}
KNOWN = "JSON.stringify((()=>{const s=MSASStudio.snapshot();return [s.candles,s.analysis,s.headAnalysis,MSASSessions.state().levels,MSASStudio.fvg().projection,MSASStudio.projection()];})())"


class D_Running(One):
    def start(self, n=89, **kw):
        page = self.open(**kw)
        p = payload([100 + (i * 7919 % 23 - 11) * .25 for i in range(n)])
        p['candles'].append({**SEED, 'index': n})
        self.load(p)
        self.n = n
        return page

    def tick(self, c):
        self.page.evaluate('c=>MSASStudio.setPartial(c)', c)
        self.page.wait_for_timeout(120)

    def candle(self, i):
        """What is painted in one slot: (colour, opacity, x from the middle, width, y, height)."""
        v = U.vp(self.page)
        mid = v['left'] + (i - v['first'] + .5) * v['step']
        return [(o['color'], o['alpha'], round(o['x'] - mid), round(o['w'], 1), o['y'], o['h']) for o in ops(self.page, 'rect') if abs(o['x'] + o['w'] / 2 - mid) < v['step'] / 2 and o['w'] < v['step']]

    def quote(self):
        """The last price the axis names: the text at the height of the dotted line."""
        (line,), _ = self.price()
        return next(o['text'] for o in ops(self.page, 'text') if abs(o['y'] - 4 - line['p'][0][1]) < 3 and re.match(r'[\d,.]+$', o['text']) and o['x1'] > line['p'][1][0])

    def price(self):
        """The dotted last-price line, and the geometry of its frame."""
        v = U.vp(self.page)
        dots = [o for o in ops(self.page, 'line') if o['cap'] == 'round']
        return dots, v

    def test_d01_every_kind_of_running_candle_looks_like_a_closed_one(self):
        page = self.start()
        y = lambda p: (lambda v: v['top'] + (v['max'] - p) / (v['max'] - v['min']) * v['innerH'])(U.vp(page))
        for c in PARTIALS:
            self.tick(c)
            run = self.candle(self.n + 1)
            wicks = [r for r in run if r[0] == '#000000' and r[1] == 1]
            self.assertTrue(run and wicks, run)
            self.assertAlmostEqual(min(r[4] for r in run), y(c['high']), delta=1.1)
            self.assertAlmostEqual(max(r[4] + r[5] for r in run), y(c['low']), delta=1.1)
            body = {'#ffffff': 1.0, '#66bb6a': .9}
            fill = {(r[0], r[1]) for r in run if r[0] in body}
            if c['close'] != c['open']:
                self.assertEqual(fill, {('#ffffff', 1) if c['close'] > c['open'] else ('#66bb6a', .9)})
            self.assertFalse([o for o in ops(page, 'line') if o['dash'] == [3, 3]], 'no ghost')
            self.assertFalse([o for o in ops(page, 'text') if re.search('FORMING|ĐANG CHẠY|ĐANG HÌNH', o['text'])])
            self.assertEqual(page.evaluate('!!MSASStudio.pane.forming()'), True)
        # closed with the same values it is painted with the same rectangles
        last = PARTIALS[-1]
        run = self.candle(self.n + 1)
        self.assertEqual(self.close(last), 'ok')
        page.wait_for_timeout(300)
        self.assertEqual([r[:4] for r in self.candle(self.n + 1)], [r[:4] for r in run])
        b, v = U.box(page), U.vp(page)
        for lang in ('en', 'vi'):
            page.select_option('#languageSelect', lang)
            self.tick(NEXT)
            page.mouse.move(b['x'] + v['left'] + v['innerW'] - v['step'] * .5, b['y'] + 200)
            page.wait_for_timeout(120)
            self.assertNotRegex(page.inner_text('body'), r'FORMING|ĐANG HÌNH THÀNH')
            U.park(page)

    def close(self, c):
        return self.page.evaluate("([c,i])=>MSASStudio.appendClosed({...c,index:i,time:c.time.replace('T',' ').replace('.000Z','+00:00'),volume:null})", [c, self.n + 1])

    def test_d02_one_quote_in_line_pill_and_candle_and_one_candle_per_minute(self):
        page = self.start()
        for c in PARTIALS:
            self.tick(c)
            dots, v = self.price()
            self.assertEqual(len(dots), 1)
            (x1, y1), (x2, y2) = dots[0]['p']
            want = v['top'] + (v['max'] - c['close']) / (v['max'] - v['min']) * v['innerH']
            self.assertAlmostEqual(y1, want, delta=.6)
            self.assertEqual((y1, x1, dots[0]['dash'], dots[0]['w']), (y2, v['left'], [.01, 4], 1.5))
            self.assertAlmostEqual(x2, v['left'] + v['innerW'] + 6, delta=.01, msg='dots reach the label')
            pill = [o for o in ops(page, 'text') if o['text'] == f"{c['close']:,.2f}" and abs(o['y'] - 4 - want) < 3]
            self.assertTrue(pill, [o for o in ops(page, 'text')])
        self.assertEqual((self.close(PARTIALS[-1]), self.close(PARTIALS[-1])), ('ok', 'duplicate'))
        page.wait_for_timeout(300)
        self.assertEqual((U.vp(page)['rows'], page.evaluate('MSASStudio.pane.forming()')), (self.n + 2, None))
        self.tick(PARTIALS[0])                                               # a late packet of the closed minute
        self.assertIsNone(page.evaluate('MSASStudio.pane.forming()'))
        self.tick(NEXT)
        self.assertEqual((self.quote(), U.vp(page)['rows']), ('103.00', self.n + 2))

    def test_d03_a_hundred_ticks_change_no_result(self):
        page = self.start()
        before, seen = page.evaluate(KNOWN), page.evaluate("[document.querySelectorAll('#eventList li,.toast').length,MSASStudio.fvg().notices]")
        page.evaluate("""c=>{for(let i=0;i<100;i++)MSASStudio.setPartial({...c,high:c.high+i,low:c.low-i,close:c.close+(i%2?i:-i)*.5});}""", PARTIALS[0])
        page.wait_for_timeout(300)
        self.assertEqual(page.evaluate(KNOWN), before)
        self.assertEqual(page.evaluate("[document.querySelectorAll('#eventList li,.toast').length,MSASStudio.fvg().notices]"), seen)

    def test_d04_replay_never_shows_the_running_candle(self):
        page = self.start()
        self.tick({**PARTIALS[0], 'high': 140, 'close': 139})
        self.assertGreater(U.vp(page)['max'], 139)
        page.keyboard.press('ArrowLeft')
        page.wait_for_timeout(400)
        v = U.vp(page)
        self.assertEqual(v['current'], self.n - 1)
        self.assertLess(v['max'], 139, 'the scale of the past knows nothing of the running price')
        self.assertFalse([o for o in ops(page, 'text') if o['text'].startswith('139')])
        self.assertIsNone(page.evaluate('MSASStudio.pane.forming()'))
        page.keyboard.press('End')
        page.wait_for_timeout(400)
        self.assertGreater(U.vp(page)['max'], 139)

    def test_d06_a_locked_scale_stays_and_the_label_points_outside(self):
        page = self.start()
        b = U.box(page)
        U.drag(page, U.axis_x(page), b['y'] + 200, 0, 30)
        v = U.vp(page)
        self.assertTrue(v['yManual'])
        for price, arrow in ((round(v['max'] + 50, 2), '▲'), (round(v['min'] - 50, 2), '▼')):
            self.tick({**PARTIALS[0], 'high': max(102, price), 'low': min(100, price), 'close': price})
            now = U.vp(page)
            self.assertEqual((now['min'], now['max']), (v['min'], v['max']), 'no automatic reset')
            dots, _ = self.price()
            self.assertEqual(dots, [], 'no line at a wrong price')
            texts = ops(page, 'text')
            self.assertTrue([o for o in texts if o['text'] == arrow] and [o for o in texts if o['text'] == f'{price:,.2f}'], [o['text'] for o in texts])
        page.evaluate("MSASSettings.set('priceLabels',false)")
        page.wait_for_timeout(200)
        self.assertFalse([o for o in ops(page, 'text') if o['text'] in '▲▼'])
        page.evaluate("MSASSettings.set('priceLabels',true)")
        page.wait_for_timeout(200)
        self.assertTrue([o for o in ops(page, 'text') if o['text'] == '▼'])

    def test_d07_bursts_late_and_broken_packets(self):
        page = self.start()
        got = page.evaluate("""([a,n])=>new Promise(done=>requestAnimationFrame(()=>{const f=window.__frames;
          for(let i=0;i<200;i++)MSASStudio.setPartial({...a,close:a.close+i*.005});
          requestAnimationFrame(()=>requestAnimationFrame(()=>done(window.__frames-f)));}))""", [PARTIALS[0], NEXT])
        self.assertLessEqual(got, 2, 'two hundred ticks, one picture')
        self.assertEqual(self.quote(), '101.995')
        self.tick(NEXT)
        for bad in (PARTIALS[1], {**NEXT, 'close': None}, {**NEXT, 'time': 'nonsense'}, {**NEXT, 'high': 'x'}):
            self.tick(bad)
            self.assertEqual((page.evaluate('MSASStudio.pane.forming().open'), self.quote()), (S.ms('2026-12-16T14:31:00'), '103.00'), bad)
        self.tick({**NEXT, 'close': 102.5})                                  # the same moment again: the last valid value counts
        self.assertEqual(self.quote(), '102.50')


class D_Feed(unittest.TestCase):
    def test_d05_late_stale_error_and_back(self):
        live = V.Live(60)
        self.addCleanup(live.stop)
        ctx, page = U.open_live(L.BROWSER, live.base, init=[FRAME])
        self.addCleanup(ctx.close)
        page.evaluate("()=>{const c=MSASStudio.pane.candles().at(-1);MSASStudio.setPartial({...c,time:new Date(Date.parse(c.time)+60000).toISOString()});}")
        place, texts = [], lambda: [o['text'] for o in ops(page, 'text')]
        for state, word in (('live', None), ('delayed', r'DELAYED|LATE'), ('stale', 'STALE'), ('offline', 'OFFLINE'), ('live', None)):
            page.evaluate('s=>MSASStudio.setLiveStatus({status:s,freshness_ms:s==="live"?1000:754000})', state)
            page.wait_for_timeout(250)
            v = U.vp(page)
            place.append((v['innerW'], v['step']))
            said = ' '.join(texts())
            if word:
                self.assertRegex(said, word)
                self.assertRegex(said, r'\d+ ?(s|m|min|h)\b')
                for o in ops(page, 'text'):
                    self.assertLessEqual(o['x2'], v['w'] - 3.9, o)
            else:
                self.assertNotRegex(said, 'DELAYED|LATE|STALE|OFFLINE')
        page.evaluate("MSASStudio.setLiveStatus({status:'error',detail:'boom'})")
        page.wait_for_timeout(250)
        self.assertFalse([o for o in ops(page, 'line') if o['cap'] == 'round'], 'no price that is not known')
        self.assertEqual(len(set(place)), 1, 'the state of the feed never moves the plot')
        page.evaluate('MSASStudio.setLiveStatus(null)')
        self.assertEqual(page.errs, [])


class X_DailyUse(L.Base):
    def test_x02_a_lost_pointer_never_leaves_a_drag(self):
        page = self.open('2v', w=1600)
        view = lambda f: f.evaluate('(v=>[v.first,v.min,v.max,v.yManual])(MSASStudio.viewport())')
        for end in ('blur', 'pointercancel', 'outside'):
            for f in (page, self.p2):
                other = self.p2 if f is page else page
                still = view(other)
                x, y = self.point(f, U.vp(page)['current'] - 5)
                page.mouse.move(x, y)
                page.mouse.down()
                page.mouse.move(x + 60, y + 5, steps=3)
                if end == 'blur':
                    f.evaluate("window.dispatchEvent(new Event('blur'))")
                elif end == 'pointercancel':
                    f.evaluate("document.getElementById('chart').dispatchEvent(new PointerEvent('pointercancel',{bubbles:true,pointerId:1}))")
                else:
                    page.mouse.move(x + 60, 2, steps=2)
                page.mouse.up()
                page.wait_for_timeout(150)
                was = view(f)
                page.mouse.move(x - 80, y + 40, steps=4)
                page.wait_for_timeout(100)
                self.assertEqual((view(f), view(other)), (was, still), end)

    def test_x04_language_and_panels_again_and_again(self):
        page = self.open('1', index=300)
        v = U.vp(page)
        for _ in range(6):
            for lang in ('vi', 'en'):
                page.select_option('#languageSelect', lang)
                page.keyboard.press('e')
        page.wait_for_timeout(300)
        now = U.vp(page)
        self.assertEqual([now[k] for k in ('first', 'count', 'current', 'yManual')], [v[k] for k in ('first', 'count', 'current', 'yManual')])
        self.assertLessEqual(page.locator('.toast').count(), 1)
        page.select_option('#languageSelect', 'vi')
        page.wait_for_timeout(200)
        text = page.inner_text('body')
        self.assertNotRegex(text, r'FORMING|Asia (High|Low)|Templates|Save as')


if __name__ == '__main__':
    unittest.main()
