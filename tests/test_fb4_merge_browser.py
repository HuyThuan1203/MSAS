"""Feedback 4: behaviour where two of the new parts meet (crosshair and zoom, drawings and a slow dataset)."""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests')]
import fb_u1_support as U  # noqa: E402
from test_fb4_future_browser import series  # noqa: E402

H = U.H
pw = browser = None


def setUpModule():
    global pw, browser
    pw, browser = H.require_browser()


def tearDownModule():
    browser.close()
    pw.stop()


class Merge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = H.Server().__enter__()
        cls.a, cls.b = (U.import_csv(cls.server.base, series(n), f'merge_{n}.csv') for n in (120, 60))

    @classmethod
    def tearDownClass(cls):
        cls.server.__exit__()

    def open(self):
        ctx, page = U.open_page(browser, self.server.base)
        self.addCleanup(ctx.close)
        page.select_option('#datasetSelect', self.a)
        page.wait_for_function('i=>MSASStudio.datasetId()===i', arg=self.a)
        return page

    def test_the_tooltip_appears_when_zoom_brings_a_candle_under_a_resting_pointer(self):
        page = self.open()
        U.goto_index(page, 19)                                      # 20 candles in a window of 40: the right half is empty
        v, b = U.vp(page), U.box(page)
        page.mouse.move(b['x'] + v['left'] + v['innerW'] * .6, b['y'] + 200)
        page.wait_for_timeout(150)
        self.assertFalse(page.locator('#tooltip').is_visible())
        for _ in range(6):
            page.mouse.wheel(0, -200)
            page.wait_for_timeout(80)
        v = U.vp(page)
        slot = int((v['innerW'] * .6) // v['step']) + v['first']
        self.assertLessEqual(slot, 19, 'the zoom did not bring a candle under the pointer')
        self.assertTrue(page.locator('#tooltip').is_visible())
        self.assertIn(f'{datetime(2026, 12, 1) + timedelta(hours=slot - 5):%Y-%m-%d %H:%M}', page.inner_text('#tooltip'))      # New York, EST = UTC-5
        tip = page.locator('#tooltip').bounding_box()
        self.assertTrue(b['x'] <= tip['x'] and tip['x'] + tip['width'] <= b['x'] + b['width'], (tip, b))

    def test_a_line_drawn_while_another_dataset_loads_belongs_to_the_chart_on_screen(self):
        page = self.open()
        U.goto_index(page, 60)
        waiting = []                                                # the answer for the other dataset is held back until the line is drawn
        page.route('**/api/datasets/' + self.b, lambda r: waiting.append(r))
        page.evaluate('i=>{const s=document.getElementById("datasetSelect");s.value=i;s.dispatchEvent(new Event("change",{bubbles:true}));}', self.b)
        page.evaluate("MSASDraw.setTool('hline')")
        cx, cy = U.plot_center(page)
        page.evaluate("([x,y])=>{const c=document.getElementById('chart');for(const t of ['pointerdown','mousedown','pointerup','mouseup','click'])"
                      "c.dispatchEvent(new (t.startsWith('p')?PointerEvent:MouseEvent)(t,{bubbles:true,cancelable:true,clientX:x,clientY:y,button:0,pointerId:1,pointerType:'mouse',isPrimary:true}))}", [cx, cy])
        self.assertEqual(page.evaluate('MSASDraw.state().count'), 1)
        for _ in range(100):
            if waiting:
                break
            page.wait_for_timeout(50)
        waiting[0].continue_()
        page.wait_for_function('i=>MSASStudio.datasetId()===i', arg=self.b, timeout=15000)
        page.wait_for_timeout(200)
        keys = page.evaluate("Object.keys(localStorage).filter(k=>k.startsWith('msas.drawings.v1:'))")
        self.assertEqual(keys, ['msas.drawings.v1:' + self.a])
        self.assertEqual(page.evaluate('MSASDraw.state().count'), 0, 'the line of one dataset is shown on another')


if __name__ == '__main__':
    unittest.main()
