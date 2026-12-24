"""Lane U1 / UI-04 (T27), on the real page in Chromium.

UI-04  the Structure control, the 'swings' setting row, the zig-zag polyline and the HH / HL / LH / LL / SH? / SL? labels are
       gone from the production chart; the engine still computes the swings, MH / ML (and the other approved level overlays)
       keep their own toggles; stored preferences that still carry the removed key load without error and drop it.

Run: python -m unittest tests.test_fb_u1_structure   (skips when Playwright/Chromium are missing)
"""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests')]
import fb_u1_support as U  # noqa: E402

H = U.H
PW = BROWSER = SERVER = None

FULL_V1 = {'mhml': True, 'internal': True, 'swings': True, 'fvg': True, 'fvgZones': False, 'inside': True, 'raw': False,
           'major_reversal': True, 'mss_weak': True, 'cisd': True, 'volume': False, 'priceLabels': True,
           'drawTools': True, 'advancedPanels': True}
PIVOT_LABEL = re.compile(r'^(SH|SL|HH|HL|LH|LL)\??$')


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


def stored(layers, v=1):
    return "localStorage.setItem('msas.prefs.v1',%s)" % json.dumps(json.dumps({'v': v, 'layers': layers}))


def ops(page):
    return page.evaluate('window.__ops')


class TestStructureRemoved(unittest.TestCase):
    def open(self, storage=None, index=47):
        ctx, page = U.open_page(BROWSER, SERVER.base, storage=storage, init=[U.TRACE])
        self.addCleanup(ctx.close)
        page.select_option('#datasetSelect', 'xauusd-20250618')
        page.wait_for_function("MSASStudio.datasetId()==='xauusd-20250618'")
        U.goto_index(page, index)
        U.park(page)
        return page

    def test_t27_action_inventory_has_no_structure_control(self):
        page = self.open()
        self.assertEqual(page.locator('#toggleStructure').count(), 0, 'the Structure button must be gone')
        ids = page.evaluate("[...document.querySelectorAll('.layers button')].map(b=>b.id)")
        self.assertEqual(ids, ['toggleInside', 'toggleReversal', 'toggleRaw', 'toggleDraw'])   # B1: S+/C/B collapsed into one reversal layer; Feedback 4: the drawing toolbar
        page.click('#openSettings')
        prefs = page.evaluate("[...document.querySelectorAll('#settingsDialog [data-pref]')].map(b=>b.dataset.pref)")
        self.assertNotIn('swings', prefs, 'the swings / Structure row must be gone from Settings')
        for keep in ('mhml', 'internal', 'reversal', 'fvg', 'fvgZones', 'inside', 'volume', 'priceLabels'):
            self.assertIn(keep, prefs, f'unrelated setting {keep} must stay')
        self.assertEqual(page.errs, [])

    def test_t27_stored_v1_full_profile_with_swings_loads_and_draws_no_structure(self):
        page = self.open(storage=stored(FULL_V1, v=1))
        st = page.evaluate("({layers:{...MSASSettings.layers},status:MSASSettings.status()})")
        self.assertNotIn('swings', st['layers'], 'removed key must not survive into the live layers')
        self.assertEqual(st['status'], 'migrated')
        for k, want in FULL_V1.items():
            if k not in ('swings', 'major_reversal', 'mss_weak', 'cisd'):   # B1: the old reversal keys fold into `reversal`
                self.assertEqual(st['layers'][k], want, f'choice {k} altered by the migration')
        recorded = ops(page)
        zig = [o for o in recorded if o[0] == 'stroke' and o[1] == '#265dd4']
        self.assertEqual(zig, [], 'the zig-zag polyline is still drawn')
        labels = [o[1] for o in recorded if o[0] == 'text' and PIVOT_LABEL.match(o[1])]
        self.assertEqual(labels, [], 'pivot labels are still drawn')
        texts = [o[1] for o in recorded if o[0] == 'text']
        self.assertTrue(any(t.startswith('MH ') for t in texts) and any(t.startswith('ML ') for t in texts), f'MH / ML lines vanished: {texts}')
        self.assertEqual(page.errs, [])

    def test_t27_engine_swings_are_still_computed(self):
        page = self.open(storage=stored(FULL_V1, v=1))
        snap = page.evaluate("(()=>{const a=MSASStudio.snapshot().analysis;return {confirmed:a.confirmed.length,swings:a.swings.length,major:!!a.advanced.external.majorHigh}})()")
        self.assertGreater(snap['confirmed'], 1)
        self.assertGreater(snap['swings'], 1)

    def test_t27_compact_profile_and_next_change_drop_the_key_from_storage(self):
        page = self.open(storage=stored(FULL_V1, v=1))
        page.evaluate("MSASSettings.set('volume',true)")
        raw = json.loads(page.evaluate("localStorage.getItem('msas.prefs.v1')"))
        self.assertEqual(raw['v'], 3)   # B1: schema 3
        self.assertNotIn('swings', raw['layers'])
        self.assertTrue(raw['layers']['internal'], 'migrated explicit choices must be kept')

    def test_g5_f1_each_major_level_has_exactly_one_label_when_the_gutter_is_shown(self):
        page = self.open()
        texts = [o[1] for o in ops(page) if o[0] == 'text' and o[1].startswith(('MH', 'ML'))]
        self.assertEqual(sorted(t[:2] for t in texts), ['MH', 'ML'], texts)
        self.assertFalse([t for t in texts if ' \u00b7 ' in t], 'no second pill label beside the pivot ring: ' + repr(texts))

    def test_t27_mhml_has_its_own_toggle_and_no_other_one_moves_it(self):
        page = self.open()
        has = lambda: any(o[0] == 'text' and o[1].startswith(('MH ', 'ML ')) for o in ops(page))
        self.assertTrue(has())
        page.evaluate("MSASSettings.set('mhml',false)")
        page.wait_for_timeout(120)
        self.assertFalse(has(), 'MH / ML still drawn with the toggle off')
        page.evaluate("MSASSettings.set('mhml',true)")
        page.wait_for_timeout(120)
        self.assertTrue(has())
        for tid in ('toggleInside', 'toggleRaw'):          # unrelated layer buttons never touch MH / ML
            page.click('#' + tid)
            page.wait_for_timeout(100)
            self.assertTrue(has(), f'{tid} hid MH / ML')


if __name__ == '__main__':
    unittest.main()
