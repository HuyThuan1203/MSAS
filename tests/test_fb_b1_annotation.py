"""Feedback B1 / UI-05 + LOG-01 in the REAL page (acceptance T01-T04 at UI level, T28, T29).

Real Chromium, real server, the canvas ops of #chart recorded as they are drawn. The synthetic series are the illustrative fixtures of
tests/test_fb_fixtures.js (not market data).

T01  up -> down -> up reversals: the chart draws ONE annotation (the newest S+ / B); every event stays in the audit.
T02  internal-only breaks: no annotation, no banner.
T03  same cursor re-rendered / dataset switched away and back / layer toggled: one annotation, stable id.
T04  seek backward and forward, switch dataset: the annotation depends only on the visible prefix and its own dataset.
T28  the annotation line sits at EXACTLY yAt(level) (data-to-pixel), starts at its start candle (clamped to the left edge), ends at the candle
     area; unchanged by pan / zoom / manual price range / DPR 2 / resize; its badge is in the gutter, never over candles.
T29  level badges, the reversal badge and the price pill never overlap; only badges move (with a leader), never a line; an out-of-range level
     is pinned (no line); no signal draws nothing.
Run: python -m unittest tests.test_fb_b1_annotation   (skips when Playwright/Chromium are missing)
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests')]
import fb_u1_support as U  # noqa: E402

H = U.H
PW = BROWSER = SERVER = None
FIX = None


def setUpModule():
    global PW, BROWSER, SERVER, FIX
    PW, BROWSER = H.require_browser()
    SERVER = H.Server().__enter__()
    out = subprocess.check_output(['node', '-e', "const F=require('./tests/test_fb_fixtures.js');const o={};for(const k of ['upDownUp','upDownUpMirror','internalOnly','breakDown'])o[k]=F[k];console.log(JSON.stringify(o))"],
                                  cwd=ROOT, text=True)
    FIX = json.loads(out)


def tearDownModule():
    SERVER.__exit__(None, None, None)
    BROWSER.close()
    PW.stop()


def load(page, name, rows, idx=None):
    payload = {'candles': [{'index': i, 'time': c['time'].replace('T', ' ').replace('Z', '+00:00'), 'source_time': '', 'open': c['open'], 'high': c['high'],
                            'low': c['low'], 'close': c['close'], 'volume': None} for i, c in enumerate(rows)],
               'meta': {'rows': len(rows), 'timeframe': 'M15', 'interval_seconds': 900, 'gaps': 0, 'volume_present': False, 'symbol': 'SYN'},
               'warnings': [], 'dataset': {'id': name, 'name': name, 'filename': name + '.csv', 'builtin': True}}
    page.evaluate('p=>MSASStudio.load(p)', payload)
    page.wait_for_function('n=>MSASStudio.datasetId()===n', arg=name)
    if idx is not None:
        U.goto_index(page, idx)
    page.wait_for_timeout(150)


def reversal_texts(page):
    return [o[1] for o in page.evaluate('window.__ops') if o[0] == 'text' and re.match(r'([▲▼] )?(MSS|CISD) ', o[1])]


def reversal_lines(page, color=None):
    out = []
    for o in page.evaluate('window.__ops'):
        if o[0] == 'stroke' and len(o[3]) == 2 and o[3][0][0] == 'M' and abs(o[3][0][2] - o[3][1][2]) < 1e-9 and o[2] in (1.5, 2) and not o[4] \
                and o[1] in ('#047760', '#b73c52') and (color is None or o[1] == color):
            out.append({'x1': o[3][0][1], 'x2': o[3][1][1], 'y': o[3][0][2], 'color': o[1]})
    return out


def y_of(v, price):
    return v['top'] + (v['max'] - price) / (v['max'] - v['min']) * v['innerH']


def x_of(v, i):
    return v['left'] + (i - v['first'] + .5) * v['step']


# Feedback 2 (owner, slide 4; policy fb2-major-slot-v1) supersedes the old contract where a CISD B took the slot: B (14, 17) never replaces the S+.
WANT = lambda t: None if t < 12 else 'major_reversal:12:1' if t < 15 else 'major_reversal:15:4'


# Feedback 3: these expectations pin the V7.1 Major selection (hand-built fixtures / owner-approved values), so the page runs with the MSS pullback
# filter OPEN (0-200 %) via its stored setting; the default 20-40 % is covered by tests/test_fb3_ui*.py. Expected values are unchanged.
OPEN_FILTER = "localStorage.setItem('msas.structure.v1',JSON.stringify({v:1,minPct:0,maxPct:200}))"


class Base(unittest.TestCase):
    W, Hh, DPR = 1440, 900, 1

    def setUp(self):
        self.ctx, self.page = U.open_page(BROWSER, SERVER.base, self.W, self.Hh, self.DPR, init=[U.TRACE],
                                          storage="localStorage.setItem('msas.prefs.v1',JSON.stringify({v:3,layers:{reversal:true,mhml:true,priceLabels:true}}));" + OPEN_FILTER)
        self.addCleanup(self.ctx.close)

    def tearDown(self):
        self.assertEqual(self.page.errs, [], 'console / page errors')


class TestSlot(Base):
    def test_t01_up_down_up_draws_only_the_newest_and_keeps_the_audit(self):
        page = self.page
        for name in ('upDownUp', 'upDownUpMirror'):
            load(page, 'b1-' + name, FIX[name], 0)
            for t in range(len(FIX[name])):
                U.goto_index(page, t)
                ann = page.evaluate('MSASStudio.annotation()')
                self.assertEqual(ann['id'] if ann else None, WANT(t), f'{name} @{t}')
                self.assertEqual(len(reversal_texts(page)), 1 if WANT(t) else 0, f'{name} @{t}: exactly one badge text')
                self.assertLessEqual(len(reversal_lines(page)), 1, f'{name} @{t}: never two reversal lines')
                banner = page.inner_text('#chartSignal') if page.evaluate("!document.getElementById('chartSignal').classList.contains('hidden')") else ''
                self.assertEqual(bool(banner), ann is not None and ann['at'] == t, f'{name} @{t}: banner only on the closing candle')
            ids = page.evaluate("MSASStudio.snapshot().analysis.advanced.events.filter(e=>['major_reversal','cisd'].includes(e.kind)).map(e=>e.id)")
            self.assertEqual(sorted(ids), sorted(['major_reversal:12:1', 'cisd:14:2', 'major_reversal:15:4', 'cisd:17:5']), 'the audit keeps every S+ / B')
        # direction colours: MSS down red, up green; the word and the arrow carry the kind
        load(page, 'b1-colour', FIX['upDownUp'], 12)
        self.assertEqual([l['color'] for l in reversal_lines(page)], ['#b73c52'])
        self.assertEqual(reversal_texts(page)[0][:5], 'MSS ↓')
        U.goto_index(page, 15)
        self.assertEqual([l['color'] for l in reversal_lines(page)], ['#047760'])
        self.assertEqual(reversal_texts(page)[0][:5], 'MSS ↑')
        U.goto_index(page, 14)   # the B on 14 does NOT replace the S+ of 12: the same MSS ↓ annotation stays
        self.assertEqual(reversal_texts(page)[0][:5], 'MSS ↓')
        U.goto_index(page, 17)   # nor does the B on 17 replace the S+ of 15
        self.assertEqual(reversal_texts(page)[0][:5], 'MSS ↑')

    def test_t01_c_never_occupies_the_slot_but_stays_in_the_audit(self):
        page = self.page
        rows = [{'time': '2026-01-05T00:%02d:00Z' % i, 'open': o, 'high': h, 'low': l, 'close': c}
                for i, (o, h, l, c) in enumerate([(p - .5, p + 1, p - 1, p) for p in [105, 90, 120, 100, 160]] +
                                                 [(115, 139, 114, 138), (138, 146, 137, 145), (142, 143, 117, 118), (118, 119, 98, 104)])]
        load(page, 'b1-cb', rows, 8)
        texts = reversal_texts(page)
        self.assertEqual(texts, [], 'a wick-only C and an early B are not a Major reversal: nothing is drawn (Feedback 2)')
        kinds = page.evaluate("MSASStudio.snapshot().analysis.advanced.events.filter(e=>e.at===8).map(e=>e.kind).sort()")
        self.assertEqual(kinds, ['cisd', 'mss_weak'], 'C and B both stay in the audit')

    def test_t02_internal_breaks_draw_nothing(self):
        page = self.page
        load(page, 'b1-internal', FIX['internalOnly'], 0)
        for t in range(len(FIX['internalOnly'])):
            U.goto_index(page, t)
            self.assertIsNone(page.evaluate('MSASStudio.annotation()'), f'@{t}')
            self.assertEqual(reversal_texts(page), [])
            self.assertTrue(page.evaluate("document.getElementById('chartSignal').classList.contains('hidden')"), f'@{t}: no banner')
        kinds = page.evaluate("MSASStudio.snapshot().analysis.advanced.events.map(e=>e.kind)")
        self.assertIn('internal_reversal', kinds, 'the fixture does break internally')

    def test_t03_rerender_and_context_round_trip_do_not_duplicate(self):
        page = self.page
        load(page, 'b1-a', FIX['upDownUp'], 17)
        first = page.evaluate('MSASStudio.annotation()')
        for _ in range(3):
            page.evaluate('MSASStudio.redraw()')
            page.wait_for_timeout(60)
        self.assertEqual(len(reversal_texts(page)), 1)
        self.assertEqual(len(reversal_lines(page)), 1)
        self.assertEqual(page.evaluate('MSASStudio.annotation()')['id'], first['id'])
        page.select_option('#datasetSelect', 'xauusd-20250618')
        page.wait_for_function("MSASStudio.datasetId()==='xauusd-20250618'")
        page.select_option('#datasetSelect', 'btcusd-sample')
        page.wait_for_function("MSASStudio.datasetId()==='btcusd-sample'")
        load(page, 'b1-a', FIX['upDownUp'], 17)
        self.assertEqual(page.evaluate('MSASStudio.annotation()')['id'], first['id'])
        self.assertEqual(len(reversal_texts(page)), 1)

    def test_t04_seek_and_context_switch_use_only_the_visible_prefix(self):
        page = self.page
        load(page, 'b1-seek', FIX['upDownUp'], 17)
        for t in (17, 5, 13, 16, 12, 11, 14, 17, 0, 15):
            U.goto_index(page, t)
            ann = page.evaluate('MSASStudio.annotation()')
            self.assertEqual(ann['id'] if ann else None, WANT(t), f'seek to {t}')
            if ann:
                self.assertLessEqual(ann['at'], t, 'no future event')
        page.select_option('#datasetSelect', 'xauusd-20250618')
        page.wait_for_function("MSASStudio.datasetId()==='xauusd-20250618'")
        U.goto_index(page, 47)
        ann = page.evaluate('MSASStudio.annotation()')
        evs = page.evaluate("MSASStudio.snapshot().analysis.advanced.events.map(e=>e.id)")
        self.assertIn(ann['id'], evs, 'the annotation belongs to the dataset on screen')
        self.assertNotIn(ann['id'], ('major_reversal:12:1', 'cisd:14:2', 'major_reversal:15:4', 'cisd:17:5'))
        U.goto_index(page, 3)
        self.assertIsNone(page.evaluate('MSASStudio.annotation()'), 'an early prefix has no reversal yet')


def open_xau(page, idx=47):
    page.select_option('#datasetSelect', 'xauusd-20250618')
    page.wait_for_function("MSASStudio.datasetId()==='xauusd-20250618'")
    U.goto_index(page, idx)
    U.park(page)


class LineChecks:
    """Assertions shared by the T28 viewport / DPR variants."""

    def check_line(self, label):
        page = self.page
        ann, v = page.evaluate('MSASStudio.annotation()'), U.vp(page)
        self.assertIsNotNone(ann, label)
        lines = reversal_lines(page)
        if ann['state'] != 'drawn' or ann['pinned']:
            self.assertEqual(lines, [], label + ': no line when the level is outside the plot / view')
            return ann, v
        self.assertEqual(len(lines), 1, label)
        ln = lines[0]
        self.assertAlmostEqual(ln['y'], y_of(v, ann['level']), places=6, msg=f'{label}: line y must be the data-to-pixel y of {ann["level"]}')
        self.assertAlmostEqual(ln['x2'], v['left'] + v['innerW'], places=6, msg=label + ': ends at the candle area')
        start = x_of(v, ann['lineStartIndex'])
        self.assertAlmostEqual(ln['x1'], max(v['left'], start), places=6, msg=label + ': starts at its start candle, clamped to the left edge')
        badge = ann['badge']
        # Feedback 6, A: at every width the badge stands on the price axis, never over candles
        self.assertGreaterEqual(badge['x'], v['left'] + v['innerW'] + 5, label + ': the badge is on the axis, not over candles')
        self.assertLessEqual(badge['x'] + badge['w'], v['w'], label)
        self.assertTrue(badge['y'] >= v['top'] - 1e-6 and badge['y'] + badge['h'] <= v['bottom'] + 1e-6, label + ': badge inside the plot')
        return ann, v


class TestLine(Base, LineChecks):
    def test_t28_line_at_the_exact_level_through_pan_zoom_and_manual_y(self):
        page = self.page
        open_xau(page)
        ann, v = self.check_line('initial')
        self.assertEqual((ann['id'], ann['label'], ann['lineStartIndex']), ('major_reversal:37:7', 'S+', 31))
        self.assertFalse(ann['badge']['leader'], 'nothing in the way: the badge sits on its line')
        self.assertAlmostEqual(ann['badge']['cy'], y_of(v, ann['level']), places=6)
        # zoom in / out around the cursor
        U.zoom(page, -3)
        self.check_line('zoom in')
        U.zoom(page, 5)
        self.check_line('zoom out')
        # time pan (drag left)
        cx, cy = U.plot_center(page)
        U.drag(page, cx, cy, 120, 0)
        U.park(page)
        self.check_line('time pan')
        # vertical drag -> manual price range: the line follows the price, never a pixel offset
        U.drag(page, cx, cy, 0, 70)
        U.park(page)
        self.assertTrue(U.vp(page)['yManual'])
        self.check_line('manual Y after vertical drag')
        # price-axis scaling
        ax = U.axis_x(page)
        page.mouse.move(ax, cy)
        page.mouse.wheel(0, 120)
        page.wait_for_timeout(150)
        U.park(page)
        self.check_line('axis wheel scale')
        # back to auto scale
        page.click('#autoScale')
        page.wait_for_timeout(150)
        self.check_line('auto scale again')

    def test_t28_clamped_start_and_hidden_policy_when_panned(self):
        page = self.page
        open_xau(page)
        U.zoom(page, -8)                       # 8..: few bars, the start (39) may fall left of the window
        ann, v = self.check_line('zoomed in')
        # pan far right in time so the start candle is left of the window: the line starts at the left edge
        cx, cy = U.plot_center(page)
        U.drag(page, cx, cy, -300, 0)
        U.park(page)
        ann = page.evaluate('MSASStudio.annotation()')
        if ann and ann['state'] == 'drawn' and not ann['pinned']:
            self.assertTrue(ann['clampedLeft'] or ann['lineStartIndex'] >= U.vp(page)['first'])
        self.check_line('panned')

    def test_t28_resize_keeps_the_exact_level(self):
        page = self.page
        open_xau(page)
        for w, h in ((1280, 720), (1000, 700), (800, 640), (1440, 900)):
            page.set_viewport_size({'width': w, 'height': h})
            page.wait_for_timeout(300)
            self.check_line(f'resize {w}x{h}')

    def test_t28_a_narrow_chart_has_the_same_axis_and_an_exact_line(self):
        page = self.page
        page.set_viewport_size({'width': 620, 'height': 800})
        open_xau(page)
        page.wait_for_timeout(300)
        v = U.vp(page)
        self.check_line('narrow')
        ann = page.evaluate('MSASStudio.annotation()')
        lines = reversal_lines(page)
        self.assertEqual(len(lines), 1)
        self.assertAlmostEqual(lines[0]['y'], y_of(v, ann['level']), places=6)
        self.assertEqual(len(reversal_texts(page)), 1, 'the badge still shows')


class TestLineDpr2(Base, LineChecks):
    DPR = 2

    def test_t28_dpr2(self):
        open_xau(self.page)
        self.check_line('dpr 2')


def zoom_price_out(page, notches):
    ax = U.axis_x(page)
    cy = U.plot_center(page)[1]
    page.mouse.move(ax, cy)
    for _ in range(notches):
        page.mouse.wheel(0, 100)
        page.wait_for_timeout(40)
    U.park(page)


class TestCollisions(Base, LineChecks):
    def rects(self, page):
        b = page.evaluate('MSASStudio.badges()')
        v = U.vp(page)
        pills = [o for o in page.evaluate('window.__ops') if o[0] == 'rect']
        return b, v

    def assert_clear(self, b, label):
        placed = b['placed']
        for i, a in enumerate(placed):
            for c in placed[i + 1:]:
                gap = max(c['y'] - (a['y'] + a['h']), a['y'] - (c['y'] + c['h']))
                self.assertGreaterEqual(gap, 4.99, f'{label}: badges {a["id"]} / {c["id"]} overlap or are closer than 5 px')

    def test_t29_dense_levels_stack_without_moving_any_line(self):
        page = self.page
        load(page, 'b1-dense', FIX['upDownUp'], 12)
        page.evaluate("MSASSettings.set('internal',true)")
        self.check_line('before compressing')
        zoom_price_out(page, 14)               # the price range explodes: MH 118 and the S+ level 98 end up a few px apart
        for _ in range(12):                    # a taller plot needs more compression before two levels collide
            anchors = sorted(p['anchorY'] for p in page.evaluate('MSASStudio.badges()')['placed'])
            if len(anchors) > 1 and min(b - a for a, b in zip(anchors, anchors[1:])) < 17:
                break
            zoom_price_out(page, 4)
        v = U.vp(page)
        ann = page.evaluate('MSASStudio.annotation()')
        b = page.evaluate('MSASStudio.badges()')
        self.assertTrue(v['yManual'])
        ids = {p['id'] for p in b['placed']}
        self.assertIn('REV', ids)
        self.assert_clear(b, 'dense')
        rev = next(p for p in b['placed'] if p['id'] == 'REV')
        # Feedback 6, A: badges and the last price share the axis. The highest priority badge keeps its line, but for the last-price label it steps just as far as it must.
        last = page.evaluate('MSASStudio.snapshot().candles[MSASStudio.viewport().current].close')
        quote = v['top'] + (v['max'] - last) / (v['max'] - v['min']) * v['innerH']
        need = (17 + rev['h']) / 2 + 5
        if abs(rev['anchorY'] - quote) >= need:
            self.assertAlmostEqual(rev['cy'], rev['anchorY'], places=6, msg='the highest priority badge keeps its line')
        else:
            self.assertAlmostEqual(abs(rev['cy'] - quote), need, delta=1.5, msg='right beside the last-price label')
        # LINES: every drawn level line is still at its exact price
        ln = reversal_lines(page)
        if ln:
            self.assertAlmostEqual(ln[0]['y'], y_of(v, ann['level']), places=6)
        displaced = [p for p in b['placed'] if p['leader']]
        self.assertTrue(displaced or len(b['placed']) == 1, 'the colliding badge steps aside with a leader')
        for p in displaced:   # the anchor (line) is untouched, the badge is not on it any more
            self.assertGreater(abs(p['cy'] - p['anchorY']), .49)
        # leader strokes are oblique 2-point strokes that end at the (unmoved) line end
        edge = v['left'] + v['innerW']
        for p in displaced:
            segs = [o for o in page.evaluate('window.__ops') if o[0] == 'stroke' and len(o[3]) == 2 and abs(o[3][1][1] - p['x']) < 1e-6 and abs(o[3][1][2] - p['cy']) < 1e-6]
            self.assertTrue(segs, f'{p["id"]}: leader line drawn')
            self.assertAlmostEqual(segs[0][3][0][2], p['anchorY'], places=6)
            self.assertLessEqual(abs(segs[0][3][0][1] - edge), 1.5)
            self.assertGreaterEqual(p['x'] - segs[0][3][0][1], 4.99, 'min 5 px between the line end and the badge')

    def test_t29_level_outside_the_plot_is_pinned_without_a_line(self):
        page = self.page
        load(page, 'b1-pin', FIX['upDownUp'], 12)
        U.zoom(page, -10)
        cx, cy = U.plot_center(page)
        U.drag(page, cx, cy, 0, 400)          # drag the price range far down: the level at 98 leaves the plot
        U.park(page)
        ann = page.evaluate('MSASStudio.annotation()')
        b = page.evaluate('MSASStudio.badges()')
        v = U.vp(page)
        y = y_of(v, ann['level'])
        if v['top'] <= y <= v['bottom']:
            self.skipTest('the drag did not push the level out of the plot on this layout')
        self.assertTrue(ann['pinned'])
        self.assertEqual(reversal_lines(page), [], 'no line is drawn outside the plot')
        rev = next(p for p in b['placed'] if p['id'] == 'REV')
        self.assertTrue(rev['pinned'] and rev['text'][0] in '▲▼', rev)
        self.assertGreaterEqual(rev['y'], v['top'] - 1e-6)
        self.assertLessEqual(rev['y'] + rev['h'], v['bottom'] + 1e-6)
        self.assertFalse(rev['leader'])

    def test_t29_no_signal_draws_nothing_and_does_not_leave_a_stale_overlay(self):
        page = self.page
        load(page, 'b1-none', FIX['upDownUp'], 17)
        self.assertEqual(len(reversal_texts(page)), 1)
        U.goto_index(page, 9)                  # before any reversal
        self.assertEqual(reversal_texts(page), [])
        self.assertEqual(reversal_lines(page), [])
        self.assertIsNone(page.evaluate('MSASStudio.annotation()'))
        self.assertNotIn('REV', [p['id'] for p in page.evaluate('MSASStudio.badges()')['placed']])
        U.goto_index(page, 17)
        self.assertEqual(len(reversal_texts(page)), 1)

    def test_t29_clicks_on_the_axis_do_not_seek_and_it_scales(self):
        page = self.page
        open_xau(page, 30)
        v = U.vp(page)
        b = U.box(page)
        gx = b['x'] + v['left'] + v['innerW'] + 20
        gy = b['y'] + (v['top'] + v['bottom']) / 2
        before = page.evaluate('MSASStudio.snapshot().current')
        page.mouse.click(gx, gy)
        page.wait_for_timeout(200)
        self.assertEqual(page.evaluate('MSASStudio.snapshot().current'), before, 'a click on a badge or the axis must not seek')
        # a vertical drag that STARTS on the axis still scales the price range (everything right of the plot)
        ax = U.axis_x(page)
        U.drag(page, ax, gy, 0, 60)
        self.assertTrue(U.vp(page)['yManual'])

    def test_t29_all_four_datasets_every_prefix_have_at_most_one_reversal_and_clear_badges(self):
        page = self.page
        for ds in ('btcusd-sample', 'xauusd-sample', 'btcusd-20250618', 'xauusd-20250618'):
            page.select_option('#datasetSelect', ds)
            page.wait_for_function('d=>MSASStudio.datasetId()===d', arg=ds)
            n = page.evaluate('MSASStudio.snapshot().candles.length')
            for t in range(0, n, 1):
                U.goto_index(page, t)
                self.assertLessEqual(len(reversal_texts(page)), 1, f'{ds} @{t}')
                self.assertLessEqual(len(reversal_lines(page)), 1, f'{ds} @{t}')
                b = page.evaluate('MSASStudio.badges()')
                if b:
                    self.assert_clear(b, f'{ds} @{t}')


if __name__ == '__main__':
    unittest.main()
