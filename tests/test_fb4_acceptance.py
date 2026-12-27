"""Feedback 4 black-box acceptance (slides 2-7; spec docs/v7/FEEDBACK4_SPEC.md sections A-D). Written from the spec
and the slides only. Oracles: dataset API values, viewport() geometry, real mouse/keyboard, canvas pixels/texts.
Run one group per process: python -m unittest tests.test_fb4_acceptance.DrawingAcceptance (and the other classes).

Traceability (slide sentence -> spec id -> test)
  S2 drawing tools lack precision, need smarter corrections ......... A1-A6 -> Drawing*Acceptance.*
  S2a magnet must be more accurate; BOTH anchors of line/box/fib/
      trading range snap to OHLC near them ........................... A1,A4 -> test_a1_first_and_second_anchor_snap_every_tool,
                                                                               test_a1_a4_snap_at_three_zoom_levels, test_a1_dragged_handle_snaps
  S2a sensible offset: easy to move, not pulled to too many points ... A3 -> test_a3_free_far_from_ohlc, test_a3_ctrl_inverts_magnet,
                                                                               test_a3_hysteresis
  S2a anchor 1 currently depends on the mouse ........................ A1,A2 -> test_a2_hover_marker_before_first_click
  S3b Shift gives exact 0 / 90 degrees ............................... A5 -> test_a5_shift_exact_all_directions, test_a5_shift_keydown_keyup_without_move
  S3b chosen by position of anchor 2 vs anchor 1, smart offset ....... A5,A6 -> test_a5_shift_exact_all_directions, test_a6_shift_beats_magnet,
                                                                               test_a5_shift_while_dragging_handle
  S4  tradingview-like custom settings, stored for later ............. A11 -> DrawingSettingsAcceptance.test_a11_*
  S4c text on lines and boxes ........................................ A7 -> test_a7_text_on_every_shape
  S4c save preset with a name, choose it next time ................... A8 -> test_a8_named_preset_survives_reload, test_a8_preset_delete
  S4c line colour and line style ..................................... A9 -> test_a9_colour_and_dash_reach_pixels
  S4c fib: levels on/off, colour, background, text on levels ......... A10 -> test_a10_fib_level_off_and_on, test_a10_fib_level_text_colour_background
  S4  "..." (open-ended list) ........................................ NOT TESTABLE
  (I) old drawings, two documents ................................... A12,A13 -> test_a12_*, test_a13_storage_event
  S5  two charts, top/bottom or left/right ........................... B1 -> TwoChartLayoutAcceptance.test_b1_layouts
  S5  adjustable size of each frame .................................. B2 -> test_b2_divider_mouse_keys_dblclick
  S5  different asset and timeframe per chart ........................ B3 -> test_b3_independent_instrument
  S5  same asset on large and small timeframe ........................ B4 -> test_b4_local_higher_timeframe
  S5  switches: timeframe ............................................ B5 -> test_b5_interval_sync_on_off
  S5  switches: cursor position on the time axis ..................... B5,B6 -> test_b6_crosshair_by_time
  S5  switches: visible range ........................................ B5,B7 -> test_b7_range_sync_on_off, test_b7_replay_no_lookahead
  S6  (picture, TradingView sync menu: Symbol, Interval, Crosshair,
      Time/Date range) ............................................... B5 -> test_b5_symbol_sync_on_off
  (I) persistence, offline, narrow, active pane ...................... B9-B11 -> test_b9_reload, test_b10_offline_file, test_b10_narrow, test_b11_keys
  S7  news from Forex Factory, only red folder USD ................... C1 -> NewsServerAcceptance.test_c1_server_filters_and_converts
  S7  shown on the time axis, every timeframe, exact time ............ C2 -> test_c2_marker_position_m15_h1_h4
  S7  compact, click to expand, short description .................... C3 -> test_c3_popover_open_close_en_vi
  (I) grouping, upcoming, off switch, no time zone, no network ....... C4-C9 -> test_c4_*, test_c5_*, test_c8_*, test_c9_*
  --  (spec) engine untouched, default unchanged, console clean ...... RegressionAcceptance
Round 2: A5 diagonal -> test_a5_diagonal_hysteresis; A8 -> test_a8_overwrite_and_rename, _apply_to_selected, _default_per_tool;
A10 -> test_a10_custom_level, _labels_off, _background_opacity; A11 -> test_a11_toolbar_never_covers_handles_and_stays_inside;
B2 touch -> test_b2_divider_touch; B4 live -> test_b4_live_provider_timeframes; B7 off -> test_b7_range_off_cursors_independent;
B8 -> test_b8_one_action_one_update; B11 -> test_b11_active_pane_outline, test_b11_no_duplicate_reversal_notice;
C5 -> test_c5_future_marker_in_empty_space; C5b -> test_c5b_chip_names_next_event_and_jumps_to_it; C2 D1 in test_c2_marker_position_m15_h1_h4.
Each *Acceptance class is independent. A class whose feature global is absent fails at once ("FEATURE MISSING");
QA_NO_PREFLIGHT=1 skips that check.
Slide 8 (S/R model, separate PDF) is not part of the app and not tested here. Section D (speed) not covered.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests')]
import v71_ui_harness as H  # noqa: E402
import fb_u1_support as U  # noqa: E402

BASELINE = '160bede'
PREFS = "localStorage.setItem('msas.prefs.v1',JSON.stringify({v:3,layers:{drawTools:true}}))"
EMPTY_NEWS = {'enabled': True, 'source': 'qa', 'fetched_at': '2025-06-18T00:00:00+00:00', 'stale': False, 'error': None, 'events': []}
# the pane iframe gets diagnostics=1 too (test hook only), so its viewport() can be read
PANE_DIAG = ("if(window!==window.top&&!/diagnostics=1/.test(location.search))"
             "history.replaceState(null,'',location.href.split('#')[0]+(location.search?'&':'?')+'diagnostics=1');")


# ---------------------------------------------------------------- generic helpers
def api(base, path):
    return json.load(urllib.request.urlopen(base + path, timeout=60))


def candles_of(base, ds):
    return api(base, '/api/datasets/' + ds)['candles']


def csv_rows(rows, tz='+00:00'):
    out = ['Timestamp,Open,High,Low,Close,Volume']
    out += [f'{t:%Y-%m-%d %H:%M:%S}{tz},{o:.2f},{h:.2f},{lo:.2f},{c:.2f},100' for t, o, h, lo, c in rows]
    return '\n'.join(out).encode()


def zigzag(n, start=datetime(2025, 3, 3), minutes=15, base=3000.0):
    """O/C alternate 3000/3015, H 3030, L 2985 (+ a small per-candle offset): O,H,L,C are far apart on screen."""
    rows = []
    for i in range(n):
        e = (i % 7) * .13
        o, c = (base, base + 15) if i % 2 == 0 else (base + 15, base)
        rows.append((start + timedelta(minutes=minutes * i), o + e, base + 30 + e, base - 15 + e, c + e))
    return rows


def aggregate(rows, k):
    return [(g[0][0], g[0][1], max(r[2] for r in g), min(r[3] for r in g), g[-1][4])
            for g in (rows[i:i + k] for i in range(0, len(rows), k)) if len(g) == k]


def ts(s):
    d = datetime.fromisoformat(str(s).replace('Z', '+00:00'))
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def pixels(scope):
    """RGBA of the chart as seen (#chart with the drawing overlay #drawLayer on top) as (width, height, bytes)."""
    import base64
    w, h, data = scope.evaluate("""()=>{const b=document.getElementById('chart'),l=document.getElementById('drawLayer'),c=document.createElement('canvas');
      c.width=b.width;c.height=b.height;const x=c.getContext('2d',{willReadFrequently:true});x.drawImage(b,0,0);
      if(l&&getComputedStyle(l).display!=='none'&&getComputedStyle(l).visibility!=='hidden')x.drawImage(l,0,0,c.width,c.height);
      const d=x.getImageData(0,0,c.width,c.height).data;
      let s='';for(let i=0;i<d.length;i+=32768)s+=String.fromCharCode.apply(null,d.subarray(i,i+32768));return [c.width,c.height,btoa(s)];}""")
    return w, h, base64.b64decode(data)


def near(img, x, y, rgb, r=3, tol=70):
    """Number of pixels close to ``rgb`` in the (2r+1)^2 box at canvas coords x,y."""
    w, h, d = img
    n = 0
    for yy in range(max(0, int(y) - r), min(h, int(y) + r + 1)):
        for xx in range(max(0, int(x) - r), min(w, int(x) + r + 1)):
            i = (yy * w + xx) * 4
            n += all(abs(d[i + k] - rgb[k]) <= tol for k in range(3))
    return n


def diff_count(a, b, box=None):
    w, h, da = a
    db = b[2]
    x0, y0, x1, y1 = box or (0, 0, w, h)
    n = 0
    for y in range(max(0, int(y0)), min(h, int(y1))):
        s, e = (y * w + max(0, int(x0))) * 4, (y * w + min(w, int(x1))) * 4
        if da[s:e] != db[s:e]:
            n += sum(da[i:i + 4] != db[i:i + 4] for i in range(s, e, 4))
    return n


def build_offline():
    out = Path(tempfile.mkdtemp(prefix='fb4off_')) / 'o.html'
    subprocess.run([sys.executable, str(ROOT / 'scripts/build_standalone.py'), '--output', str(out)], check=True, cwd=ROOT,
                   stdout=subprocess.DEVNULL)
    return out


def seen_pixels(page, scope):
    """Screenshot of the pane's chart area as a user sees it (canvases and DOM overlays), as (width, height, RGBA)."""
    import base64
    png = base64.b64encode(page.screenshot(clip=scope.locator('#chart').bounding_box())).decode()
    w, h, data = page.evaluate("""async b=>{const i=await createImageBitmap(new Blob([Uint8Array.from(atob(b),c=>c.charCodeAt(0))],{type:'image/png'}));
      const c=document.createElement('canvas');c.width=i.width;c.height=i.height;const x=c.getContext('2d');x.drawImage(i,0,0);
      const d=x.getImageData(0,0,c.width,c.height).data;let s='';for(let k=0;k<d.length;k+=32768)s+=String.fromCharCode.apply(null,d.subarray(k,k+32768));
      return [c.width,c.height,btoa(s)];}""", png)
    return w, h, base64.b64decode(data)


class Base(unittest.TestCase):
    server_cls = H.Server
    requires = None          # JS expression from the spec contract; the class fails at once when the feature is absent

    @classmethod
    def setUpClass(cls):
        cls.pw, cls.browser = H.require_browser()
        cls.addClassCleanup(cls.pw.stop)
        cls.addClassCleanup(cls.browser.close)
        cls.srv = cls.server_cls().__enter__()
        cls.addClassCleanup(cls.srv.__exit__, None, None, None)
        cls.base = cls.srv.base
        if cls.requires and not os.environ.get('QA_NO_PREFLIGHT'):
            page = cls.browser.new_page()
            try:
                page.goto(cls.base + '/', wait_until='load')
                page.wait_for_timeout(500)
                if not page.evaluate(cls.requires):
                    raise AssertionError(f'FEATURE MISSING: {cls.__name__} needs `{cls.requires}` on the loaded page')
            finally:
                page.close()
        cls.seed_data()

    @classmethod
    def seed_data(cls):
        pass

    def open(self, ds=None, index=None, w=1440, h=900, storage=PREFS, news=EMPTY_NEWS, url=None, ctx=None, init=(), locale='en-US'):
        if ctx is None:
            ctx = self.browser.new_context(viewport={'width': w, 'height': h}, reduced_motion='reduce', locale=locale)
            self.addCleanup(ctx.close)
            ctx.set_default_timeout(6000)
            ctx.route('**/api/news*', lambda r: r.fulfill(json=news))
            ctx.add_init_script(PANE_DIAG)
            ctx.add_init_script(U.TRACE)
            for s in init:
                ctx.add_init_script(s)
            if storage:
                ctx.add_init_script("if(!localStorage.getItem('qaseed')&&window===window.top){%s;localStorage.setItem('qaseed','1');}" % storage)
        page = ctx.new_page()
        page.errs = []
        page.on('pageerror', lambda e: page.errs.append('pageerror: ' + str(e)))
        page.on('console', lambda m: page.errs.append('console: ' + m.text) if m.type == 'error' and 'favicon' not in m.text else None)
        page.goto(url or self.base + '/?diagnostics=1')
        page.wait_for_function("window.MSASStudio&&MSASStudio.viewport&&MSASStudio.viewport()")
        if ds:      # a freshly selected dataset starts at candle 0: reveal everything unless a cursor is asked for
            H.load_dataset(page, ds, len(candles_of(self.base, ds)) - 1 if index is None else index)
        page.wait_for_timeout(200)
        return page

    # ---- chart geometry
    def xy(self, page, i, price):
        v, b = U.vp(page), U.box(page)
        return (b['x'] + v['left'] + (i - v['first'] + .5) * v['step'],
                b['y'] + v['top'] + (v['max'] - price) / (v['max'] - v['min']) * v['innerH'])

    def price_at(self, page, y):
        v, b = U.vp(page), U.box(page)
        return v['max'] - (y - b['y'] - v['top']) / v['innerH'] * (v['max'] - v['min'])

    def canvas_xy(self, page, i, price):
        x, y = self.xy(page, i, price)
        b = U.box(page)
        return x - b['x'], y - b['y']

    def px_per_price(self, page):
        v = U.vp(page)
        return v['innerH'] / (v['max'] - v['min'])


class DrawBase(Base):
    rows = zigzag(60)
    requires = '!!window.MSASDrawingCore'

    @classmethod
    def seed_data(cls):
        cls.ds = U.import_csv(cls.base, csv_rows(cls.rows), 'fb4_draw.csv')
        cls.c = candles_of(cls.base, cls.ds)

    def chart(self, magnet=True, **kw):
        page = self.open(self.ds, **kw)
        v = U.vp(page)
        self.i, self.j = v['first'] + 8, v['first'] + 24
        if magnet:
            page.click('#drawMagnet')
        return page

    def st(self, page):
        return page.evaluate('MSASDraw.state()')

    def arm(self, page, tool):
        page.click(f'#drawTools [data-tool={tool}]')

    def click(self, page, x, y):
        page.mouse.move(x, y)
        page.mouse.click(x, y)
        page.wait_for_timeout(60)

    def place(self, page, tool, a, b=None):
        self.arm(page, tool)
        self.click(page, *a)
        if b:
            self.click(page, *b)
        items = self.st(page)['items']
        self.assertTrue(items, f'{tool}: nothing drawn')
        return items[-1]

    def assert_on(self, pt, i, key, msg=''):
        self.assertEqual((pt['t'], pt['d'], pt['p']), (self.c[i]['time'], 0, self.c[i][key]), msg)


class DrawingMagnetAcceptance(DrawBase):
    def test_a1_first_and_second_anchor_snap_every_tool(self):
        page = self.chart()
        for tool in ('trend', 'ray', 'rect', 'fib', 'measure', 'hline', 'vline'):
            with self.subTest(tool=tool):
                ax, ay = self.xy(page, self.i, self.c[self.i]['high'])
                bx, by = self.xy(page, self.j, self.c[self.j]['low'])
                two = tool not in ('hline', 'vline')
                d = self.place(page, tool, (ax + 2, ay + 4), (bx - 2, by - 4) if two else None)
                self.assert_on(d['pts'][0], self.i, 'high', 'first anchor')
                if two:
                    self.assert_on(d['pts'][1], self.j, 'low', 'second anchor')
                page.keyboard.press('Delete')

    def test_a1_a4_snap_at_three_zoom_levels(self):
        page = self.chart()
        for notches in (0, -4, 8):
            U.zoom(page, notches)
            v = U.vp(page)
            i = v['first'] + v['count'] // 3
            for key in ('open', 'high', 'low', 'close'):
                with self.subTest(bars=v['visibleBars'], key=key):
                    x, y = self.xy(page, i, self.c[i][key])
                    d = self.place(page, 'hline', (x, y + 4))
                    self.assert_on(d['pts'][0], i, key)
                    page.keyboard.press('Delete')

    def test_a1_dragged_handle_snaps(self):
        page = self.chart()
        a = self.xy(page, self.i, self.c[self.i]['high'])
        b = self.xy(page, self.j, self.c[self.j]['low'])
        self.place(page, 'trend', a, b)
        for index, (h, key) in enumerate(((a, 'open'), (b, 'close'))):
            k = (self.i + 4) if index == 0 else (self.j + 4)
            tx, ty = self.xy(page, k, self.c[k][key])
            page.mouse.move(*h)
            page.mouse.down()
            page.mouse.move(tx + 2, ty + 4, steps=8)
            page.mouse.up()
            self.assert_on(self.st(page)['items'][0]['pts'][index], k, key)

    def test_a2_hover_marker_before_first_click(self):
        page = self.chart(magnet=False)
        x, y = self.xy(page, self.i, self.c[self.i]['high'])
        cx, cy = self.canvas_xy(page, self.i, self.c[self.i]['high'])
        self.arm(page, 'trend')

        def shot():
            page.mouse.move(x + 1, y + 7)
            page.wait_for_timeout(250)
            return pixels(page)
        off = shot()
        page.click('#drawMagnet')
        self.arm(page, 'trend') if self.st(page)['tool'] != 'trend' else None
        on = shot()
        self.assertGreater(diff_count(off, on, (cx - 9, cy - 9, cx + 10, cy + 10)), 8, 'no visible snap marker on the target')
        self.assertEqual(self.st(page)['count'], 0)

    def test_a3_free_far_from_ohlc(self):
        page = self.chart()
        k, mid = self.i, 3007.5   # halfway between open and close: > 40 px from every OHLC
        ax, ay = self.xy(page, k, mid)
        self.assertGreater(min(abs(mid - self.c[k][f]) for f in ('open', 'high', 'low', 'close')) * self.px_per_price(page), 40,
                           'oracle: probe point is not far from OHLC')
        step = U.vp(page)['step']
        b = self.xy(page, self.j, 3022.5)
        d = self.place(page, 'trend', (ax + .3 * step, ay), b)
        tol = 1.5 / self.px_per_price(page)
        self.assertAlmostEqual(d['pts'][0]['p'], mid, delta=tol)
        self.assertAlmostEqual(d['pts'][1]['p'], 3022.5, delta=tol)
        got = page.evaluate('p=>MSASDraw.toCanvas(p)', d['pts'][0])
        self.assertAlmostEqual(got['x'] + U.box(page)['x'], ax + .3 * step, delta=2, msg='free anchor moved in time')

    def test_a3_ctrl_inverts_magnet(self):
        page = self.chart()
        x, y = self.xy(page, self.i, self.c[self.i]['high'])
        page.keyboard.down('Control')
        d = self.place(page, 'hline', (x, y + 5))
        page.keyboard.up('Control')
        self.assertNotEqual(d['pts'][0]['p'], self.c[self.i]['high'], 'Ctrl did not switch magnet off')
        page.keyboard.press('Delete')
        page.click('#drawMagnet')
        page.keyboard.down('Control')
        d = self.place(page, 'hline', (x, y + 5))
        page.keyboard.up('Control')
        self.assert_on(d['pts'][0], self.i, 'high', 'Ctrl did not switch magnet on')

    def test_a3_hysteresis(self):
        """Some distance must snap when the pointer LEAVES the target and not when it ARRIVES from outside."""
        page = self.chart()
        x, y = self.xy(page, self.i, self.c[self.i]['open'])

        def snapped(dist, inside_first):
            self.arm(page, 'hline')
            for yy in ((y + 60, y) if inside_first else (y + 60,)):
                page.mouse.move(x, yy, steps=3)
            page.mouse.move(x, y + dist, steps=3)
            page.mouse.click(x, y + dist)
            page.wait_for_timeout(50)
            p = self.st(page)['items'][-1]['pts'][0]['p']
            page.keyboard.press('Delete')
            return p == self.c[self.i]['open']
        band = []
        for dist in range(5, 33, 2):
            inside, outside = snapped(dist, True), snapped(dist, False)
            self.assertFalse(outside and not inside, f'{dist}px: snaps from outside but not from inside')
            if inside and not outside:
                band.append(dist)
            if not inside:
                break
        self.assertTrue(band, 'no hysteresis band (enter radius < leave radius)')
        self.assertFalse(snapped(45, True), 'snap radius is larger than 45 px')


class DrawingShiftAcceptance(DrawBase):
    def test_a5_diagonal_hysteresis(self):
        page = self.chart(magnet=False)
        page.click('#toolCrosshair')                       # keep the grey crosshair out of the pixel probe
        a = self.xy(page, self.i + 8, 3007.5)
        b = U.box(page)
        ax, ay = a[0] - b['x'], a[1] - b['y']
        self.arm(page, 'trend')
        self.click(page, *a)
        page.keyboard.down('Shift')

        def axis(deg):
            dx, dy = 200 * math.cos(math.radians(deg)), 200 * math.sin(math.radians(deg))
            page.mouse.move(a[0] + dx, a[1] + dy)
            page.wait_for_timeout(120)
            img, blue = pixels(page), (31, 78, 140)
            hor, ver = near(img, ax + .35 * dx, ay, blue, 2, 35), near(img, ax, ay + .35 * dy, blue, 2, 35)
            self.assertNotEqual(bool(hor), bool(ver), f'{deg} deg: preview is neither exactly horizontal nor vertical')
            return 'h' if hor else 'v'
        angles = range(21, 72, 3)
        up = [d for d in angles if axis(d) == 'h']                 # leaving horizontal
        down = [d for d in reversed(angles) if axis(d) == 'v']     # leaving vertical
        page.keyboard.up('Shift')
        self.assertTrue(up and down, (up, down))
        self.assertGreaterEqual(max(up) - (min(down) - 3), 3,
                                f'no hysteresis: stays horizontal up to {max(up)} deg, vertical down to {min(down)} deg')

    def test_a5_shift_exact_all_directions(self):
        page = self.chart(magnet=False)
        a = self.xy(page, self.i + 8, 3007.5)
        for tool in ('trend', 'ray'):
            for dx, dy, axis in ((150, 30, 'h'), (-150, -30, 'h'), (25, 140, 'v'), (-25, -140, 'v'), (150, -110, 'h'), (90, 140, 'v')):
                with self.subTest(tool=tool, dx=dx, dy=dy):
                    self.arm(page, tool)
                    self.click(page, *a)
                    page.keyboard.down('Shift')
                    self.click(page, a[0] + dx, a[1] + dy)
                    page.keyboard.up('Shift')
                    p, q = self.st(page)['items'][-1]['pts']
                    if axis == 'h':
                        self.assertEqual(p['p'], q['p'])
                        self.assertNotEqual((p['t'], p['d']), (q['t'], q['d']))
                    else:
                        self.assertEqual((p['t'], p['d']), (q['t'], q['d']))
                        self.assertNotEqual(p['p'], q['p'])
                    page.keyboard.press('Delete')

    def test_a5_shift_keydown_keyup_without_move(self):
        page = self.chart(magnet=False)
        a = self.xy(page, self.i, 3007.5)
        end = (a[0] + 220, a[1] + 40)
        self.arm(page, 'trend')
        self.click(page, *a)
        page.mouse.move(*end)
        page.wait_for_timeout(200)
        free = pixels(page)
        b = U.box(page)
        probe = (a[0] + 110 - b['x'], a[1] - b['y'])          # on the horizontal line, far from the free line
        blue = (31, 78, 140)
        self.assertEqual(near(free, *probe, blue, r=3), 0)
        page.keyboard.down('Shift')
        page.wait_for_timeout(200)
        self.assertGreater(near(pixels(page), *probe, blue, r=3), 2, 'pressing Shift did not level the preview')
        page.keyboard.up('Shift')
        page.wait_for_timeout(200)
        self.assertEqual(near(pixels(page), *probe, blue, r=3), 0, 'releasing Shift did not restore the preview')

    def test_a5_shift_while_dragging_handle(self):
        page = self.chart(magnet=False)
        a, b = self.xy(page, self.i, 3007.5), self.xy(page, self.j, 3022.0)
        self.place(page, 'trend', a, b)
        page.mouse.move(*b)
        page.mouse.down()
        page.keyboard.down('Shift')
        page.mouse.move(b[0] + 20, a[1] + 25, steps=8)
        page.mouse.up()
        page.keyboard.up('Shift')
        p, q = self.st(page)['items'][0]['pts']
        self.assertEqual(p['p'], q['p'])

    def test_a6_shift_beats_magnet(self):
        page = self.chart()
        a = self.xy(page, self.i, self.c[self.i]['high'])
        # horizontal: the pointer sits next to candle j's CLOSE but the price must stay anchor 1's
        k = self.j
        self.arm(page, 'trend')
        self.click(page, *a)
        page.keyboard.down('Shift')
        self.click(page, self.xy(page, k, 0)[0], a[1] + 30)
        page.keyboard.up('Shift')
        p, q = self.st(page)['items'][-1]['pts']
        self.assert_on(p, self.i, 'high')
        self.assertEqual(q['p'], p['p'])
        page.keyboard.press('Delete')
        # vertical: the time stays; the free axis may still snap to an OHLC of that candle
        self.arm(page, 'trend')
        self.click(page, *a)
        tx, ty = self.xy(page, self.i, self.c[self.i]['low'])
        page.keyboard.down('Shift')
        self.click(page, tx + 3, ty - 4)
        page.keyboard.up('Shift')
        p, q = self.st(page)['items'][-1]['pts']
        self.assertEqual((q['t'], q['d']), (p['t'], p['d']))
        self.assertEqual(q['p'], self.c[self.i]['low'])


class SettingsBase(DrawBase):
    """The spec names only #drawBar / #drawSettings / #drawPreset*: inner controls are found by visible wording or type."""

    def tagged(self, page, js, arg=None):
        """Run ``js`` (returns an element or null) and tag it so Playwright can use real input on it."""
        ok = page.evaluate("([js,arg])=>{document.querySelectorAll('[data-qa]').forEach(e=>e.removeAttribute('data-qa'));"
                           "const e=eval(js)(arg);if(!e)return false;e.setAttribute('data-qa','1');return true;}", [js, arg])
        return page.locator('[data-qa]') if ok else None

    def button(self, page, root, pattern):
        return self.tagged(page, """([root,p])=>[...document.querySelectorAll(root+' button,'+root+' [role=tab],'+root+' [role=button]')]
          .find(b=>b.offsetParent&&new RegExp(p,'i').test([b.textContent,b.title,b.getAttribute('aria-label'),b.id,JSON.stringify(b.dataset)].join(' ')))""",
                           [root, pattern])

    def open_settings(self, page):
        if page.locator('#drawSettings').is_visible():
            return
        self.assertTrue(page.locator('#drawBar').is_visible(), 'no floating toolbar for the selected drawing')
        b = self.button(page, '#drawBar', 'setting|cài đặt|thiết lập|tùy chỉnh|tuỳ chỉnh')
        self.assertIsNotNone(b, '#drawBar has no settings button')
        b.click()
        page.locator('#drawSettings').wait_for(state='visible')

    def close_settings(self, page):
        if page.locator('#drawSettings').is_visible():
            b = self.button(page, '#drawSettings', r'^\s*(ok|apply|done|áp dụng|xong|đồng ý)\b')
            self.assertIsNotNone(b, 'settings dialog has no OK button')
            b.click()
            page.wait_for_timeout(150)

    def tab(self, page, pattern):
        b = self.button(page, '#drawSettings', pattern)
        if b:
            b.click()

    def control(self, page, css, pattern='', row=False):
        """Visible control in bar/dialog whose label or row text matches."""
        return self.tagged(page, """([css,p,row])=>{const re=new RegExp(p,'i');
          const text=e=>{let s=[e.id,e.name,e.title,e.getAttribute('aria-label'),...[...(e.labels||[])].map(l=>l.textContent)].join(' ');
            if(row){let n=e.parentElement;while(n&&n.parentElement&&n.parentElement.querySelectorAll(css).length===1)n=n.parentElement;
              s+=' '+n.textContent+' '+[...n.querySelectorAll('input')].map(i=>i.value).join(' ');}return s;};
          return ['#drawSettings ','#drawBar '].flatMap(r=>[...document.querySelectorAll(css.split(',').map(c=>r+c).join(','))])
            .find(e=>e.offsetParent&&(!p||re.test(text(e))));}""", [css, pattern, row])

    def set_colour(self, page, hexcolour, pattern=''):
        c = (self.control(page, 'input[type=color]', pattern, True) if pattern else None) or self.control(page, 'input[type=color]')
        self.assertIsNotNone(c, 'no colour input (any colour) in settings')
        c.fill(hexcolour)
        page.wait_for_timeout(120)

    def set_style(self, page, value):
        s = self.control(page, 'select', 'dash|solid|dot|style|kiểu|nét')
        if s is None:
            s = self.tagged(page, "v=>[...document.querySelectorAll('#drawSettings select,#drawBar select')].find(e=>e.offsetParent&&[...e.options].some(o=>o.value===v))", value)
        if s is not None:
            s.select_option(value)
        else:
            b = self.button(page, '#drawSettings', value) or self.button(page, '#drawBar', value)
            self.assertIsNotNone(b, 'no line style control (solid/dashed/dotted)')
            b.click()
        page.wait_for_timeout(120)

    def presets_open(self, page):
        if not page.locator('#drawPresetName').is_visible():
            page.click('#drawPresetManage')
        page.locator('#drawPresetName').wait_for(state='visible')

    def presets_close(self, page):
        if page.locator('#drawPresetName').is_visible():
            page.click('#drawPresetManage')

    def draw_hline(self, page, price=3007.5):
        x, y = self.xy(page, self.i, price)
        d = self.place(page, 'hline', (x, y))
        return d, y - U.box(page)['y']

    def coverage(self, page, cy, rgb, x0=60, x1=360):
        img = pixels(page)
        return sum(near(img, x, cy, rgb, r=1) > 0 for x in range(x0, x1)) / (x1 - x0)

    def texts(self, page):
        page.evaluate('MSASStudio.redraw()')
        page.wait_for_timeout(150)
        return [o[1] for o in page.evaluate('window.__ops') if o[0] == 'text']


class DrawingSettingsAcceptance(SettingsBase):
    def test_oracle_pixel_probe_on_default_drawing(self):
        page = self.chart(magnet=False)
        _, cy = self.draw_hline(page)
        page.keyboard.press('Escape')
        U.park(page)
        self.assertGreater(self.coverage(page, cy, (31, 78, 140)), .95)
        self.assertLess(self.coverage(page, cy - 40, (31, 78, 140)), .1)

    def test_a11_floating_toolbar_lock_duplicate_delete_undo_redo(self):
        page = self.chart(magnet=False)
        d, cy = self.draw_hline(page)
        self.assertTrue(page.locator('#drawBar').is_visible())
        dup = self.button(page, '#drawBar', 'duplicat|clone|copy|nhân bản|sao chép')
        self.assertIsNotNone(dup, 'no duplicate')
        dup.click()
        self.assertEqual(self.st(page)['count'], 2)
        page.click('#drawUndo')
        self.assertEqual(self.st(page)['count'], 1)
        page.click('#drawRedo')
        self.assertEqual(self.st(page)['count'], 2)
        page.click('#drawUndo')
        b = U.box(page)
        self.click(page, b['x'] + 100, b['y'] + cy)
        lock = self.button(page, '#drawBar', 'lock|khóa|khoá')
        self.assertIsNotNone(lock, 'no lock')
        lock.click()
        before = self.st(page)['items'][0]['pts']
        U.drag(page, b['x'] + 100, b['y'] + cy, 0, 60, steps=6)
        self.assertEqual(self.st(page)['items'][0]['pts'], before, 'a locked drawing moved')
        lock = self.button(page, '#drawBar', 'lock|khóa|khoá')
        if lock is None:
            self.click(page, b['x'] + 100, b['y'] + cy)
            lock = self.button(page, '#drawBar', 'lock|khóa|khoá')
        lock.click()
        delete = self.button(page, '#drawBar', 'delete|remove|trash|xóa|xoá')
        self.assertIsNotNone(delete, 'no delete')
        delete.click()
        self.assertEqual(self.st(page)['count'], 0)

    def test_a9_colour_and_dash_reach_pixels(self):
        page = self.chart(magnet=False)
        _, cy = self.draw_hline(page)
        self.open_settings(page)
        self.set_colour(page, '#ff00ff')
        self.set_style(page, 'dashed')
        self.close_settings(page)
        page.keyboard.press('Escape')
        U.park(page)
        cov = self.coverage(page, cy, (255, 0, 255))
        self.assertTrue(.2 < cov < .85, f'dashed magenta line coverage {cov}')
        page.reload()
        page.wait_for_function("window.MSASStudio&&MSASStudio.viewport()")
        H.load_dataset(page, self.ds, len(self.c) - 1)
        cov2 = self.coverage(page, cy, (255, 0, 255))
        self.assertAlmostEqual(cov, cov2, delta=.1, msg='style lost on reload')

    def test_a9_box_background_colour_separate_from_border(self):
        page = self.chart(magnet=False)
        a, b = self.xy(page, self.i, 3025), self.xy(page, self.j, 2990)
        self.place(page, 'rect', a, b)
        self.open_settings(page)
        self.set_colour(page, '#ff0000', 'border|line|viền|đường')
        self.set_colour(page, '#00ff00', 'back|fill|nền')
        self.close_settings(page)
        page.keyboard.press('Escape')
        U.park(page)
        img, o = pixels(page), U.box(page)
        left, midy = a[0] - o['x'], (a[1] + b[1]) / 2 - o['y']
        self.assertGreater(near(img, left, midy, (255, 0, 0), r=2), 0, 'border not red')
        inside = [img[2][(int(midy) * img[0] + int(left) + dx) * 4:(int(midy) * img[0] + int(left) + dx) * 4 + 3] for dx in range(20, 60)]
        self.assertTrue(any(p[1] > p[0] + 8 and p[1] > p[2] + 8 for p in inside), 'background not tinted green')

    def test_a7_text_on_every_shape(self):
        page = self.chart(magnet=False)
        a, b = self.xy(page, self.i, 3022), self.xy(page, self.j, 3000)
        for n, tool in enumerate(('trend', 'ray', 'hline', 'vline', 'rect', 'fib')):
            with self.subTest(tool=tool):
                self.place(page, tool, a, None if tool in ('hline', 'vline') else b)
                for word in (f'QAZ{n}one', f'QAZ{n}two'):      # second pass: editable afterwards
                    self.open_settings(page)
                    self.tab(page, r'^\s*(text|chữ|văn bản)')
                    f = self.control(page, 'textarea') or self.control(page, 'input[type=text]:not(#drawPresetName)')
                    self.assertIsNotNone(f, 'no text field')
                    f.fill(word)
                    self.close_settings(page)
                    self.assertIn(word, json.dumps(self.st(page)['items'][-1]))
                    self.assertIn(word, ' '.join(self.texts(page)), 'text not painted on the chart')
                page.keyboard.press('Delete')

    def test_a7_text_position_and_size_selectable(self):
        page = self.chart(magnet=False)
        self.draw_hline(page)
        self.open_settings(page)
        self.tab(page, r'^\s*(text|chữ|văn bản)')
        self.assertIsNotNone(self.control(page, 'select,input[type=number],input[type=range]', 'size|cỡ|kích', True), 'no text size')
        self.assertIsNotNone(self.control(page, 'select,input[type=radio],button', 'position|align|top|vị trí|căn|trên', True), 'no text position')

    def test_a11_toolbar_never_covers_handles_and_stays_inside(self):
        page = self.chart(magnet=False)
        v, b = U.vp(page), U.box(page)
        left, right = b['x'] + v['left'], b['x'] + v['left'] + v['innerW']
        top, bottom = b['y'] + v['top'], b['y'] + v['bottom']
        mx, my = (left + right) / 2, (top + bottom) / 2
        cases = {'top': ((mx - 120, top + 8), (mx + 120, top + 14)), 'bottom': ((mx - 120, bottom - 14), (mx + 120, bottom - 8)),
                 'left': ((left + 8, my - 60), (left + 90, my + 60)), 'right': ((right - 90, my - 60), (right - 8, my + 60))}
        for edge, (p, q) in cases.items():
            with self.subTest(edge=edge):
                self.place(page, 'trend', p, q)
                bar = page.locator('#drawBar')
                self.assertTrue(bar.is_visible())
                r = bar.bounding_box()
                self.assertTrue(r['x'] >= b['x'] - 1 and r['y'] >= b['y'] - 1 and r['x'] + r['width'] <= b['x'] + b['width'] + 1
                                and r['y'] + r['height'] <= b['y'] + b['height'] + 1, f'toolbar leaves the chart: {r} {b}')
                for hx, hy in (p, q):
                    gap = math.hypot(max(r['x'] - hx, 0, hx - r['x'] - r['width']), max(r['y'] - hy, 0, hy - r['y'] - r['height']))
                    self.assertGreater(gap, 5, f'toolbar covers the handle at {(hx, hy)}: {r}')
                page.keyboard.press('Delete')


class DrawingPresetAcceptance(SettingsBase):
    def test_a8_named_preset_survives_reload(self):
        page = self.chart(magnet=False)
        self.draw_hline(page)
        self.open_settings(page)
        self.set_colour(page, '#ff00ff')
        self.set_style(page, 'dashed')
        self.close_settings(page)
        self.presets_open(page)
        page.fill('#drawPresetName', 'QA magenta')
        page.click('#drawPresetSave')
        self.assertIn('QA magenta', json.dumps(self.st(page)['presets']))
        page.reload()
        page.wait_for_function("window.MSASStudio&&MSASStudio.viewport()")
        H.load_dataset(page, self.ds, len(self.c) - 1)
        self.arm(page, 'hline')
        sel = page.locator('#drawPresetSelect')
        self.assertTrue(sel.is_visible(), 'preset cannot be chosen before drawing')
        sel.select_option(label=next(t for t in sel.locator('option').all_inner_texts() if 'QA magenta' in t))
        if self.st(page)['tool'] != 'hline':
            self.arm(page, 'hline')
        x, y = self.xy(page, self.i, 3022)
        self.click(page, x, y)
        page.keyboard.press('Escape')
        U.park(page)
        cov = self.coverage(page, y - U.box(page)['y'], (255, 0, 255))
        self.assertTrue(.2 < cov < .85, f'preset not applied to the new drawing: {cov}')

    def test_a8_preset_delete(self):
        page = self.chart(magnet=False)
        self.draw_hline(page)
        self.presets_open(page)
        page.fill('#drawPresetName', 'QA gone')
        page.click('#drawPresetSave')
        sel = page.locator('#drawPresetSelect')
        sel.select_option(label=next(t for t in sel.locator('option').all_inner_texts() if 'QA gone' in t))
        self.presets_open(page)
        page.once('dialog', lambda d: d.accept())
        page.click('#drawPresetDelete')
        self.assertNotIn('QA gone', json.dumps(self.st(page)['presets']))
        self.assertFalse(any('QA gone' in t for t in sel.locator('option').all_inner_texts()))

    def saved(self, page, name, colour):
        self.open_settings(page)
        self.set_colour(page, colour)
        self.close_settings(page)
        self.presets_open(page)
        page.fill('#drawPresetName', name)
        page.once('dialog', lambda d: d.accept())          # an overwrite may ask
        page.click('#drawPresetSave')
        page.wait_for_timeout(150)
        self.presets_close(page)

    def options(self, page):
        return page.locator('#drawPresetSelect option').all_inner_texts()

    def choose(self, page, name):
        page.locator('#drawPresetSelect').select_option(label=next(t for t in self.options(page) if name in t))
        page.wait_for_timeout(150)

    def shown(self, page, cy, rgb):
        U.park(page)
        return self.coverage(page, cy, rgb) > .9

    def test_a8_overwrite_and_rename(self):
        page = self.chart(magnet=False)
        self.draw_hline(page)
        self.saved(page, 'QA one', '#ff00ff')
        self.saved(page, 'QA one', '#ff8800')
        self.assertEqual(sum('QA one' in t for t in self.options(page)), 1, 'same name must overwrite, not duplicate')
        self.choose(page, 'QA one')
        self.presets_open(page)
        ren = self.button(page, '#drawSettings', 'rename|đổi tên') or self.button(page, '#drawBar', 'rename|đổi tên')
        self.assertIsNotNone(ren, 'no rename control')
        page.fill('#drawPresetName', 'QA two')
        page.once('dialog', lambda d: d.accept('QA two'))
        ren.click()
        page.wait_for_timeout(150)
        opts = ' | '.join(self.options(page))
        self.assertIn('QA two', opts)
        self.assertNotIn('QA one', opts)
        self.assertNotIn('QA one', json.dumps(self.st(page)['presets']))

    def test_a8_apply_to_selected_drawing(self):
        page = self.chart(magnet=False)
        _, cy = self.draw_hline(page)
        self.saved(page, 'QA magenta', '#ff00ff')
        self.close_settings(page)
        page.keyboard.press('Delete')
        _, cy2 = self.draw_hline(page, 3022.0)
        self.open_settings(page)
        self.set_colour(page, '#00aa00')
        self.close_settings(page)
        self.choose(page, 'QA magenta')
        self.close_settings(page)
        self.assertEqual(self.st(page)['count'], 1)
        self.assertTrue(self.shown(page, cy2, (255, 0, 255)), 'preset not applied to the selected drawing')

    def test_a8_default_per_tool_survives_reload(self):
        page = self.chart(magnet=False)
        self.draw_hline(page)
        self.saved(page, 'QA def', '#ff00ff')
        self.choose(page, 'QA def')
        self.presets_open(page)
        ctl = (self.control(page, 'input[type=checkbox]', 'default|mặc định', True)
               or self.button(page, '#drawSettings', 'default|mặc định') or self.button(page, '#drawBar', 'default|mặc định'))
        self.assertIsNotNone(ctl, 'no "set as default" control')
        ctl.click()
        self.close_settings(page)
        page.keyboard.press('Delete')
        page.reload()
        page.wait_for_function("window.MSASStudio&&MSASStudio.viewport()")
        H.load_dataset(page, self.ds, len(self.c) - 1)
        _, cy = self.draw_hline(page, 3022.0)
        page.keyboard.press('Escape')
        self.assertTrue(self.shown(page, cy, (255, 0, 255)), 'default preset not used for a new drawing of its tool')
        d = self.place(page, 'trend', self.xy(page, self.i, 2992), self.xy(page, self.j, 2992))
        self.assertNotIn('ff00ff', json.dumps(d).lower(), 'default of one tool leaked to another tool')


class DrawingFibAcceptance(SettingsBase):
    def fib(self):
        page = self.chart(magnet=False)
        a, b = self.xy(page, self.i, 3025), self.xy(page, self.j, 2990)
        self.place(page, 'fib', a, b)
        return page, a, b

    def level_labels(self, page):
        return ' | '.join(self.texts(page))

    def test_a10_fib_level_off_and_on(self):
        page, a, b = self.fib()
        rx = re.compile(r'0\.382|38\.2')
        self.assertRegex(self.level_labels(page), rx, 'oracle: default fib labels level 0.382')
        price = 2990 + (3025 - 2990) * .382
        cy = self.canvas_xy(page, self.i, price)[1]
        mid = int((a[0] + b[0]) / 2 - U.box(page)['x'])
        blue = (31, 78, 140)
        for want in (False, True):
            self.open_settings(page)
            self.tab(page, 'level|mức')
            box = self.control(page, 'input[type=checkbox]', r'0\.382|38\.2', True)
            self.assertIsNotNone(box, 'no on/off for level 0.382')
            box.set_checked(want)
            self.close_settings(page)
            page.keyboard.press('Escape')
            U.park(page)
            self.assertEqual(bool(rx.search(self.level_labels(page))), want)
            drawn = near(pixels(page), mid, cy, blue, r=2)
            self.assertEqual(drawn > 0, want, f'level line pixels {drawn}')
            self.click(page, mid + U.box(page)['x'], a[1])

    def test_a10_fib_level_text_colour_background(self):
        page, a, b = self.fib()
        self.open_settings(page)
        self.tab(page, 'level|mức')
        colour = self.control(page, 'input[type=color]', r'0\.382|38\.2', True)
        self.assertIsNotNone(colour, 'no per-level colour')
        colour.fill('#ff00ff')
        text = self.control(page, 'input[type=text]:not(#drawPresetName):not([inputmode=decimal])', r'0\.382|38\.2', True)
        self.assertIsNotNone(text, 'no per-level text')
        row_value = text.input_value()
        if re.fullmatch(r'[\d.]+', row_value):
            self.fail('only a value field found for the level; no per-level text field')
        text.fill('QALEVEL')
        self.tab(page, r'^\s*(style|kiểu)')
        bg = self.control(page, 'input[type=checkbox]', 'back|fill|nền')
        self.assertIsNotNone(bg, 'no background on/off')
        self.assertTrue(bg.is_checked())
        bg.set_checked(False)
        self.close_settings(page)
        page.keyboard.press('Escape')
        U.park(page)
        self.assertIn('QALEVEL', self.level_labels(page))
        img, v = pixels(page), U.vp(page)
        mid = int(v['left'] + (self.i + 8 - v['first']) * v['step'])      # between two candles: background only
        self.assertGreater(near(img, mid, self.canvas_xy(page, self.i, 2990 + 35 * .382)[1], (255, 0, 255), r=2), 0)
        y = self.canvas_xy(page, self.i, 2990 + 35 * .11)[1]      # between levels 0 and .236
        band = img[2][(int(y) * img[0] + mid) * 4:(int(y) * img[0] + mid) * 4 + 3]
        self.assertTrue(all(abs(band[k] - U.BG[k]) <= 4 for k in range(3)), f'background off but the band is tinted: {list(band)}')

    def levels(self, page):
        self.open_settings(page)
        self.tab(page, 'level|mức')

    def reselect(self, page, a, b):
        self.click(page, (a[0] + b[0]) / 2, a[1])

    def test_a10_custom_level(self):
        page, a, b = self.fib()
        self.levels(page)
        boxes = page.locator('#drawSettings input[type=checkbox]:visible').count()
        add = self.button(page, '#drawSettings', r'add|thêm|^\s*\+')
        self.assertIsNotNone(add, 'no "add level" control')
        add.click()
        self.assertGreater(page.locator('#drawSettings input[type=checkbox]:visible').count(), boxes, 'no new level row')
        field = self.tagged(page, """()=>{let c=[...document.querySelectorAll('#drawSettings input[type=checkbox]')].filter(e=>e.offsetParent);
          const vals=[...document.querySelectorAll('#drawSettings input')].filter(i=>i.offsetParent&&(i.type==='number'||i.inputMode==='decimal'));
          return vals.at(-1);}""")
        self.assertIsNotNone(field, 'no value field for the new level')
        field.fill('0.9')
        field.press('Tab')
        self.close_settings(page)
        page.keyboard.press('Escape')
        U.park(page)
        self.assertRegex(self.level_labels(page), r'(?<![\d.])(0\.9(?!\d)|90(\.0)?%)')
        v = U.vp(page)
        x = int(v['left'] + (self.i + 8 - v['first']) * v['step'])
        cy = self.canvas_xy(page, self.i, 2990 + 35 * .9)[1]
        self.assertGreater(near(pixels(page), x, cy, (31, 78, 140), r=2), 0, 'custom level line not drawn')

    def test_a10_labels_off(self):
        page, a, b = self.fib()
        self.assertIn('0.618', self.level_labels(page))
        self.levels(page)
        for _ in range(3):
            box = self.tagged(page, """()=>[...document.querySelectorAll('#drawSettings input[type=checkbox]')].find(e=>e.offsetParent&&e.checked&&
              /label|value|price|nhãn|giá|trị/i.test([e.id,e.name,e.getAttribute('aria-label'),...[...(e.labels||[])].map(l=>l.textContent)].join(' ')))""")
            if box is None:
                break
            box.click()
        self.close_settings(page)
        page.keyboard.press('Escape')
        U.park(page)
        self.assertNotRegex(self.level_labels(page), r'0\.618|61\.8', 'labels still drawn')
        self.assertEqual(self.st(page)['count'], 1)

    def test_a10_background_opacity(self):
        page, a, b = self.fib()
        v = U.vp(page)
        x = int(v['left'] + (self.i + 8 - v['first']) * v['step'])
        y = int(self.canvas_xy(page, self.i, 2990 + 35 * .11)[1])
        seen = []
        for attr in ('min', 'max'):
            self.levels(page)
            want = '(back|fill|nền).*(opacity|alpha|độ|mờ)|(opacity|độ mờ|độ đậm).*(back|fill|nền)'
            op = self.control(page, 'input[type=range],input[type=number]', want)
            if op is None:
                self.tab(page, r'^\s*(style|kiểu)')
                op = self.control(page, 'input[type=range],input[type=number]', want)
            self.assertIsNotNone(op, 'no background opacity control')
            op.fill(op.get_attribute(attr) or ('0' if attr == 'min' else '100'))
            self.close_settings(page)
            page.keyboard.press('Escape')
            U.park(page)
            img = pixels(page)
            px = img[2][(y * img[0] + x) * 4:(y * img[0] + x) * 4 + 3]
            seen.append(sum(abs(px[k] - U.BG[k]) for k in range(3)))
            self.reselect(page, a, b)
        self.assertGreater(seen[1], seen[0] + 25, f'opacity has no visible effect: distance from canvas colour {seen}')


class DrawingStorageAcceptance(SettingsBase):
    def test_a12_legacy_v1_drawings_load_unchanged(self):
        t0, t1 = self.c[30]['time'], self.c[50]['time']
        old = [{'id': 'a', 'type': 'hline', 'color': '#c0392b', 'pts': [{'t': t0, 'd': 0, 'p': 3007.5}]},
               {'id': 'b', 'type': 'trend', 'color': '#1e8449', 'pts': [{'t': t0, 'd': .25, 'p': 2995}, {'t': t1, 'd': 0, 'p': 3020}]},
               {'id': 'c', 'type': 'text', 'color': '#111111', 'text': 'OLDNOTE', 'pts': [{'t': t0, 'd': 0, 'p': 3022}]}]
        seed = f"localStorage.setItem('msas.drawings.v1:{self.ds}',{json.dumps(json.dumps(old))})"
        page = self.open(self.ds, storage=PREFS + ';' + seed)
        s = self.st(page)
        self.assertEqual([x['pts'] for x in s['items']], [x['pts'] for x in old])
        self.assertIn('OLDNOTE', self.texts(page))
        cy = self.canvas_xy(page, 30, 3007.5)[1]
        self.assertGreater(self.coverage(page, cy, (192, 57, 43)), .95, 'legacy hline no longer solid red')
        self.assertEqual(page.errs, [])

    def test_a12_hostile_storage_is_harmless(self):
        t0 = self.c[30]['time']
        bad = [None, 5, {'type': 'hline'}, {'id': 'x', 'type': '<img src=x onerror=window.__pwn=1>', 'pts': []},
               {'id': 'y', 'type': 'hline', 'color': 'red;"><img src=x onerror=window.__pwn=1>', 'pts': [{'t': t0, 'd': 0, 'p': 3000}],
                'style': {'width': 1e99, 'color': 'javascript:1'}, 'text': {'toString': 1}},
               {'id': 'z', 'type': 'fib', 'pts': [{'t': t0, 'd': 0, 'p': 1}], 'levels': 'no'}]
        for raw in (json.dumps(bad), '{"not":"array"', '"str"'):
            seed = (f"localStorage.setItem('msas.drawings.v1:{self.ds}',{json.dumps(raw)});"
                    "localStorage.setItem('msas.drawings.presets','{bad');localStorage.setItem('msas.drawPresets.v1','{bad')")
            page = self.open(self.ds, storage=PREFS + ';' + seed)
            x, y = self.xy(page, 30, 3007.5)
            self.click(page, x, y)
            self.assertEqual(page.errs, [], raw[:30])
            self.assertIsNone(page.evaluate('window.__pwn||null'))

    def test_a13_storage_event(self):
        p1 = self.chart(magnet=False)
        p2 = self.open(self.ds, ctx=p1.context)
        p1.bring_to_front()
        self.draw_hline(p1)
        p2.wait_for_function('MSASDraw.state().count===1')


class TwoChartBase(Base):
    rows = zigzag(200)
    requires = '!!window.MSASLayout&&!!document.getElementById("layoutMenu")'

    @classmethod
    def seed_data(cls):
        cls.m15 = U.import_csv(cls.base, csv_rows(cls.rows), 'fb4_m15.csv')
        cls.h1 = U.import_csv(cls.base, csv_rows(aggregate(cls.rows, 4)), 'fb4_h1.csv')
        cls.other = U.import_csv(cls.base, csv_rows(zigzag(200, base=100.0)), 'fb4_other.csv')

    def two(self, layout='2v', ds2=None, **kw):
        page = self.open(self.m15, **{'storage': None, **kw})
        self.layout(page, layout)
        f = page.query_selector('#pane2').content_frame()
        f.wait_for_function("window.MSASStudio&&MSASStudio.viewport&&MSASStudio.viewport()&&!document.getElementById('datasetSelect').disabled")
        self.all_sync(page)                 # so choosing pane 2's series cannot change pane 1
        self.pick(f, ds2 or self.m15)
        page.wait_for_timeout(300)
        return page, f

    def layout(self, page, layout):
        page.click('#layoutMenu')
        page.click(f'[data-layout="{layout}"]')
        if page.locator('#layoutPanel').is_visible():
            page.keyboard.press('Escape')
        page.wait_for_timeout(300)

    def pick(self, scope, ds):
        scope.select_option('#datasetSelect', ds)
        scope.wait_for_function("id=>MSASStudio.datasetId()===id&&!document.getElementById('datasetSelect').disabled", arg=ds)
        self.to_end(scope)

    def to_end(self, scope):
        scope.evaluate("()=>{const s=document.getElementById('scrubber');s.value=s.max;s.dispatchEvent(new Event('input',{bubbles:true}));}")
        scope.wait_for_timeout(300)

    def sync(self, page, name, on):
        page.click('#layoutMenu')
        sw = page.locator('#sync' + name)
        self.assertEqual(sw.get_attribute('role'), 'switch')
        if (sw.get_attribute('aria-checked') == 'true') != on:
            sw.click()
        self.assertEqual(sw.get_attribute('aria-checked'), 'true' if on else 'false')
        page.keyboard.press('Escape')
        page.wait_for_timeout(200)

    def all_sync(self, page, **on):
        for n in ('Symbol', 'Interval', 'Crosshair', 'Range'):
            self.sync(page, n, on.get(n, False))

    def vpf(self, scope):
        return scope.evaluate('MSASStudio.viewport()')

    def chart_box(self, page):
        return page.locator('#chart').bounding_box()

    def pane_box(self, page):
        return page.locator('#pane2').bounding_box()

    def wheel(self, page, box, delta, n):
        page.mouse.move(box['x'] + box['width'] * .4, box['y'] + box['height'] * .4)
        for _ in range(n):
            page.mouse.wheel(0, delta)
            page.wait_for_timeout(60)
        page.wait_for_timeout(300)

    def span(self, scope, rows_minutes):
        v = self.vpf(scope)
        start = self.rows[0][0].replace(tzinfo=timezone.utc).timestamp()
        return start + v['first'] * rows_minutes * 60, start + (v['first'] + v['count']) * rows_minutes * 60

    def tf_select(self, scope):
        ok = scope.evaluate("""()=>{const s=[...document.querySelectorAll('select')].find(s=>s.id!=='datasetSelect'&&s.id!=='speed'&&s.offsetParent&&
          [...s.options].some(o=>/^(H1|1h)$/i.test(o.value)||/^(H1|1h)$/i.test(o.textContent.trim())));if(s)s.setAttribute('data-qa-tf','1');return !!s;}""")
        self.assertTrue(ok, 'no timeframe selector offering H1 for an offline dataset')
        return scope.locator('[data-qa-tf]')

    def pick_tf(self, scope, tf):
        s = self.tf_select(scope)
        s.select_option(next(v for v, t in s.evaluate('s=>[...s.options].map(o=>[o.value,o.textContent.trim()])')
                             if tf.lower() in (v.lower(), t.lower())))
        scope.wait_for_timeout(600)

    def marked_columns(self, page, f, x):
        """Columns of pane 2's canvas that change strongly when pane 1 is hovered at client x."""
        box = self.chart_box(page)
        page.mouse.move(2, 2)
        page.wait_for_timeout(300)
        a = seen_pixels(page, f)
        page.mouse.move(x - 30, box['y'] + box['height'] / 2)
        page.mouse.move(x, box['y'] + box['height'] / 2, steps=5)
        page.wait_for_timeout(400)
        page.evaluate("document.getElementById('tooltip').style.visibility='hidden'")
        f.evaluate("document.getElementById('tooltip').style.visibility='hidden'")   # chart 2 shows its own box too (Feedback 5, F5): measure the line only
        b = seen_pixels(page, f)
        v = self.vpf(f)
        cols = []
        for cx in range(int(v['left']), int(v['left'] + v['innerW'])):
            if diff_count(a, b, (cx, v['top'], cx + 1, v['bottom'])) > .2 * (v['bottom'] - v['top']):
                cols.append(cx)
        return cols


class TwoChartLayoutAcceptance(TwoChartBase):
    def test_b1_layouts(self):
        page, f = self.two('2v')
        a, b = self.chart_box(page), self.pane_box(page)
        self.assertGreaterEqual(b['x'], a['x'] + a['width'] - 2, '2v must be left/right')
        self.assertEqual(page.evaluate('MSASLayout.state().layout'), '2v')
        self.layout(page, '2h')
        a, b = self.chart_box(page), self.pane_box(page)
        self.assertGreaterEqual(b['y'], a['y'] + a['height'] - 2, '2h must be top/bottom')
        self.layout(page, '1')
        self.assertFalse(page.locator('#pane2').is_visible())
        self.assertEqual(page.errs, [])

    def test_b2_divider_mouse_keys_dblclick(self):
        for layout, k, dim, key in (('2v', 0, 'width', 'ArrowRight'), ('2h', 1, 'height', 'ArrowDown')):
            with self.subTest(layout=layout):
                page, f = self.two(layout)
                first = self.chart_box(page)[dim]
                d = page.locator('#paneDivider').bounding_box()
                c = [d['x'] + d['width'] / 2, d['y'] + d['height'] / 2]
                page.mouse.move(*c)
                page.mouse.down()
                c[k] += 120
                page.mouse.move(*c, steps=12)         # crosses the iframe: must not lose the drag
                page.mouse.up()
                page.wait_for_timeout(300)
                dragged = self.chart_box(page)[dim]
                self.assertGreater(dragged, first + 60)
                page.locator('#paneDivider').focus()
                for _ in range(3):
                    page.keyboard.press(key)
                page.wait_for_timeout(300)
                self.assertGreater(self.chart_box(page)[dim], dragged)
                page.locator('#paneDivider').dblclick()
                page.wait_for_timeout(300)
                self.assertAlmostEqual(page.locator('.chart-panel').bounding_box()[dim], self.pane_box(page)[dim], delta=2,
                                       msg='double-click must give 50/50')

    def test_b3_independent_instrument(self):
        page, f = self.two(ds2=None)
        self.all_sync(page)
        self.pick(f, self.other)
        self.assertEqual(page.evaluate('MSASStudio.datasetId()'), self.m15)
        self.assertEqual(f.evaluate('MSASStudio.datasetId()'), self.other)
        before = self.vpf(page)
        self.wheel(page, self.pane_box(page), -100, 3)
        self.assertEqual(self.vpf(page)['visibleBars'], before['visibleBars'])
        self.assertLess(self.vpf(f)['visibleBars'], 40)

    def test_b10_narrow(self):
        page, f = self.two('2v', w=600, h=900)
        a, b = self.chart_box(page), self.pane_box(page)
        self.assertGreater(min(a['width'], b['width']), 280)
        self.assertGreater(min(a['height'], b['height']), 100)
        self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), 601)

    def test_b11_keys(self):
        page, f = self.two()
        self.all_sync(page)
        box = self.pane_box(page)
        page.mouse.click(box['x'] + box['width'] - 20, box['y'] + box['height'] * .45)     # price axis: activates without seeking
        page.wait_for_timeout(200)
        a0, b0 = self.vpf(page)['visibleBars'], self.vpf(f)['visibleBars']
        page.keyboard.press('+')
        page.wait_for_timeout(300)
        self.assertEqual(self.vpf(page)['visibleBars'], a0, 'key acted on the inactive pane')
        self.assertLess(self.vpf(f)['visibleBars'], b0, 'key did not act on the active pane')

    def test_b2_divider_touch(self):
        ctx = self.browser.new_context(viewport={'width': 1280, 'height': 800}, has_touch=True, reduced_motion='reduce')
        self.addCleanup(ctx.close)
        ctx.set_default_timeout(6000)
        ctx.route('**/api/news*', lambda r: r.fulfill(json=EMPTY_NEWS))
        page = self.open(self.m15, ctx=ctx)
        self.layout(page, '2v')
        first = self.chart_box(page)['width']
        d = page.locator('#paneDivider').bounding_box()
        x, y = d['x'] + d['width'] / 2, d['y'] + d['height'] / 2
        cdp = ctx.new_cdp_session(page)
        cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [{'x': x, 'y': y}]})
        for k in range(1, 13):
            cdp.send('Input.dispatchTouchEvent', {'type': 'touchMove', 'touchPoints': [{'x': x + 10 * k, 'y': y}]})
            page.wait_for_timeout(16)
        cdp.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})
        page.wait_for_timeout(300)
        self.assertGreater(self.chart_box(page)['width'], first + 80, 'touch drag did not resize the panes')

    def test_b11_active_pane_outline(self):
        page, f = self.two()

        def ring():
            page.mouse.move(2, 2)
            page.wait_for_timeout(250)
            b = self.pane_box(page)
            return [page.screenshot(clip=c) for c in (
                {'x': b['x'] - 2, 'y': b['y'] - 2, 'width': b['width'] + 2, 'height': 3},
                {'x': b['x'] - 2, 'y': b['y'] + b['height'] - 1, 'width': b['width'] + 2, 'height': 3},
                {'x': b['x'] - 2, 'y': b['y'], 'width': 3, 'height': b['height']})]
        box = self.pane_box(page)
        main = self.chart_box(page)
        page.mouse.click(main['x'] + main['width'] - 20, main['y'] + main['height'] * .45)      # price axis: no seek
        first, s1 = ring(), page.evaluate('MSASLayout.state().active')
        page.mouse.click(box['x'] + box['width'] - 20, box['y'] + box['height'] * .45)
        second, s2 = ring(), page.evaluate('MSASLayout.state().active')
        self.assertNotEqual(s1, s2, 'active pane did not change')
        self.assertNotEqual(first, second, 'no visible outline around the active pane')


