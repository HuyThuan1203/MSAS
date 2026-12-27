"""Feedback 4, C5 / C5b in a real Chromium: empty time right of the newest candle. No candle or price is ever drawn there, the default
view and the candle width stay as they were, and a replay in the middle of a series cannot be panned past its cursor."""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests')]
import fb_u1_support as U  # noqa: E402
from test_fb4_news_browser import ROWS, Server  # noqa: E402

H = U.H
pw = browser = None


def setUpModule():
    global pw, browser
    pw, browser = H.require_browser()


def tearDownModule():
    browser.close()
    pw.stop()


def series(count):
    first = datetime(2026, 12, 1)
    rows = ['Timestamp,Open,High,Low,Close,Volume']
    for i in range(count):
        p = 100 + (i % 7)
        rows.append(f'{first + timedelta(hours=i):%Y-%m-%d %H:%M:%S}+00:00,{p},{p + 3},{p - 2},{p + 1},5')
    return '\n'.join(rows).encode()


class Future(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = Server(ROWS).__enter__()
        cls.long, cls.short = (U.import_csv(cls.server.base, series(n), f'future_{n}.csv') for n in (120, 12))
        cls.ctx, cls.page = U.open_page(browser, cls.server.base)

    @classmethod
    def tearDownClass(cls):
        cls.ctx.close()
        cls.server.__exit__()

    def at(self, ident, index):
        if self.page.evaluate('MSASStudio.datasetId()') != ident:
            self.page.select_option('#datasetSelect', ident)
            self.page.wait_for_function('i=>MSASStudio.datasetId()===i', arg=ident)
        U.goto_index(self.page, index)
        self.page.evaluate('MSASStudio.returnLive()')
        self.page.wait_for_function('MSASStudio.viewport().ahead===0')
        self.page.evaluate('new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))')     # `first` is that of the last frame drawn
        return U.vp(self.page)

    def pan(self, slots):
        v, b = U.vp(self.page), U.box(self.page)
        x = b['x'] + v['left'] + v['innerW'] * (.8 if slots > 0 else .2)
        U.drag(self.page, x, b['y'] + 200, -slots * v['step'], 0)
        U.park(self.page)
        return U.vp(self.page)

    def test_pan_past_the_newest_candle_and_back(self):
        v0 = self.at(self.long, 119)
        self.assertEqual((v0['count'], v0['first']), (40, 80), 'default view changed')
        v = self.pan(15)
        self.assertEqual((v['first'], v['ahead'], v['current'], v['count']), (95, 15, 119, 40))
        self.assertAlmostEqual(v['step'], v0['step'], places=6)
        self.assertTrue(self.page.locator('#followLive').is_visible(), 'no way back is offered')
        self.pan(25)
        v = self.pan(25)
        self.assertEqual((v['ahead'], v['first'] <= 119), (35, True), 'the candles left the screen')
        v = self.pan(-25)
        self.assertEqual(v['ahead'], 10, 'panning back does not follow the pointer')
        self.page.click('#followLive')
        self.page.wait_for_function('MSASStudio.viewport().first===80')
        self.assertTrue(self.page.locator('#followLive').is_hidden())

    def test_future_slots_carry_the_time_of_their_slot(self):
        self.at(self.long, 119)
        v = self.pan(30)
        texts = self.page.evaluate("""async()=>{const P=CanvasRenderingContext2D.prototype,real=P.fillText,out=[];
          P.fillText=function(s,x,y){if(this.canvas.id==='chart')out.push([s,x,y]);return real.call(this,s,x,y);};
          MSASStudio.redraw();await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));P.fillText=real;return out;}""")
        labels = [(s, round((x - v['left']) / v['step'] - .5 + v['first'])) for s, x, y in texts
                  if abs(y - (v['h'] - 27)) < 1 and x <= v['left'] + v['innerW']]      # right of the plot stands the name of the clock
        self.assertGreater(max(i for _, i in labels), 140, 'no time label in the future')
        for text, i in labels:      # hourly candles from 00:00 UTC: slot i opens at hour i; New York (EST) = UTC-5
            self.assertEqual(text, f'{(i - 5) % 24:02d}:00', f'slot {i}')

    def test_the_crosshair_names_the_time_of_an_empty_future_slot(self):
        self.at(self.long, 119)
        v, b = self.pan(20), U.box(self.page)
        for slot in (110, 119, 120, 131):                                   # hourly candles: slot i opens at hour i of 2026-12-01 UTC; New York (EST) = UTC-5
            self.page.mouse.move(b['x'] + v['left'] + (slot - v['first'] + .5) * v['step'], b['y'] + 200)
            self.page.wait_for_function("t=>{const e=document.getElementById('crossTime');return !e.hidden&&e.textContent===t}",
                                        arg=f'{datetime(2026, 12, 1) + timedelta(hours=slot - 5):%Y-%m-%d %H:%M}', timeout=3000)
            self.assertEqual(self.page.locator('#tooltip').is_visible(), slot < 120, 'a price where there is no candle')
        U.park(self.page)
        self.at(self.long, 70)                                              # in a replay nothing after the cursor has a time
        v = U.vp(self.page)
        self.assertEqual(v['first'] + v['count'] - 1, 70)

    def test_a_short_series_does_not_pan_into_nothing(self):
        self.at(self.short, 11)
        v = self.pan(27)
        self.assertEqual((v['first'], v['ahead']), (0, 0))
        self.assertTrue(self.page.locator('#followLive').is_hidden(), 'a way back is offered although nothing moved')

    def test_an_import_error_names_the_row(self):
        page = self.page
        bad = series(12).replace(b'2026-12-01 04:00:00+00:00,104,107,102,105', b'2026-12-01 04:00:00+00:00,104,90,102,105')
        page.set_input_files('#csvFile', {'name': 'bad.csv', 'mimeType': 'text/csv', 'buffer': bad})
        page.wait_for_selector('#errorbox.show')
        self.assertRegex(page.inner_text('#errorbox'), r'OHLC values are inconsistent.* Data row \d+\. \[INVALID_OHLC\]')
        page.errs.clear()           # the browser logs the refused request

    def test_a_replay_never_shows_time_after_its_cursor(self):
        v0 = self.at(self.long, 70)
        v = self.pan(20)
        self.assertEqual((v['first'], v['ahead'], v['viewRight']), (v0['first'], 0, None))
        self.assertFalse(self.page.evaluate('MSASStudio.showFuture(5)'))
        self.at(self.long, 119)
        self.pan(15)
        self.page.keyboard.press('ArrowLeft')
        self.page.wait_for_function('MSASStudio.viewport().current===118')
        self.assertEqual(U.vp(self.page)['ahead'], 0, 'empty space stayed in a replay')

    def test_zoom_keeps_the_empty_space_under_the_pointer(self):
        self.at(self.long, 119)
        v0, b = self.pan(15), U.box(self.page)
        x = v0['left'] + v0['step'] * 24.5                                  # the centre of the newest candle
        self.page.mouse.move(b['x'] + x, b['y'] + 200)
        self.page.mouse.wheel(0, 200)
        self.page.wait_for_function('c=>MSASStudio.viewport().count!==c', arg=v0['count'])
        v = U.vp(self.page)
        self.assertAlmostEqual(v['left'] + (119 - v['first'] + .5) * v['step'], x, delta=v['step'])
        for _ in range(12):
            self.page.mouse.wheel(0, -400)
        self.page.wait_for_function('MSASStudio.viewport().count===8')
        v = U.vp(self.page)
        self.assertLessEqual(v['first'], 119, 'zooming in lost every candle')
        U.park(self.page)

    def test_show_future_brings_a_reachable_slot_into_view_only(self):
        for ident, head in ((self.long, 119), (self.short, 11)):
            v0 = self.at(ident, head)
            self.assertFalse(self.page.evaluate('MSASStudio.showFuture(5000)'))
            self.page.wait_for_timeout(80)
            self.assertEqual(U.vp(self.page)['first'], v0['first'], 'an event out of reach moved the chart')
            self.assertTrue(self.page.evaluate('MSASStudio.showFuture(20)'))
            self.page.wait_for_timeout(80)
            v = U.vp(self.page)
            self.assertLess(head + 20 - v['first'], v['count'], 'slot not visible')
            self.assertEqual(self.page.evaluate('MSASStudio.snapshot().current'), head)
        self.assertEqual(getattr(self.page, 'errs', []), [])


if __name__ == '__main__':
    unittest.main()
