"""Lane U1 / LOG-02 label (acceptance T05-T06 at UI level), on the real page in Chromium.

After a confirmed Major reversal (one Close beyond the active opposing level) the Main readout shows the confirmed direction,
never 'pending confirmation'; Internal stays UNKNOWN as the engine reports it. Fixtures: the up-then-single-close-below-ML
sequence of the G0 evidence and its mirror (synthetic, not market data).

Run: python -m unittest tests.test_fb_u1_log02   (skips when Playwright/Chromium are missing)
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests')]
import fb_u1_support as U  # noqa: E402

H = U.H
PW = BROWSER = SERVER = None


def setUpModule():
    global PW, BROWSER, SERVER
    PW, BROWSER = H.require_browser()
    SERVER = H.Server().__enter__()


def tearDownModule():
    if SERVER:
        SERVER.__exit__()
    if BROWSER:
        BROWSER.close()
    if PW:
        PW.stop()


BASE = [[100, 101, 99, 100], [100, 100.5, 95, 96], [96, 104, 96, 103], [103, 110, 102, 109], [109, 111, 105, 106],
        [106, 107, 100, 101], [101, 102, 98, 99], [99, 106, 99, 105], [105, 116, 104, 115], [115, 118, 113, 114],
        [114, 115, 108, 109]]
# 11 falls, 12 is THE break candle (Close 97 < ML 98), 13-15 keep falling so no opposite swing can confirm.
BREAK_DOWN = BASE + [[109, 110, 104, 105], [105, 106, 96, 97], [97, 98, 93, 94], [94, 95, 90, 91], [91, 92, 88, 89]]
mirror = lambda rows: [[200 - o, 200 - lo, 200 - h, 200 - c] for o, h, lo, c in rows]
BREAK_UP = mirror(BREAK_DOWN)
# These fixtures pin the V7.1 Major selection (ML = SL-6 at 98, one Close below it flips Main). The Feedback-3 default pullback filter
# (20-40 %) rejects that pullback (72 %: too deep), so the page runs under the open filter 0-200 % here. Expectations are unchanged.
OPEN = ("localStorage.setItem('msas.structure.v1',JSON.stringify({v:1,minPct:0,maxPct:200}))",)


def payload(rows, name):
    cs = [{'index': i, 'time': f'2026-01-05T{(i * 15) // 60:02d}:{(i * 15) % 60:02d}:00Z', 'open': o, 'high': h, 'low': lo,
           'close': c, 'volume': None} for i, (o, h, lo, c) in enumerate(rows)]
    return {'dataset': {'id': name, 'filename': name + '.csv', 'builtin': True}, 'meta': {'timeframe': 'M15', 'rows': len(cs)},
            'warnings': [], 'candles': cs}


class TestMainLabel(unittest.TestCase):
    def labels(self, page, rows, name, upto):
        page.evaluate('p=>MSASStudio.load(p)', payload(rows, name))
        page.wait_for_function('n=>MSASStudio.datasetId()===n', arg=name)
        out = []
        for i in range(10, upto + 1):
            U.goto_index(page, i)
            out.append(page.evaluate("[document.getElementById('majorDirection').textContent,document.getElementById('feedMajorTrend').textContent,document.getElementById('internalDirection').textContent]"))
        return out

    def check(self, rows, name, before, after):
        ctx, page = U.open_page(BROWSER, SERVER.base, init=OPEN)
        self.addCleanup(ctx.close)
        got = self.labels(page, rows, name, 15)
        self.assertEqual(got[1][0], before, 'bar 11: established Main direction')          # index 11
        for k, (major, feed, internal) in enumerate(got[2:], start=12):                     # 12..15: after the break close
            self.assertEqual(major, after, f'bar {k}: Main readout (strip)')
            self.assertEqual(feed, after, f'bar {k}: Main readout (rail)')
            self.assertNotIn('pending', major.lower() + feed.lower(), f'bar {k}: confirmed reversal still labelled pending')
            self.assertEqual(internal, 'UNKNOWN', f'bar {k}: Internal must stay as the engine reports it')
        self.assertEqual(page.errs, [])

    def test_t05_up_then_one_close_below_ml_reads_down_without_pending(self):
        self.check(BREAK_DOWN, 'u1-t05', 'UP', 'DOWN')

    def test_t06_down_then_one_close_above_mh_reads_up_without_pending(self):
        self.check(BREAK_UP, 'u1-t06', 'DOWN', 'UP')

    def test_pending_wording_is_gone_for_main_in_vi_too(self):
        ctx, page = U.open_page(BROWSER, SERVER.base, init=OPEN)
        self.addCleanup(ctx.close)
        page.select_option('#languageSelect', 'vi')
        got = self.labels(page, BREAK_DOWN, 'u1-t05-vi', 13)
        self.assertEqual(got[-1][0], 'GIẢM')


if __name__ == '__main__':
    unittest.main()