class TwoChartSyncAcceptance(TwoChartBase):
    def test_oracle_crosshair_and_pane_probe(self):
        """Self-check on existing behaviour: the column probe finds the crosshair; an iframe copy exposes viewport()."""
        page = self.open(self.m15, storage=None)
        v, box = self.vpf(page), self.chart_box(page)
        x = box['x'] + v['left'] + 21.5 * v['step']
        cols = self.marked_columns(page, page, x)
        self.assertTrue(cols)
        self.assertAlmostEqual(sum(cols) / len(cols), v['left'] + 21.5 * v['step'], delta=2)
        page.evaluate("()=>{const f=document.createElement('iframe');f.id='qaframe';f.src=location.pathname+'?pane=2';"
                      "f.style.cssText='position:fixed;left:0;top:0;width:700px;height:600px';document.body.append(f);}")
        f = page.query_selector('#qaframe').content_frame()
        f.wait_for_function('window.MSASStudio&&MSASStudio.viewport&&MSASStudio.viewport()')
        self.assertEqual(self.vpf(f)['visibleBars'], 40)

    def test_b5_symbol_sync_on_off(self):
        page, f = self.two()
        self.all_sync(page)
        self.pick(page, self.other)
        self.assertEqual(f.evaluate('MSASStudio.datasetId()'), self.m15, 'symbol followed although off')
        self.pick(page, self.m15)
        self.sync(page, 'Symbol', True)
        self.pick(page, self.other)
        f.wait_for_function('id=>MSASStudio.datasetId()===id', arg=self.other)
        self.pick(f, self.m15)                                    # both directions
        page.wait_for_function('id=>MSASStudio.datasetId()===id', arg=self.m15)

    def test_b5_interval_sync_on_off(self):
        page, f = self.two()
        self.all_sync(page)
        self.pick_tf(page, 'H1')
        page.wait_for_timeout(500)
        self.assertEqual(self.vpf(f)['rows'], 200, 'interval followed although off')
        self.assertEqual(self.vpf(page)['rows'], 50)
        self.pick_tf(page, 'M15')
        self.sync(page, 'Interval', True)
        self.pick_tf(page, 'H1')
        f.wait_for_function('MSASStudio.viewport().rows===50')

    def test_b6_crosshair_by_time(self):
        page, f = self.two(ds2=self.h1, w=1600)
        self.all_sync(page)
        v, box = self.vpf(page), self.chart_box(page)
        i = v['first'] + 21
        x = box['x'] + v['left'] + (i - v['first'] + .5) * v['step']
        self.assertEqual(self.marked_columns(page, f, x), [], 'crosshair marked although off')
        self.sync(page, 'Crosshair', True)
        cols = self.marked_columns(page, f, x)
        self.assertTrue(cols, 'no crosshair mark in pane 2')
        w = self.vpf(f)
        want = w['left'] + (i // 4 - w['first'] + .5) * w['step']
        self.assertAlmostEqual(sum(cols) / len(cols), want, delta=max(2, w['step'] / 2),
                               msg='mark is not on the H1 candle containing the M15 instant')

    def test_b7_range_sync_on_off(self):
        page, f = self.two(ds2=self.h1)
        self.all_sync(page)
        before = self.vpf(f)
        self.wheel(page, self.chart_box(page), 100, 3)
        self.assertEqual((self.vpf(f)['first'], self.vpf(f)['count']), (before['first'], before['count']), 'range followed although off')
        self.sync(page, 'Range', True)
        self.wheel(page, self.chart_box(page), 100, 1)
        box = self.chart_box(page)
        U.drag(page, box['x'] + 150, box['y'] + 150, 300, 0)
        page.wait_for_timeout(500)
        s, d = self.span(page, 15), self.span(f, 60)
        self.assertAlmostEqual(d[0], s[0], delta=3600 * 1.01, msg=(s, d))
        self.assertAlmostEqual(d[1], s[1], delta=3600 * 1.01, msg=(s, d))
        settled = self.vpf(page), self.vpf(f)
        page.wait_for_timeout(800)
        self.assertEqual(settled, (self.vpf(page), self.vpf(f)), 'B8: panes keep updating each other')

    def test_b7_replay_no_lookahead(self):
        page, f = self.two(ds2=self.h1)
        self.all_sync(page, Range=True)
        for i in (101, 102, 103, 150, 8, 199):
            with self.subTest(i=i):
                H.load_dataset(page, self.m15, i)
                closed = (i + 1) * 900
                want = min(49, closed // 3600 - 1)
                f.wait_for_timeout(400)
                self.assertEqual(self.vpf(f)['current'], want, 'last H1 candle closed at or before the M15 close')

    def test_b7_range_off_cursors_independent(self):
        page, f = self.two(ds2=self.h1)
        self.all_sync(page, Symbol=False, Crosshair=True)
        H.load_dataset(page, self.m15, 101)
        f.evaluate("()=>{const s=document.getElementById('scrubber');s.value='30';s.dispatchEvent(new Event('input',{bubbles:true}));}")
        f.wait_for_function('MSASStudio.viewport().current===30')
        for key in ('ArrowRight', 'ArrowRight', 'ArrowLeft'):
            page.locator('#chart').focus()
            page.keyboard.press(key)
        page.wait_for_timeout(500)
        self.assertEqual(self.vpf(page)['current'], 102)
        self.assertEqual(self.vpf(f)['current'], 30, 'pane 2 cursor moved although Range sync is off')
        f.locator('#chart').focus()
        page.keyboard.press('ArrowRight')
        page.wait_for_timeout(500)
        self.assertEqual((self.vpf(page)['current'], self.vpf(f)['current']), (102, 31))

    def test_b8_one_action_one_update(self):
        spy = "window.__msgs=[];addEventListener('message',e=>window.__msgs.push(JSON.stringify(e.data)),true);"
        page, f = self.two(init=(spy,))
        box = self.chart_box(page)
        cx, cy = box['x'] + box['width'] * .4, box['y'] + box['height'] * .4

        def count(label, sync, action):
            with self.subTest(action=label):
                self.all_sync(page, **{sync: True})
                page.mouse.move(cx, cy)
                page.wait_for_timeout(700)
                for scope in (page, f):
                    scope.evaluate('window.__msgs.length=0')
                action()
                page.wait_for_timeout(900)
                got, back = ([m for m in x.evaluate('window.__msgs') if json.loads(json.loads(m) if m.startswith('"') else m).get('type')
                              in ('open', 'range', 'cross', 'push')] for x in (f, page))
                self.assertEqual(len(got), 1, f'pane 2 received {got}')
                self.assertLessEqual(len(back), 1, f'echoed to the host: {back}')
        count('one wheel notch', 'Range', lambda: page.mouse.wheel(0, 100))
        count('one pointer move', 'Crosshair', lambda: page.mouse.move(cx + 40, cy))
        count('one instrument choice', 'Symbol', lambda: page.select_option('#datasetSelect', self.other))


class TwoChartSeriesAcceptance(TwoChartBase):
    def test_b4_local_higher_timeframe(self):
        page = self.open(U.import_csv(self.base, csv_rows(self.rows[:198]), 'fb4_partial.csv'), storage=None)
        self.pick_tf(page, 'H1')
        self.to_end(page)
        want = aggregate(self.rows[:198], 4)
        v = self.vpf(page)
        self.assertEqual(v['rows'], len(want), 'the incomplete 50th hour (2 of 4 candles) must not be a closed candle')
        got = tuple(float(page.inner_text(f'#{k}Val').replace(',', '')) for k in ('open', 'high', 'low', 'close'))
        for g, w in zip(got, want[-1][1:]):
            self.assertAlmostEqual(g, w, places=2)
        holed = self.rows[:100] + self.rows[101:200]
        hole = U.import_csv(self.base, csv_rows(holed), 'fb4_hole.csv')
        page = self.open(hole, storage=None)
        self.pick_tf(page, 'H1')
        self.assertRegex(page.inner_text('body').lower(), r'missing|thiếu|incomplete|chưa đủ', 'missing candle not reported')

    def test_b9_reload(self):
        page, f = self.two('2h', ds2=self.other)
        self.all_sync(page, Crosshair=True, Range=False)
        page.locator('#paneDivider').focus()
        for _ in range(4):
            page.keyboard.press('ArrowDown')
        page.wait_for_timeout(300)
        before = page.evaluate('MSASLayout.state()')
        page.reload()
        page.wait_for_function("window.MSASLayout&&MSASLayout.state().layout==='2h'")
        g = page.query_selector('#pane2').content_frame()
        g.wait_for_function('id=>window.MSASStudio&&MSASStudio.datasetId()===id', arg=self.other)
        after = page.evaluate('MSASLayout.state()')
        self.assertAlmostEqual(after['ratio'], before['ratio'], delta=.01)
        self.assertEqual(after['sync'], before['sync'])

    def test_b10_offline_file(self):
        html = build_offline()
        self.addCleanup(shutil.rmtree, html.parent, True)
        requests = []
        ctx = self.browser.new_context(viewport={'width': 1440, 'height': 900}, offline=True)
        self.addCleanup(ctx.close)
        ctx.set_default_timeout(8000)
        ctx.add_init_script(PANE_DIAG)
        ctx.on('request', lambda r: requests.append(r.url) if r.url.startswith('http') else None)
        page = self.open(url=html.as_uri() + '?diagnostics=1', ctx=ctx)
        self.layout(page, '2v')
        f = page.query_selector('#pane2').content_frame()
        f.wait_for_function('window.MSASStudio&&MSASStudio.viewport&&MSASStudio.viewport()')
        self.sync(page, 'Symbol', True)
        self.pick(page, 'xauusd-sample')
        f.wait_for_function("MSASStudio.datasetId()==='xauusd-sample'")
        self.assertEqual(requests, [])
        self.assertEqual(page.errs, [])


class LiveFeed:
    """In-process gateway (tests/test_v71_ui_live.Live) with a fake exchange that honours the interval, candles ending now."""

    def __enter__(self):
        import test_live_gateway as G
        import test_v71_ui_live as L
        saved = G.T0, G.FakeExchange

        class MultiTF(saved[1]):
            def __call__(self, url, timeout):
                u = urllib.parse.urlsplit(url)
                q = dict(urllib.parse.parse_qsl(u.query))
                if u.path != '/api/v3/klines':
                    return super().__call__(url, timeout)
                size = {'1m': 1, '5m': 5, '15m': 15, '1h': 60}[q['interval']] * G.M1
                buckets = {}
                for k in sorted(k for k in self.candles if k <= self.now):
                    o, h, lo, c, v = self.candles[k]
                    b = buckets.get(k - k % size)
                    buckets[k - k % size] = (o, h, lo, c, v) if b is None else (b[0], max(b[1], h), min(b[2], lo), c, b[4] + v)
                start = int(q.get('startTime') or 0)
                keys = [k for k in buckets if k >= start]
                keys = keys[-int(q['limit']):] if not start else keys[:int(q['limit'])]
                return [[k, *map(str, buckets[k][:4]), str(buckets[k][4]), k + size - 1, '0', 1, '0', '0', '0'] for k in keys]
        G.T0 = (int(time.time()) // 300 * 300 - 300 * 60) * 1000
        G.FakeExchange = MultiTF
        self.restore = lambda: (setattr(G, 'T0', saved[0]), setattr(G, 'FakeExchange', saved[1]))
        self.live = L.Live(300)
        self.live.manager.subscribe('binance', 'BTCUSDT', 'M5').step()
        self.base, self.t0 = self.live.base, G.T0
        return self

    def __exit__(self, *exc):
        self.live.stop()
        self.restore()


class TwoChartLiveAcceptance(TwoChartBase):
    server_cls = LiveFeed

    @classmethod
    def seed_data(cls):
        pass

    def test_b4_live_provider_timeframes(self):
        m1, m5 = 'live:binance:BTCUSDT:M1', 'live:binance:BTCUSDT:M5'
        page = self.open(storage=None)
        page.wait_for_function('MSASStudio.isLive()')
        self.layout(page, '2v')
        self.all_sync(page)
        f = page.query_selector('#pane2').content_frame()
        f.wait_for_function('window.MSASStudio&&MSASStudio.viewport&&MSASStudio.viewport()')
        for scope, key in ((page, m1), (f, m5)):
            scope.select_option('#datasetSelect', key)
            scope.wait_for_function('id=>MSASStudio.datasetId()===id&&MSASStudio.isLive()', arg=key)
        page.wait_for_timeout(500)
        a, b = (x.evaluate('MSASStudio.snapshot().candles') for x in (page, f))
        self.assertEqual({ts(a[i + 1]['time']) - ts(a[i]['time']) for i in range(len(a) - 1)}, {60})
        self.assertEqual({ts(b[i + 1]['time']) - ts(b[i]['time']) for i in range(len(b) - 1)}, {300})
        last = b[-1]
        inside = [c for c in a if 0 <= ts(c['time']) - ts(last['time']) < 300]
        self.assertEqual(len(inside), 5, 'M5 and M1 heads do not cover the same time')
        self.assertEqual((last['open'], last['close']), (inside[0]['open'], inside[-1]['close']))
        self.assertEqual(page.errs, [])


class TwoChartNoticeAcceptance(TwoChartBase):
    SAID = ("window.__said=[];document.addEventListener('DOMContentLoaded',()=>{const n=document.getElementById('railLive');"
            "new MutationObserver(()=>{if(n.textContent.trim())window.__said.push(n.textContent)}).observe(n,{childList:true,characterData:true,subtree:true});});")

    @classmethod
    def seed_data(cls):
        pass

    def seek(self, page, i):
        page.evaluate("i=>{const s=document.getElementById('scrubber');s.value=String(i);s.dispatchEvent(new Event('input',{bubbles:true}));}", i)
        page.wait_for_timeout(120)

    def test_b11_no_duplicate_reversal_notice(self):
        probe = self.open('xauusd-sample', storage=None, init=(self.SAID,))
        found = None
        self.seek(probe, 0)
        for i in range(1, 40):                       # oracle: the step that announces a reversal on one chart
            probe.locator('#chart').focus()
            probe.keyboard.press('ArrowRight')
            probe.wait_for_timeout(120)
            if re.search(r'MSS', ' '.join(probe.evaluate('window.__said'))):
                found = i
                break
        self.assertIsNotNone(found, 'oracle: the sample has no announced reversal')
        page = self.open('xauusd-sample', storage=None, init=(self.SAID,))
        self.seek(page, found - 1)
        self.layout(page, '2v')
        f = page.query_selector('#pane2').content_frame()
        f.wait_for_function('window.MSASStudio&&MSASStudio.viewport&&MSASStudio.viewport()')
        self.all_sync(page, Symbol=True, Range=True)
        f.wait_for_function("MSASStudio.datasetId()==='xauusd-sample'")
        self.seek(page, found - 1)
        f.wait_for_function('i=>MSASStudio.viewport().current===i', arg=found - 1)
        for scope in (page, f):
            scope.evaluate('window.__said.length=0')
        page.locator('#chart').focus()
        page.keyboard.press('ArrowRight')
        f.wait_for_function('i=>MSASStudio.viewport().current===i', arg=found)
        page.wait_for_timeout(700)
        said = [t for scope in (page, f) for t in scope.evaluate('window.__said') if 'MSS' in t]
        self.assertEqual(len(said), 1, f'the same series announced {len(said)} times')


def news_payload(events):
    return {**EMPTY_NEWS, 'events': [{'id': i, 'title': t, 'at': at, 'country': 'USD', 'impact': 'High', 'forecast': '4.50%', 'previous': '4.25%'}
                                     for i, t, at in events]}


# fake upstream: the server process sees our feed at the Forex Factory URL and no other non-loopback host
LAUNCHER = r'''
import io,json,os,runpy,socket,sys,urllib.request
_gai=socket.getaddrinfo
def gai(host,*a,**k):
    if host not in ('127.0.0.1','localhost','::1',None):
        open(os.environ['QA_LOG'],'a').write('BLOCKED %s\n'%host);raise OSError('blocked by QA')
    return _gai(host,*a,**k)
socket.getaddrinfo=gai
_open=urllib.request.OpenerDirector.open
class R(io.BytesIO):
    status=code=200
    def __init__(s,b,u):super().__init__(b);s.headers=__import__('email').message_from_string('Content-Type: application/json\n\n');s.url=u
    def getcode(s):return 200
    def geturl(s):return s.url
    def info(s):return s.headers
def op(self,req,*a,**k):
    url=req if isinstance(req,str) else req.full_url
    if 'ff_calendar_thisweek' in url:
        open(os.environ['QA_LOG'],'a').write('FEED\n');return R(open(os.environ['QA_FEED'],'rb').read(),url)
    return _open(self,req,*a,**k)
urllib.request.OpenerDirector.open=op
sys.argv=['app/server.py'];sys.path.insert(0,'app');runpy.run_path('app/server.py',run_name='__main__')
'''


class NewsBase(Base):
    requires = '!!window.MSASNews'
    # span: 2025-06-16 00:00 UTC, 4 days
    EVENTS = [('e1', 'Federal Funds Rate', '2025-06-18T14:00:00+00:00'), ('e2', 'CPI m/m', '2025-06-18T18:30:00+00:00')]

    @classmethod
    def seed_data(cls):
        start = datetime(2025, 6, 16)
        cls.sets = {m: U.import_csv(cls.base, csv_rows(zigzag(n, start, m)), f'fb4_news_{m}.csv') for m, n in ((15, 300), (60, 75), (240, 19))}
        cls.daily = U.import_csv(cls.base, csv_rows(zigzag(30, datetime(2025, 6, 1), 1440)), 'fb4_news_d1.csv')
        cls.naive = U.import_csv(cls.base, csv_rows(zigzag(300, start, 15), tz=''), 'fb4_news_notz.csv')

    def markers(self, page):
        return page.evaluate("""()=>[...document.querySelectorAll('.news-marker')].filter(e=>e.getClientRects().length).map(e=>{
          const r=e.getBoundingClientRect(),c=document.getElementById('chart').getBoundingClientRect();
          return {ids:(e.dataset.eventIds||'').split(/[\\s,;|]+/).filter(Boolean),x:r.x+r.width/2-c.x,y:r.y+r.height/2-c.y,w:r.width,h:r.height,text:e.textContent.trim()}})""")

    def news_page(self, ds, events=None, index=None, **kw):
        page = self.open(ds, index, news=news_payload(events or self.EVENTS), **kw)
        return page

class NewsMarkerAcceptance(NewsBase):
    def test_c2_marker_position_m15_h1_h4(self):
        for minutes, ds in list(self.sets.items()) + [(1440, self.daily)]:
            with self.subTest(tf=minutes):
                c = candles_of(self.base, ds)
                index = next(i for i, k in enumerate(c) if ts(k['time']) >= ts('2025-06-18T20:00:00+00:00') or (minutes == 1440 and k['time'].startswith('2025-06-25')))
                page = self.news_page(ds, index=index)
                page.wait_for_selector('.news-marker')
                v = U.vp(page)
                for eid, _, at in self.EVENTS:
                    i = max(n for n, k in enumerate(c) if ts(k['time']) <= ts(at))
                    self.assertGreaterEqual(i, v['first'], 'oracle: event outside the visible window')
                    m = [m for m in self.markers(page) if eid in m['ids']]
                    self.assertEqual(len(m), 1, f'{eid} marker')
                    left = v['left'] + (i - v['first']) * v['step']
                    if len(m[0]['ids']) == 1:
                        self.assertTrue(left - 2 <= m[0]['x'] <= left + v['step'] + 2, (eid, minutes, m[0]['x'], left, v['step']))
                    self.assertGreater(m[0]['y'], v['bottom'] - 30, 'marker is not on the time axis')
                    self.assertLessEqual(max(m[0]['w'], m[0]['h']), 32, 'marker is not compact')

    def test_c2_markers_follow_pan_and_zoom(self):
        page = self.news_page(self.sets[15], index=299)
        c = candles_of(self.base, self.sets[15])
        U.zoom(page, 5)
        box = U.box(page)
        U.drag(page, box['x'] + 300, box['y'] + 150, 120, 0)
        v = U.vp(page)
        i = max(n for n, k in enumerate(c) if ts(k['time']) <= ts(self.EVENTS[0][2]))
        m = [m for m in self.markers(page) if 'e1' in m['ids']]
        self.assertTrue(m)
        self.assertAlmostEqual(m[0]['x'], v['left'] + (i - v['first'] + .5) * v['step'], delta=v['step'] / 2 + 3 + (0 if len(m[0]['ids']) == 1 else 15))

class NewsPopoverAcceptance(NewsBase):
    def test_c3_popover_open_close_en_vi(self):
        page = self.news_page(self.sets[60], index=70)
        mk = page.locator('.news-marker[data-event-ids*="e1"]')
        pop = page.locator('#newsPopover')
        text = {}
        for lang in ('en', 'vi'):
            page.select_option('#languageSelect', lang)
            page.wait_for_timeout(300)
            mk.click()
            self.assertTrue(pop.is_visible())
            text[lang] = pop.inner_text()
            for part in ('4.50%', '4.25%'):
                self.assertIn(part, text[lang])
            self.assertRegex(text[lang], r'\d{1,2}:\d{2}', 'no time')
            self.assertGreater(len(text[lang]), 90, 'no short explanation')
            self.assertNotRegex(text[lang], r'(?i)\bactual\b|thực tế:')
            mk.click()
            self.assertFalse(pop.is_visible(), 'second click')
            mk.click()
            page.keyboard.press('Escape')
            self.assertFalse(pop.is_visible(), 'Escape')
            mk.click()
            page.click('.brand')          # neutral spot outside (#dataDetails is collapsed to 1px at this width)
            self.assertFalse(pop.is_visible(), 'outside click')
        self.assertNotEqual(text['en'], text['vi'])
        self.assertRegex(text['vi'], r'[ăâđêôơưạảấầẩậắằặẹẻẽếềểệịỉọỏốồổộớờởợụủứừửữựỳỵỷỹ]')
        self.assertEqual(page.errs, [])

    def test_c4_same_moment_one_marker_with_count(self):
        ev = [(f'g{n}', f'Event {n}', '2025-06-18T14:00:00+00:00') for n in range(3)]
        page = self.news_page(self.sets[60], ev, index=70)
        page.wait_for_selector('.news-marker')
        m = self.markers(page)
        self.assertEqual(len(m), 1)
        self.assertEqual(sorted(m[0]['ids']), ['g0', 'g1', 'g2'])
        self.assertIn('3', m[0]['text'])
        page.click('.news-marker')
        for n in range(3):
            self.assertIn(f'Event {n}', page.inner_text('#newsPopover'))


class NewsSwitchAcceptance(NewsBase):
    def test_c8_toggle_off(self):
        page = self.news_page(self.sets[60], index=70)
        page.wait_for_selector('.news-marker')
        page.click('#toggleNews')
        page.wait_for_timeout(300)
        self.assertEqual(self.markers(page), [])
        page.reload()
        page.wait_for_function('window.MSASStudio&&MSASStudio.viewport()')
        H.load_dataset(page, self.sets[60], 70)
        page.wait_for_timeout(500)
        self.assertEqual(self.markers(page), [], 'off switch not remembered')
        page.click('#toggleNews')
        page.wait_for_selector('.news-marker')

    def test_c8_offline_file_no_network(self):
        html = build_offline()
        self.addCleanup(shutil.rmtree, html.parent, True)
        ctx = self.browser.new_context(offline=True)
        self.addCleanup(ctx.close)
        requests = []
        ctx.on('request', lambda r: requests.append(r.url) if r.url.startswith('http') else None)
        page = self.open(url=html.as_uri() + '?diagnostics=1', ctx=ctx)
        page.wait_for_timeout(1500)
        self.assertEqual(requests, [])
        self.assertEqual(page.errs, [])
        self.assertEqual(page.locator('#newsLayer').count(), 1, 'news layer missing from the offline build')

    def test_c9_no_time_zone_no_guess(self):
        page = self.news_page(self.naive, index=270)
        page.wait_for_timeout(800)
        self.assertEqual([m for m in self.markers(page) if m['ids']], [], 'an event was placed without a time zone')
        said = page.evaluate("""()=>[...document.querySelectorAll('[id^=news],[class*=news]')].map(e=>e.textContent+' '+(e.title||'')).join(' ')""")
        if page.locator('.news-marker').count():
            page.locator('.news-marker').first.click()
            said += ' ' + page.locator('#newsPopover').inner_text()
        self.assertRegex(said.lower(), r'time ?zone|múi giờ')


class NewsServerAcceptance(Base):
    def server_news(self, realtime):
        """Run the real server with a fake upstream; returns (api payload, upstream log)."""
        tmp = Path(tempfile.mkdtemp(prefix='fb4news_'))
        self.addCleanup(shutil.rmtree, tmp, True)
        feed = [{'title': t, 'country': c, 'date': d, 'impact': i, 'forecast': '1%', 'previous': '2%'} for t, c, d, i in (
            ('KEEP summer', 'USD', '2025-06-18T14:00:00-04:00', 'High'), ('KEEP winter', 'USD', '2025-01-15T08:30:00-05:00', 'High'),
            ('DROP medium', 'USD', '2025-06-18T10:00:00-04:00', 'Medium'), ('DROP eur', 'EUR', '2025-06-18T10:00:00-04:00', 'High'),
            ('DROP all', 'All', '2025-06-18T10:00:00-04:00', 'Holiday'))]
        (tmp / 'feed.json').write_text(json.dumps(feed), 'utf8')
        (tmp / 'run.py').write_text(LAUNCHER, 'utf8')
        port = H.free_port()
        env = {**os.environ, 'HOST': '127.0.0.1', 'PORT': str(port), 'DATA_DIR': str(tmp / 'data'), 'MSAS_REALTIME': realtime,
               'QA_FEED': str(tmp / 'feed.json'), 'QA_LOG': str(tmp / 'log')}
        proc = subprocess.Popen([sys.executable, str(tmp / 'run.py')], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            url = f'http://127.0.0.1:{port}/api/news?from=2025-01-01T00:00:00Z&to=2025-12-31T00:00:00Z'
            data, err = None, None
            for _ in range(50):
                time.sleep(.3)
                try:
                    data = json.load(urllib.request.urlopen(url, timeout=3))
                    if data.get('events') or realtime == 'false':
                        break
                except OSError as exc:
                    err = exc
            for _ in range(5):
                if data is not None:
                    urllib.request.urlopen(url, timeout=3).read()
            self.assertIsNotNone(data, f'GET /api/news failed: {err}')
            log = (tmp / 'log').read_text() if (tmp / 'log').exists() else ''
            return data, log
        finally:
            proc.terminate()
            proc.wait(10)

    def test_c1_server_filters_and_converts(self):
        data, log = self.server_news('true')
        got = {e['title']: e for e in data['events']}
        self.assertEqual(sorted(got), ['KEEP summer', 'KEEP winter'], data)
        self.assertEqual(ts(got['KEEP summer']['at']), ts('2025-06-18T18:00:00+00:00'))
        self.assertEqual(ts(got['KEEP winter']['at']), ts('2025-01-15T13:30:00+00:00'))
        for e in data['events']:
            self.assertEqual((e['country'], e['impact']), ('USD', 'High'))
            self.assertNotIn('actual', e)
            self.assertTrue(e['at'].endswith(('Z', '+00:00')), e['at'])
        self.assertEqual(log.count('FEED'), 1, 'C7: more than one fetch within an hour')

    def test_c8_realtime_off_no_upstream_call(self):
        _, log = self.server_news('false')
        self.assertEqual(log, '')


class NewsChipAcceptance(NewsBase):
    """C5b: an offline series that ends about now, so the next event is ahead of both the data and the clock."""

    @classmethod
    def seed_data(cls):
        cls.end = datetime.fromtimestamp(int(time.time()) // 900 * 900 - 900, timezone.utc).replace(tzinfo=None)
        cls.ds = U.import_csv(cls.base, csv_rows(zigzag(60, cls.end - timedelta(minutes=15 * 59))), 'fb4_chip.csv')

    def test_c5b_chip_names_next_event_and_jumps_to_it(self):
        at = lambda m: (self.end.replace(tzinfo=timezone.utc) + timedelta(minutes=m)).isoformat()
        page = self.open(self.ds, news=news_payload([('far', 'CPI m/m', at(60 * 24 * 3)), ('next', 'Federal Funds Rate', at(120))]))
        chip = page.locator('#newsNext')
        chip.wait_for(state='visible')
        text = chip.inner_text()
        self.assertIn('Federal Funds Rate', text + ' ' + (chip.get_attribute('title') or ''))
        self.assertRegex(text, r'\d', 'no countdown')
        b, box, v = chip.bounding_box(), U.box(page), U.vp(page)
        self.assertGreater(b['x'] + b['width'] / 2, box['x'] + box['width'] * .6, 'not at the right end')
        self.assertGreater(b['y'], box['y'] + v['bottom'] - 45, 'not at the time axis')
        chip.click()
        page.wait_for_timeout(500)
        self.assertTrue(page.locator('#newsPopover').is_visible(), 'explanation not opened')
        self.assertIn('Federal Funds Rate', page.inner_text('#newsPopover'))
        m = page.locator('.news-marker[data-event-ids*="next"]')
        self.assertTrue(m.is_visible(), 'event not brought into view')
        r, box, v = m.bounding_box(), U.box(page), U.vp(page)
        self.assertTrue(box['x'] + v['left'] - 2 <= r['x'] + r['width'] / 2 <= box['x'] + v['left'] + v['innerW'] + 2)


class NewsFutureLiveAcceptance(NewsBase):
    server_cls = LiveFeed

    @classmethod
    def seed_data(cls):
        pass

    def test_c5_future_marker_in_empty_space(self):
        head_time = self.srv.t0 / 1000 + 299 * 60
        at = datetime.fromtimestamp(head_time + 12 * 60, timezone.utc).isoformat()
        page = self.open(storage=None, news=news_payload([('fut', 'Federal Funds Rate', at)]))
        page.wait_for_function('MSASStudio.isLive()')
        page.select_option('#datasetSelect', 'live:binance:BTCUSDT:M1')
        page.wait_for_timeout(800)
        v0 = U.vp(page)
        self.assertEqual((v0['following'], v0['count']), (True, 40), 'default view changed')
        last = v0['left'] + (v0['head'] - v0['first'] + .5) * v0['step']
        self.assertGreater(last, v0['left'] + v0['innerW'] - 2 * v0['step'], 'newest candle not at the right edge by default')
        def candle_pixels(img, v, x0, x1):
            n = 0
            for y in range(int(v['top']), int(v['bottom'])):
                for x in range(int(x0), int(x1)):
                    o = (y * img[0] + x) * 4
                    p = img[2][o:o + 3]
                    n += p == b'\xff\xff\xff' or max(abs(p[0] - 110), abs(p[1] - 188), abs(p[2] - 118)) < 14 or max(p) < 30
            return n
        self.assertGreater(candle_pixels(pixels(page), v0, last - v0['step'] / 2, last + v0['step'] / 2), 8, 'oracle: candle probe')
        b = U.box(page)
        U.drag(page, b['x'] + v0['left'] + v0['innerW'] * .7, b['y'] + 200, -20 * v0['step'], 0)
        U.park(page)
        v = U.vp(page)
        self.assertAlmostEqual(v['step'], v0['step'], places=3, msg='candle width changed')
        xat = lambda i: v['left'] + (i - v['first'] + .5) * v['step']
        self.assertLess(xat(v['head']), v['left'] + v['innerW'] - 8 * v['step'], 'cannot pan past the newest candle')
        img = pixels(page)

        self.assertGreater(candle_pixels(img, v, xat(v['head']) - v['step'], xat(v['head']) + v['step'] / 2), 8,
                           'oracle: newest candle not found where viewport() puts it')
        self.assertLess(candle_pixels(img, v, xat(v['head']) + v['step'], v['left'] + v['innerW'] - 2), 12, 'something is drawn in the future')
        m = page.locator('.news-marker[data-event-ids*="fut"]')
        self.assertTrue(m.is_visible(), 'no marker at the future time')
        r = m.bounding_box()
        x, y = r['x'] + r['width'] / 2 - b['x'], r['y'] + r['height'] / 2 - b['y']
        left = v['left'] + (v['head'] + 12 - v['first']) * v['step']
        self.assertTrue(left - 2 <= x <= left + v['step'] + 2, f'marker x {x}, expected column {left}..{left + v["step"]}')
        self.assertGreater(y, v['bottom'] - 30, 'marker not on the time axis')
        self.assertEqual(page.errs, [])


VI_CHARS = re.compile('[ăâđêôơưạảấầẩậắằặẹẻẽếềểệịỉọỏốồổộớờởợụủứừửữựỳỵỷỹ]', re.I)


class CrossBase(TwoChartBase):
    requires = '!!(window.MSASLayout&&window.MSASDrawingCore&&window.MSASNews)'

    def both(self, layout='2v', ds2=None, **kw):
        kw.setdefault('storage', PREFS)
        kw.setdefault('w', 1600)
        return self.two(layout, ds2, **kw)

    def pxy(self, scope, i, price):
        v, b = scope.evaluate('MSASStudio.viewport()'), scope.locator('#chart').bounding_box()
        return (b['x'] + v['left'] + (i - v['first'] + .5) * v['step'],
                b['y'] + v['top'] + (v['max'] - price) / (v['max'] - v['min']) * v['innerH'])

    def drawn(self, scope):
        return scope.evaluate('MSASDraw.state().items')

    def draw(self, page, scope, tool, a, b=None, shift=False):
        scope.click(f'#drawTools [data-tool={tool}]')
        page.mouse.click(*a)
        if b:
            if shift:
                page.keyboard.down('Shift')
            page.mouse.move(*b)
            page.mouse.click(*b)
            if shift:
                page.keyboard.up('Shift')
        page.wait_for_timeout(250)
        return self.drawn(scope)[-1]

    def magnet(self, scope):
        if not scope.evaluate('MSASDraw.state().magnet'):
            scope.click('#drawMagnet')


class CrossDrawingAcceptance(CrossBase):
    def test_a_b_drawings_on_two_different_series(self):
        page, f = self.both(ds2=self.h1)
        m15, h1 = candles_of(self.base, self.m15), candles_of(self.base, self.h1)
        self.magnet(page)
        i = self.vpf(page)['first'] + 12
        k = self.vpf(f)['first'] + 20
        x, y = self.pxy(page, i, m15[i]['high'])
        a = self.draw(page, page, 'hline', (x, y + 4))
        x, y = self.pxy(f, k, h1[k]['low'])
        self.magnet(f)
        b = self.draw(page, f, 'hline', (x, y - 4))
        self.assertEqual((a['pts'][0]['t'], a['pts'][0]['p']), (m15[i]['time'], m15[i]['high']))
        self.assertEqual((b['pts'][0]['t'], b['pts'][0]['p']), (h1[k]['time'], h1[k]['low']), 'pane 2 does not snap to its own candles')
        self.assertEqual((len(self.drawn(page)), len(self.drawn(f))), (1, 1), 'drawings leaked between instruments')
        page.keyboard.press('Delete')                       # focus is in chart 2
        page.wait_for_timeout(200)
        self.assertEqual((len(self.drawn(page)), len(self.drawn(f))), (1, 0), 'Delete did not act on the active chart only')
        page.keyboard.press('Control+z')
        page.wait_for_timeout(200)
        self.assertEqual((len(self.drawn(page)), len(self.drawn(f))), (1, 1))
        self.assertEqual(page.errs, [])

    def test_a13_same_series_in_both_charts_with_shift(self):
        page, f = self.both()
        v = self.vpf(f)
        a = self.pxy(f, v['first'] + 8, 3007.5)
        d = self.draw(page, f, 'trend', a, (a[0] + 150, a[1] + 30), shift=True)
        self.assertEqual(d['pts'][0]['p'], d['pts'][1]['p'], 'Shift does not work in chart 2')
        page.wait_for_function('MSASDraw.state().count===1')
        self.assertEqual(self.drawn(page)[0]['pts'], d['pts'])
        v = self.vpf(page)
        self.draw(page, page, 'hline', self.pxy(page, v['first'] + 10, 3022))
        f.wait_for_function('MSASDraw.state().count===2')
        page.keyboard.press('Delete')
        f.wait_for_function('MSASDraw.state().count===1')


class CrossNewsAcceptance(CrossBase):
    EVENTS = [('e1', 'Federal Funds Rate', '2025-03-03T20:00:00+00:00'), ('e2', 'CPI m/m', '2025-03-04T12:30:00+00:00')]

    def marks(self, scope):
        return scope.evaluate("""()=>[...document.querySelectorAll('.news-marker')].filter(e=>e.getClientRects().length&&e.dataset.eventIds).map(e=>{
          const r=e.getBoundingClientRect(),c=document.getElementById('chart').getBoundingClientRect();
          return {ids:e.dataset.eventIds.split(/[\\s,;|]+/),x:r.x+r.width/2-c.x,y:r.y+r.height/2-c.y}})""")

    def check(self, scope, candles, label, events=None):
        v = self.vpf(scope)
        for eid, _, at in events or self.EVENTS:
            i = max(n for n, c in enumerate(candles) if ts(c['time']) <= ts(at))
            if not v['first'] <= i < v['first'] + v['count']:
                continue
            m = [m for m in self.marks(scope) if eid in m['ids']]
            self.assertEqual(len(m), 1, f'{label}: {eid} marker missing')
            left = v['left'] + (i - v['first']) * v['step']
            if len(m[0]['ids']) == 1:
                self.assertTrue(left - 2 <= m[0]['x'] <= left + v['step'] + 2, (label, eid, m[0]['x'], left, v['step']))
            self.assertGreater(m[0]['y'], v['bottom'] - 30, label)

    def wheel_both(self, page):
        for scope in (page, page.query_selector('#pane2').content_frame()):
            self.wheel(page, scope.locator('#chart').bounding_box(), 100, 4)

    def test_b_c_markers_in_both_charts_on_each_timeframe(self):
        page, f = self.both(news=news_payload(self.EVENTS))
        self.pick_tf(f, 'H1')
        self.to_end(f)
        self.wheel_both(page)
        m15, h1 = candles_of(self.base, self.m15), candles_of(self.base, self.h1)
        self.assertTrue(self.marks(page) and self.marks(f), 'no news markers in one of the charts')
        self.check(page, m15, 'chart 1 M15')
        self.check(f, h1, 'chart 2 H1')
        f.locator('.news-marker[data-event-ids*="e2"]').click()
        self.assertIn('CPI', f.locator('#newsPopover').inner_text())
        page.keyboard.press('Escape')
        self.sync(page, 'Range', True)
        box = self.chart_box(page)
        U.drag(page, box['x'] + 300, box['y'] + 150, 90, 0)
        page.wait_for_timeout(600)
        self.check(page, m15, 'chart 1 after a synced pan')
        self.check(f, h1, 'chart 2 after a synced pan')
        page.click('#toggleNews')
        page.wait_for_timeout(500)
        self.assertEqual((self.marks(page), self.marks(f)), ([], []), 'off switch does not reach both charts')
        self.assertEqual(page.errs, [])

    def test_b9_language_en_vi_reaches_both_charts(self):
        page, f = self.both(news=news_payload(self.EVENTS))
        self.wheel(page, f.locator('#chart').bounding_box(), 100, 6)

        def texts():
            out = {}
            f.locator('.news-marker[data-event-ids*="e"]').first.click()
            out['news'] = f.locator('#newsPopover').inner_text()
            f.locator('#newsPopover').press('Escape')
            d = self.draw(page, f, 'hline', self.pxy(f, self.vpf(f)['first'] + 10, 3007.5))
            f.locator('#drawBar button[aria-label*="ettings"],#drawBar button[aria-label*="ài đặt"]').first.click()
            out['dialog'] = f.locator('#drawSettings').inner_text()
            f.locator('#drawSettingsCancel').click()
            page.keyboard.press('Delete')
            page.click('#layoutMenu')
            out['layout'] = page.locator('#layoutPanel').inner_text()
            page.keyboard.press('Escape')
            out['pane'] = f.locator('body').inner_text()
            return out
        en = texts()
        page.select_option('#languageSelect', 'vi')
        f.wait_for_function("document.documentElement.lang==='vi'")
        page.wait_for_timeout(400)
        vi = texts()
        for key in en:
            with self.subTest(where=key):
                self.assertNotEqual(en[key], vi[key])
                self.assertIsNone(VI_CHARS.search(en[key].replace('Ngôn ngữ', '')), en[key][:300])
                self.assertIsNotNone(VI_CHARS.search(vi[key]))
        page.select_option('#languageSelect', 'en')
        f.wait_for_function("document.documentElement.lang==='en'")
        self.assertEqual(page.errs, [])


class CrossStateAcceptance(CrossBase):
    def test_b9_full_state_after_reload(self):
        page, f = self.both('2h', h=1000, news=news_payload([]))
        self.all_sync(page, Crosshair=True)
        self.pick_tf(f, 'H1')
        self.to_end(f)
        self.draw(page, page, 'hline', self.pxy(page, self.vpf(page)['first'] + 10, 3007.5))
        self.draw(page, f, 'hline', self.pxy(f, self.vpf(f)['first'] + 10, 3010))
        page.locator('#paneDivider').focus()
        for _ in range(3):
            page.keyboard.press('ArrowDown')
        page.select_option('#languageSelect', 'vi')
        page.click('#toggleNews')
        page.wait_for_timeout(500)

        def state(f):
            return {'layout': page.evaluate('MSASLayout.state().layout'), 'ratio': page.evaluate('MSASLayout.state().ratio'),
                    'sync': page.evaluate('MSASLayout.state().sync'), 'ds': (page.evaluate('MSASStudio.datasetId()'), f.evaluate('MSASStudio.datasetId()')),
                    'rows': (self.vpf(page)['rows'], self.vpf(f)['rows']), 'lines': (self.drawn(page), self.drawn(f)),
                    'lang': (page.evaluate('document.documentElement.lang'), f.evaluate('document.documentElement.lang')),
                    'news': page.locator('#toggleNews').get_attribute('aria-pressed'),
                    'height': round(self.pane_box(page)['height'])}
        before = state(f)
        self.assertEqual(before['rows'], (200, 50))
        page.reload()
        page.wait_for_function("window.MSASLayout&&MSASLayout.state().layout==='2h'")
        g = page.query_selector('#pane2').content_frame()
        g.wait_for_function("window.MSASStudio&&MSASStudio.viewport&&MSASStudio.viewport()&&MSASStudio.viewport().rows===50", timeout=15000)
        page.wait_for_function("MSASStudio.viewport().rows===200&&MSASDraw.state().count===1")
        page.wait_for_timeout(800)
        after = state(g)
        for key in before:
            with self.subTest(what=key):
                self.assertEqual(after[key], before[key])
        self.assertEqual(page.errs, [])


class CrossFutureAcceptance(CrossBase):
    server_cls = LiveFeed

    @classmethod
    def seed_data(cls):
        pass

    def edge(self, scope):
        v = self.vpf(scope)
        c = scope.evaluate('MSASStudio.snapshot().candles')
        step = ts(c[-1]['time']) - ts(c[-2]['time'])
        right = ts(c[v['head']]['time']) + (v['first'] + v['count'] - v['head']) * step
        return right, right - v['count'] * step, step, v

    def test_b7_c5_range_sync_with_future_space(self):
        head_open = self.srv.t0 / 1000 + 299 * 60
        ev = [('fut', 'Federal Funds Rate', datetime.fromtimestamp(head_open + 16 * 60, timezone.utc).isoformat())]
        page = self.open(storage=None, news=news_payload(ev), w=1600)
        page.wait_for_function('MSASStudio.isLive()')
        self.layout(page, '2v')
        self.all_sync(page)
        f = page.query_selector('#pane2').content_frame()
        f.wait_for_function('window.MSASStudio&&MSASStudio.viewport&&MSASStudio.viewport()')
        for scope, key in ((page, 'live:binance:BTCUSDT:M1'), (f, 'live:binance:BTCUSDT:M5')):
            scope.select_option('#datasetSelect', key)
            scope.wait_for_function('id=>MSASStudio.datasetId()===id&&MSASStudio.isLive()', arg=key)
        self.sync(page, 'Range', True)
        box = self.chart_box(page)
        v = self.vpf(page)                                  # no zoom: the 50-candle live history must cover the window
        U.drag(page, box['x'] + v['left'] + v['innerW'] * .7, box['y'] + 150, -20 * v['step'], 0)
        page.wait_for_timeout(800)
        (r1, l1, s1, v1), (r2, l2, s2, v2) = self.edge(page), self.edge(f)
        self.assertGreater(v1['first'] + v1['count'] - 1 - v1['head'], 10, 'chart 1 shows no future space')
        self.assertAlmostEqual(r2, r1, delta=s2 + s1, msg=('right edge', r1, r2))
        self.assertAlmostEqual(l2, l1, delta=s2 + s1, msg=('left edge', l1, l2))
        for scope, edge_left, step, v in ((page, l1, s1, v1), (f, l2, s2, v2)):
            m = scope.locator('.news-marker[data-event-ids*="fut"]')
            self.assertTrue(m.is_visible(), 'future event marker missing')
            r, b = m.bounding_box(), scope.locator('#chart').bounding_box()
            slot = (ts(ev[0][2]) - edge_left) // step
            left = b['x'] + v['left'] + slot * v['step']
            self.assertTrue(left - 2 <= r['x'] + r['width'] / 2 <= left + v['step'] + 2, ('marker column', r['x'], left, v['step']))
        settled = self.vpf(page), self.vpf(f)
        page.wait_for_timeout(1000)
        self.assertEqual(settled, (self.vpf(page), self.vpf(f)), 'B8: the charts keep moving each other')
        self.assertEqual(page.errs, [])


class CrossOfflineAcceptance(CrossBase):
    """The single HTML file, opened from disk without any network, with two charts."""

    def test_b10_offline_two_charts_all_features(self):
        html = build_offline()
        self.addCleanup(shutil.rmtree, html.parent, True)
        csv = html.parent / 'fb4_offline.csv'
        csv.write_bytes(csv_rows(self.rows))
        requests = []
        ctx = self.browser.new_context(viewport={'width': 1600, 'height': 900}, offline=True, reduced_motion='reduce')
        self.addCleanup(ctx.close)
        ctx.set_default_timeout(8000)
        ctx.add_init_script(PANE_DIAG)
        ctx.add_init_script("if(window===window.top&&!localStorage.getItem('qaseed')){%s;localStorage.setItem('qaseed','1');}" % PREFS)
        ctx.on('request', lambda r: requests.append(r.url) if r.url.startswith('http') else None)
        page = self.open(url=html.as_uri() + '?diagnostics=1', ctx=ctx)
        page.set_input_files('#csvFile', str(csv))
        page.wait_for_function('MSASStudio.viewport().rows===200')
        ds = page.evaluate('MSASStudio.datasetId()')
        self.to_end(page)
        self.layout(page, '2v')
        f = page.query_selector('#pane2').content_frame()
        f.wait_for_function('window.MSASStudio&&MSASStudio.viewport&&MSASStudio.viewport()')
        self.all_sync(page)
        self.pick(f, ds)
        with self.subTest('A13 drawings on file://'):
            self.draw(page, f, 'hline', self.pxy(f, self.vpf(f)['first'] + 10, 3007.5))
            page.wait_for_function('MSASDraw.state().count===1')
        with self.subTest('B4 local timeframe + B6 crosshair'):
            self.pick_tf(f, 'H1')
            self.to_end(f)
            self.assertEqual(self.vpf(f)['rows'], 50)
            self.sync(page, 'Crosshair', True)
            v, box = self.vpf(page), self.chart_box(page)
            page.mouse.move(box['x'] + v['left'] + 21.5 * v['step'], box['y'] + 200, steps=4)
            f.locator('#syncCross, .sync-cross').first.wait_for(state='visible', timeout=3000)
            w, mark = self.vpf(f), f.locator('.sync-cross').bounding_box()
            i = v['first'] + 21
            want = f.locator('#chart').bounding_box()['x'] + w['left'] + (i // 4 - w['first'] + .5) * w['step']
            self.assertAlmostEqual(mark['x'] + mark['width'] / 2, want, delta=w['step'] / 2 + 2)
        with self.subTest('B7 replay without look-ahead'):
            self.sync(page, 'Range', True)
            U.goto_index(page, 102)
            f.wait_for_function('MSASStudio.viewport().current===24', timeout=4000)
        with self.subTest('B9 reload'):      # offline imports are not persisted, so a bundled series is used here
            self.all_sync(page)
            f.select_option('#datasetSelect', 'xauusd-sample')     # the pane may keep its H1 timeframe
            f.wait_for_function("MSASStudio.datasetId().startsWith('xauusd-sample')")
            self.to_end(f)
            self.pick_tf(f, 'H1')
            self.to_end(f)
            rows = self.vpf(f)['rows']
            page.reload()
            page.wait_for_function("window.MSASLayout&&MSASLayout.state().layout==='2v'")
            g = page.query_selector('#pane2').content_frame()
            g.wait_for_function("window.MSASStudio&&MSASStudio.datasetId&&MSASStudio.datasetId().startsWith('xauusd-sample')", timeout=15000)
            page.wait_for_timeout(1500)
            self.assertEqual((self.vpf(g)['rows'], g.evaluate('MSASStudio.sourceInfo().timeframe'), rows),
                             (rows, 'H1', rows), "pane 2's timeframe did not survive the reload")
        self.assertEqual(requests, [])
        self.assertEqual(page.errs, [])


class RegressionBase(Base):
    @classmethod
    def seed_data(cls):
        tmp = Path(tempfile.mkdtemp(prefix='fb4base_'))
        cls.addClassCleanup(shutil.rmtree, tmp, True)
        tar = subprocess.run(['git', 'archive', BASELINE, 'app', 'static', 'samples', 'engine_worker', 'plugins', 'VERSION', 'scripts'],
                             cwd=ROOT, capture_output=True)
        if tar.returncode:
            tar = subprocess.run(['git', 'archive', BASELINE], cwd=ROOT, capture_output=True, check=True)
        tarfile.open(fileobj=io.BytesIO(tar.stdout)).extractall(tmp)

        class Old(H.Server):
            def __enter__(s):
                s.port = H.free_port()
                s.base = f'http://127.0.0.1:{s.port}'
                s.data = tempfile.mkdtemp(prefix='fb4old_')
                env = {**os.environ, 'HOST': '127.0.0.1', 'PORT': str(s.port), 'DATA_DIR': s.data, 'MSAS_REALTIME': 'false'}
                s.proc = subprocess.Popen([sys.executable, 'app/server.py'], cwd=tmp, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                for _ in range(100):
                    try:
                        urllib.request.urlopen(s.base + '/api/health', timeout=1).read()
                        return s
                    except OSError:
                        time.sleep(.15)
                raise RuntimeError('baseline server did not start')
        cls.old = Old().__enter__()
        cls.addClassCleanup(cls.old.__exit__, None, None, None)

    def pair(self, ds, index, **kw):
        out = []
        for base in (self.old.base, self.base):
            page = self.open(url=base + '/?diagnostics=1', storage=None, **kw)
            H.load_dataset(page, ds, index)
            page.wait_for_timeout(300)
            U.park(page)
            out.append(page)
        return out


class RegressionAcceptance(RegressionBase):
    def test_engine_files_unchanged(self):
        for name in ('static/engine.js', 'static/advanced_engine.js'):
            ref = subprocess.run(['git', 'show', f'{BASELINE}:{name}'], cwd=ROOT, capture_output=True, check=True).stdout
            sha = lambda b: hashlib.sha256(b.replace(b'\r\n', b'\n')).hexdigest()
            self.assertEqual(sha((ROOT / name).read_bytes()), sha(ref), name)

    def test_default_one_chart_same_look_and_engine_output(self):
        for ds, index in (('btcusd-sample', 39), ('xauusd-sample', 37)):
            with self.subTest(ds=ds):
                a, b = self.pair(ds, index)
                self.assertFalse(b.locator('#pane2').is_visible())
                sa, sb = (p.evaluate('MSASStudio.snapshot().analysis') for p in (a, b))
                self.assertEqual(sa, sb)
                va, vb = U.vp(a), U.vp(b)
                self.assertEqual(va, {k: vb.get(k) for k in va}, 'default chart geometry changed')
                pa, pb = pixels(a), pixels(b)
                self.assertLess(diff_count(pa, pb), .002 * pa[0] * pa[1], 'default chart pixels changed')


class RegressionBehaviourAcceptance(RegressionBase):
    def test_same_keyboard_and_mouse_behaviour(self):
        a, b = self.pair('xauusd-sample', 30)

        def script(p):
            out = []
            for key in ('ArrowLeft', 'ArrowLeft', '+', '-', 'ArrowRight', 'End', 'r'):
                p.keyboard.press(key)
                p.wait_for_timeout(80)
                out.append(U.vp(p))
            return out
        old, new = script(a), script(b)
        before = U.vp(b)                                     # Feedback 5, F2 replaces the baseline's click-to-seek
        b.mouse.click(*U.plot_center(b))
        b.wait_for_timeout(200)
        self.assertEqual(U.vp(b), before, 'a click in the plot moved something')
        self.assertEqual(old, [{k: n.get(k) for k in o} for o, n in zip(old, new)])

    def test_console_clean_en_vi_three_sizes(self):
        for w, h in ((1366, 768), (1920, 1080), (600, 900)):
            page = self.open(w=w, h=h, storage=PREFS)
            for lang in ('vi', 'en'):
                page.select_option('#languageSelect', lang)
                page.wait_for_timeout(300)
            for ds in ('xauusd-sample', 'btcusd-20250618'):
                H.load_dataset(page, ds, 20)
            self.assertEqual(page.errs, [], (w, h))


class CrossSpeedAcceptance(RegressionBase):
    def test_d1_every_replay_step_equals_the_full_reanalysis(self):
        a, b = self.pair('xauusd-sample', 0)
        for n, index in enumerate(list(range(1, 40)) + [5, 37, 12, 39, 0, 25]):
            for p in (a, b):
                p.evaluate(
                    "i=>{const s=document.getElementById('scrubber');s.value=String(i);s.dispatchEvent(new Event('input',{bubbles:true}));}", index)
                p.wait_for_function('i=>MSASStudio.snapshot().current===i', arg=index)
            sa, sb = (p.evaluate('MSASStudio.snapshot().analysis') for p in (a, b))
            self.assertEqual(sa, sb, f'step {n}, index {index}')

    def test_d2_pointer_moves_do_not_redraw_candles(self):
        spy = ("window.__paint=0;for(const n of ['fillRect','clearRect','strokeRect']){const o=CanvasRenderingContext2D.prototype[n];"
               "CanvasRenderingContext2D.prototype[n]=function(...a){if(this.canvas&&this.canvas.id==='chart')window.__paint++;return o.apply(this,a);};}")
        page = self.open('xauusd-sample', storage=None, init=(spy,))
        x, y = U.plot_center(page)
        page.mouse.move(x, y)
        page.wait_for_timeout(1500)
        page.evaluate("""()=>{window.__paint=0;window.__dom=0;new MutationObserver(m=>window.__dom+=m.length)
          .observe(document.getElementById('events'),{childList:true,subtree:true,characterData:true,attributes:true});}""")
        for k in range(30):
            page.mouse.move(x - 200 + 13 * k, y + (k % 5) * 6)
            page.wait_for_timeout(20)
        self.assertEqual(page.evaluate('[window.__paint,window.__dom]'), [0, 0], '[canvas paint calls, feed mutations]')

    def test_d3_validators_gzip_and_security_headers(self):
        def get(base, path, **headers):
            req = urllib.request.Request(base + path, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    return r.status, r.headers, r.read()
            except urllib.error.HTTPError as exc:
                return exc.code, exc.headers, exc.read()
        keep = ('content-security-policy', 'x-content-type-options', 'x-frame-options', 'referrer-policy', 'cross-origin-opener-policy', 'permissions-policy')
        secure = lambda h: {k.lower(): v for k, v in h.items() if k.lower() in keep}
        for path in ('/', '/studio.js', '/studio.css'):
            with self.subTest(path=path):
                status, head, body = get(self.base, path, **{'Accept-Encoding': 'gzip'})
                self.assertEqual((status, head.get('Content-Encoding')), (200, 'gzip'))
                self.assertTrue(gzip.decompress(body))
                tag = head.get('ETag')
                self.assertTrue(tag, 'no validator')
                again, head304, body304 = get(self.base, path, **{'If-None-Match': tag, 'Accept-Encoding': 'gzip'})
                self.assertEqual((again, body304), (304, b''))
                old = secure(get(self.old.base, path)[1])
                new = secure(head)
                self.assertTrue(old, 'oracle: baseline sends no security header')
                self.assertEqual(set(new), set(old))
                if path != '/':
                    self.assertEqual(new, old)


if __name__ == '__main__':
    unittest.main()
