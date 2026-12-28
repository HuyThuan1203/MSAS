"""Feedback 3 (MSS pullback filter + Inside Bar confirmation) in the REAL page: real Chromium, real server.

P1  Settings > Structure: the delta filter changes the analysis of the WHOLE series (XAUUSD 2025-06-18: Main UP, ML 3378.745 at the
    default 20 / 40; Main DOWN, MH 3396.648 / ML 3373.545 at 0 / 200 and back), on the same candle, zoom, pan, price range and drawings,
    with no MSS / FVG announcement for old events;
P2  persistence under its OWN key (msas.structure.v1), corrupt / out-of-range storage = default, invalid input is refused and never
    stored, 'Reset display settings' leaves the filter alone and the filter reset leaves the display settings alone;
P3  the numbers are shown (delta line with level and time, EN and VI) and a pending MSS is a status, never a reversal; a gated S+ is
    drawn at the mother candle edge from the mother candle (Bybit BTCUSDT D1, the series of the owner's screenshots);
P4  375 px: no horizontal overflow (closed, open, invalid, pending); no console error anywhere;
P5  live and scrubbed-live: a change re-analyses the series and equals a fresh in-page analysis of the same candles.
Run: python -m unittest tests.test_fb3_ui_browser   (skips when Playwright/Chromium are missing)
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests')]
import fb_u1_support as U  # noqa: E402

H = U.H
PW = BROWSER = SERVER = None
XAU = 'xauusd-20250618'
PREFS = "localStorage.setItem('msas.prefs.v1',JSON.stringify({v:3,layers:{reversal:true,mhml:true,priceLabels:true,fvg:true,fvgZones:true}}));localStorage.setItem('msas.feedCollapsed','0')"
WATCH = """
window.__live=[];
document.addEventListener('DOMContentLoaded',()=>{new MutationObserver(()=>window.__live.push(document.getElementById('railLive').textContent)).observe(document.getElementById('railLive'),{childList:true,characterData:true,subtree:true});});
"""
ADV = ("(()=>{const a=MSASStudio.snapshot().analysis.advanced;return {trend:a.external.trend,mh:a.external.majorHigh&&a.external.majorHigh.price,"
       "ml:a.external.majorLow&&a.external.majorLow.price,pb:a.external.pullback,pending:a.mss.pending,policy:a.policy,current:MSASStudio.snapshot().current}})()")


def setUpModule():
    global PW, BROWSER, SERVER
    PW, BROWSER = H.require_browser()
    SERVER = H.Server().__enter__()


def tearDownModule():
    SERVER.__exit__(None, None, None)
    BROWSER.close()
    PW.stop()


def btc_d1_csv() -> bytes:
    j = json.loads((ROOT / 'fixtures' / 'feedback3' / 'bybit_btcusdt_d1.json').read_text('utf-8'))
    return ('Timestamp,Open,High,Low,Close\n' + '\n'.join(f'{r[0]} 00:00:00,{r[1]},{r[2]},{r[3]},{r[4]}' for r in j['rows'])).encode()


class Base(unittest.TestCase):
    W, HH, STORAGE = 1440, 900, PREFS

    def setUp(self):
        self.ctx, self.page = U.open_page(BROWSER, SERVER.base, self.W, self.HH, 1, init=[U.TRACE, WATCH], storage=self.STORAGE)
        self.addCleanup(self.ctx.close)

    def tearDown(self):
        self.assertEqual(self.page.errs, [], 'console / page errors')

    def use(self, dataset):
        self.page.select_option('#datasetSelect', dataset)
        self.page.wait_for_function('d=>MSASStudio.datasetId()===d', arg=dataset)
        self.page.wait_for_timeout(150)

    def adv(self):
        return self.page.evaluate(ADV)

    def settings(self):
        if not self.page.evaluate("document.getElementById('settingsDialog').open"):
            self.page.click('#openSettings')
        self.page.wait_for_selector('#structMin', state='visible')

    def lang_in_settings(self, lang):
        self.page.evaluate("document.querySelector('#settingsDialog [data-group=appearance]').open=true")
        self.page.select_option('#prefLang', lang)
        self.page.wait_for_timeout(200)

    def close_settings(self):
        if self.page.evaluate("document.getElementById('settingsDialog').open"):
            self.page.click('#settingsDone')

    def pair(self, lo, hi):
        """Type both fields the way a user does; each commit is Enter (the same path as blur)."""
        self.settings()
        for sel, v in (('#structMin', lo), ('#structMax', hi)):
            self.page.fill(sel, str(v))
            self.page.press(sel, 'Enter')
        self.page.wait_for_timeout(250)

    def stored(self):
        return self.page.evaluate("localStorage.getItem('msas.structure.v1')")

    def msg(self):
        return self.page.inner_text('#structMsg')

    def no_overflow(self):
        self.assertTrue(self.page.evaluate("document.documentElement.scrollWidth<=window.innerWidth&&document.body.scrollWidth<=window.innerWidth"),
                        self.page.evaluate("[document.documentElement.scrollWidth,document.body.scrollWidth,innerWidth]"))


class TestFlipSameView(Base):
    def test_p1_whole_series_reanalysed_on_the_same_candle_view_and_drawings_without_announcements(self):
        page = self.page
        page.evaluate("""d=>localStorage.setItem('msas.drawings.v1:xauusd-20250618',JSON.stringify([{type:'hline',color:'#000000',pts:[{t:d,d:0,p:3380}]}]))""",
                      '2025-06-18T06:00:00.000Z')
        self.use(XAU)
        U.goto_index(page, 47)
        before = self.adv()
        self.assertEqual((before['trend'], before['mh'], before['ml']), ('up', 3396.648, 3378.745))
        self.assertEqual((before['policy']['deltaMin'], before['policy']['deltaMax']), (0.2, 0.4))
        self.assertEqual((before['pb']['verdict'], before['pb']['selected']), ('pullback_too_deep', 'level2'))
        line = page.inner_text('#feedPullback')
        self.assertIn('Delta 43.64% (20-40%)', line)
        self.assertIn('pullback too deep, moved back to level 2', line)
        self.assertIn('3,378.745', line)
        self.assertEqual(page.get_attribute('#feedPullback', 'data-verdict'), 'pullback_too_deep')
        # a non-trivial view: zoomed, panned back, price range pinned by a vertical drag
        U.zoom(page, -4)
        cx, cy = U.plot_center(page)
        U.drag(page, cx, cy, 90, 40)
        view = lambda: {k: v for k, v in U.vp(page).items() if k in ('first', 'count', 'visibleBars', 'viewRight', 'yManual', 'min', 'max', 'current', 'step')}
        v0 = view()
        self.assertTrue(v0['yManual'])
        self.assertIsNotNone(v0['viewRight'])
        draws0 = page.evaluate('MSASDraw.state().count')
        self.assertEqual(draws0, 1)
        page.evaluate('window.__live.length=0')
        notices0 = page.evaluate('MSASStudio.fvg().notices')

        self.pair(0, 200)
        after = self.adv()
        self.assertEqual((after['trend'], after['mh'], after['ml']), ('down', 3396.648, 3373.545))
        self.assertEqual((after['policy']['deltaMin'], after['policy']['deltaMax']), (0, 2))
        self.assertEqual(self.stored(), '{"v":1,"minPct":0,"maxPct":200}')
        self.close_settings()
        page.wait_for_timeout(200)
        self.assertEqual(view(), v0, 'candle, zoom, pan and price range unchanged')
        self.assertEqual(page.evaluate('MSASDraw.state().count'), draws0)
        self.assertEqual([t for t in page.evaluate('window.__live') if t.strip()], [], 'no announcement for old events')
        self.assertEqual(page.evaluate('MSASStudio.fvg().notices'), notices0)
        self.assertIn('hidden', page.get_attribute('#chartSignal', 'class'))
        # the S+ DOWN at candle 37 is the active reversal now (it did not exist at 20 / 40): drawn, but never announced
        self.assertEqual(page.evaluate('MSASStudio.projection().active.at'), 37)
        self.assertEqual(page.evaluate('MSASStudio.annotation().state'), 'drawn')

        # back: reset the filter (own button), the old structure returns, everything else stays
        self.settings()
        page.click('#structReset')
        page.wait_for_timeout(250)
        back = self.adv()
        self.assertEqual((back['trend'], back['mh'], back['ml']), ('up', 3396.648, 3378.745))
        self.assertIsNone(self.stored(), 'default is not stored')
        self.assertEqual((page.input_value('#structMin'), page.input_value('#structMax')), ('20', '40'))
        self.close_settings()
        self.assertEqual(view(), v0)
        self.assertEqual([t for t in page.evaluate('window.__live') if t.strip()], [])

    def test_p1b_a_replay_prefix_before_the_flip_is_reanalysed_too(self):
        """The cursor is not the last candle: every prefix is recomputed under the new policy (candle 36 is before the 0/200 S+ at 37)."""
        self.use(XAU)
        U.goto_index(self.page, 38)
        self.assertEqual(self.adv()['trend'], 'up')
        self.pair(0, 200)
        a = self.adv()
        self.assertEqual((a['current'], a['trend']), (38, 'down'))       # S+ at 37 is visible at 38 under 0 / 200
        U.goto_index(self.page, 36)
        self.assertEqual(self.adv()['trend'], 'up')                      # and not yet at 36: no look-ahead
        U.goto_index(self.page, 30)
        self.close_settings()
        self.assertEqual(self.adv()['policy']['deltaMax'], 2)


class TestSettingsContract(Base):
    def test_p2_persistence_own_key_and_reload(self):
        self.use(XAU)
        self.pair(12.5, 60.25)
        self.assertEqual(json.loads(self.stored()), {'v': 1, 'minPct': 12.5, 'maxPct': 60.25})
        prefs = self.page.evaluate("localStorage.getItem('msas.prefs.v1')")
        self.assertNotIn('minPct', prefs)
        self.assertNotIn('delta', prefs.lower())
        self.page.reload(wait_until='networkidle')
        self.page.wait_for_function("window.MSASStudio&&MSASStudio.viewport&&document.querySelector('#progressCount').textContent.includes('/ 40')")
        a = self.adv()
        self.assertEqual((a['policy']['deltaMin'], a['policy']['deltaMax']), (0.125, 0.6025))
        self.settings()
        self.assertEqual((self.page.input_value('#structMin'), self.page.input_value('#structMax')), ('12.5', '60.25'))

    def test_p2_display_reset_and_filter_reset_are_separate(self):
        self.use(XAU)
        self.pair(10, 50)
        self.page.click('#pref_volume')                                   # a display preference
        self.assertTrue(self.page.evaluate("MSASSettings.layers.volume"))
        self.page.click('#settingsReset')                                 # 'Reset display settings'
        self.assertFalse(self.page.evaluate("MSASSettings.layers.volume"))
        self.assertEqual(json.loads(self.stored()), {'v': 1, 'minPct': 10, 'maxPct': 50}, 'display reset leaves the filter')
        self.assertEqual(self.adv()['policy']['deltaMin'], 0.1)
        self.assertEqual(self.page.inner_text('#settingsReset'), 'Reset display settings')
        self.page.click('#pref_volume')
        self.page.click('#structReset')                                   # filter reset leaves the display settings
        self.assertTrue(self.page.evaluate("MSASSettings.layers.volume"))
        self.assertEqual(self.adv()['policy']['deltaMin'], 0.2)
        self.assertIsNone(self.stored())

    def test_p2_invalid_values_are_refused_and_never_stored(self):
        self.use(XAU)
        self.settings()
        page = self.page
        cases = [('50', '40', 'Min must be lower than max.'), ('40', '40', 'Min must be lower than max.'), ('-1', '40', 'Values must be between 0 and 200.'),
                 ('20', '201', 'Values must be between 0 and 200.'), ('', '40', 'Enter both values as numbers.'), ('20', '', 'Enter both values as numbers.')]
        for lo, hi, text in cases:
            page.fill('#structMin', lo)
            page.fill('#structMax', hi)
            page.press('#structMax', 'Enter')
            page.wait_for_timeout(80)
            self.assertEqual(self.msg(), text, (lo, hi))
            self.assertEqual(page.get_attribute('#structMin', 'aria-invalid'), 'true')
            self.assertEqual(page.get_attribute('#structFilter', 'data-invalid'), '1')
            self.assertIsNone(self.stored(), f'{(lo, hi)} must not be stored')
            self.assertEqual(self.adv()['policy']['deltaMin'], 0.2, f'{(lo, hi)} must not be applied')
        # a pair typed in two steps: the first half alone is invalid (50 >= 40), the pair is valid once max follows
        page.fill('#structMin', '50')
        page.fill('#structMax', '100')
        page.press('#structMax', 'Enter')
        page.wait_for_timeout(200)
        self.assertEqual(self.msg(), '')
        self.assertEqual(page.get_attribute('#structFilter', 'data-invalid'), '0')
        self.assertEqual(json.loads(self.stored()), {'v': 1, 'minPct': 50, 'maxPct': 100})
        # an invalid edit after a valid one keeps the last valid policy
        page.fill('#structMax', '10')
        page.press('#structMax', 'Enter')
        self.assertEqual(self.msg(), 'Min must be lower than max.')
        self.assertEqual(json.loads(self.stored())['maxPct'], 100)
        self.assertEqual(self.adv()['policy']['deltaMax'], 1)
        # closing and reopening shows the applied pair again
        self.close_settings()
        self.settings()
        self.assertEqual((page.input_value('#structMin'), page.input_value('#structMax')), ('50', '100'))
        self.assertEqual(self.msg(), '')
        # the boundary pairs are valid
        self.pair(0, 200)
        self.assertEqual(self.adv()['policy']['deltaMax'], 2)
        self.pair(199.5, 200)
        self.assertEqual(self.adv()['policy']['deltaMin'], 1.995)

    def test_p2_localization_en_vi(self):
        self.use(XAU)
        U.goto_index(self.page, 47)
        self.settings()
        self.assertEqual(self.page.inner_text('#structFilter legend'), 'MSS pullback filter (delta)')
        self.assertIn('2y/(x1+x2)', self.page.inner_text('#structFilter'))
        self.assertIn('0 to 200', self.page.inner_text('#structFilter'))
        self.assertIn('Push alerts use the server configuration', self.page.inner_text('#structFilter'))
        self.page.fill('#structMin', '70')
        self.page.press('#structMin', 'Enter')
        self.assertEqual(self.msg(), 'Min must be lower than max.')
        self.lang_in_settings('vi')
        self.assertEqual(self.page.inner_text('#structFilter legend'), 'Bộ lọc nhịp hồi MSS (delta)')
        self.assertEqual(self.msg(), 'Giá trị tối thiểu phải nhỏ hơn tối đa.')
        self.assertIn('Cảnh báo đẩy dùng cấu hình máy chủ', self.page.inner_text('#structFilter'))
        self.assertIn('Delta 43.64% (20-40%): nhịp hồi quá sâu, lùi về mức 2', self.page.inner_text('#feedPullback'))
        self.assertEqual(self.page.inner_text('#settingsReset'), 'Đặt lại hiển thị')
        self.lang_in_settings('en')
        self.assertEqual(self.page.inner_text('#structFilter legend'), 'MSS pullback filter (delta)')
        self.assertEqual(self.msg(), 'Min must be lower than max.')


class TestCorruptStorage(unittest.TestCase):
    def test_corrupt_or_out_of_range_storage_falls_back_to_the_default(self):
        bad = ['garbage', '{"v":1,"minPct":50,"maxPct":10}', '{"v":1,"minPct":-5,"maxPct":10}', '{"v":1,"minPct":10,"maxPct":900}',
               '{"v":1,"minPct":"10","maxPct":20}', '{"v":1}', '[]', 'null', '{"v":1,"minPct":null,"maxPct":30}']
        for raw in bad:
            ctx, page = U.open_page(BROWSER, SERVER.base, 1440, 900, 1, storage=f"localStorage.setItem('msas.structure.v1',{json.dumps(raw)})")
            try:
                a = page.evaluate(ADV)
                self.assertEqual((a['policy']['deltaMin'], a['policy']['deltaMax']), (0.2, 0.4), raw)
                page.click('#openSettings')
                self.assertEqual((page.input_value('#structMin'), page.input_value('#structMax')), ('20', '40'), raw)
                self.assertEqual(page.errs, [], raw)
            finally:
                ctx.close()


class TestPendingAndGate(Base):
    @classmethod
    def setUpClass(cls):
        cls.dataset = U.import_csv(SERVER.base, btc_d1_csv(), 'fb3_btc_d1.csv')

    def setUp(self):
        super().setUp()
        self.page.reload(wait_until='networkidle')
        self.page.wait_for_function("window.MSASStudio&&MSASStudio.viewport&&document.querySelector('#progressCount').textContent.includes('/ 40')")
        self.use(self.dataset)
        self.idx = lambda day: self.page.evaluate('d=>MSASStudio.snapshot().candles.findIndex(c=>c.time.startsWith(d))', day)

    def test_p3_pending_is_a_status_never_a_reversal_and_the_gated_s_plus_is_drawn_from_the_mother_candle(self):
        page = self.page
        p, s = self.idx('2025-10-16'), self.idx('2025-11-04')
        self.assertTrue(0 < p < s)
        U.goto_index(page, p - 1)
        self.assertTrue(page.is_hidden('#mssPending'))
        page.evaluate('window.__live.length=0')
        page.click('#next')                                               # a +1 step INTO the pending state
        page.wait_for_timeout(250)
        a = self.adv()
        self.assertEqual(a['current'], p)
        self.assertEqual((a['trend'], a['pending']['direction']), ('up', 'down'))
        edge = a['pending']['edge']
        text = page.inner_text('#mssPendingText')
        self.assertTrue(text.startswith('MSS pending: Close must be below '), text)
        self.assertEqual(text, 'MSS pending: Close must be below ' + f'{edge:,.8f}'.rstrip('0').rstrip('.'))
        self.assertIn('Main stays UP', page.inner_text('#mssPendingDetail'))
        self.assertTrue(page.is_visible('#mssPendingChip'))
        # a status only: not the slot, not the banner, not announced, not drawn as MSS
        proj = page.evaluate('MSASStudio.projection()')
        self.assertTrue(proj['active'] is None or proj['active']['at'] < p)
        self.assertIn('hidden', page.get_attribute('#chartSignal', 'class'))
        self.assertEqual([t for t in page.evaluate('window.__live') if t.strip()], [])
        texts = [op[1] for op in page.evaluate('window.__ops') if op[0] == 'text']
        ann = page.evaluate('MSASStudio.annotation()')
        if proj['active'] is None:
            self.assertFalse([t for t in texts if t.startswith('MSS')], texts)
        else:                                                             # an EARLIER confirmed S+ may still be active; nothing is drawn for the pending one
            self.assertEqual([t for t in texts if t.startswith('MSS')], ['MSS ↑'])
            self.assertIn(f"{proj['anchor']['level']:,.2f}", texts)       # its price stands in the row below (Feedback 6, A)
        self.assertTrue(ann is None or abs(ann['level'] - edge) > 1e-9)
        # the audit has the localized pending event
        page.click('#auditSection summary')
        page.wait_for_timeout(150)
        rows = page.inner_text('#auditList')
        self.assertIn('MSS pending (Inside Bar)', rows)
        # VI
        page.select_option('#languageSelect', 'vi')
        page.wait_for_timeout(250)
        self.assertTrue(page.inner_text('#mssPendingText').startswith('MSS chờ xác nhận: Close phải thấp hơn '))
        self.assertIn('MSS chờ xác nhận (Inside Bar)', page.inner_text('#auditList'))
        page.select_option('#languageSelect', 'en')
        # still pending, still UP, on 2025-11-03
        U.goto_index(page, s - 1)
        a = self.adv()
        self.assertEqual((a['trend'], a['pending'] is not None), ('up', True))
        page.evaluate('window.__live.length=0')
        page.click('#next')                                               # the confirming candle: the gated S+ DOWN
        page.wait_for_timeout(300)
        a = self.adv()
        self.assertEqual((a['current'], a['trend'], a['pending']), (s, 'down', None))
        self.assertTrue(page.is_hidden('#mssPending'))
        proj = page.evaluate('MSASStudio.projection()')
        self.assertEqual((proj['active']['at'], proj['anchor']['confirmation']), (s, 'inside_bar_breakout'))
        self.assertAlmostEqual(proj['anchor']['level'], 102329.5, places=6)
        self.assertGreater(proj['anchor']['majorLevel'], proj['anchor']['level'])     # the original ML is kept, the level is the mother's edge
        mother = proj['anchor']['motherIndex']
        self.assertEqual(page.evaluate('i=>MSASStudio.snapshot().candles[i].low', mother), 102329.5)
        self.assertEqual(page.evaluate('i=>MSASStudio.snapshot().candles[i].time.slice(0,10)', mother), '2025-10-10')
        self.assertNotEqual(proj['anchor']['lineStartIndex'], proj['anchor']['pivotIndex'])
        self.assertEqual(proj['anchor']['lineStartIndex'], mother)
        page.mouse.move(5, 5)
        page.wait_for_timeout(200)
        ann, v = page.evaluate('MSASStudio.annotation()'), U.vp(page)
        self.assertEqual((ann['state'], ann['lineStartIndex']), ('drawn', mother))
        self.assertAlmostEqual(ann['y'], v['top'] + (v['max'] - 102329.5) / (v['max'] - v['min']) * v['innerH'], places=6)
        self.assertAlmostEqual(ann['x1'], v['left'] + (mother - v['first'] + .5) * v['step'], places=6)
        self.assertEqual([t for t in page.evaluate('window.__live') if t.strip()], [page.evaluate('document.getElementById("railLive").textContent')])
        self.assertIn('MSS ↓', page.inner_text('#railLive'))              # the S+ itself IS announced, once
        self.assertIn('MSS ↓', page.inner_text('#chartSignal'))
        # the audit row of the S+ and the delta line of the new pair
        a = self.adv()
        self.assertIsNone(a['pb'])                                        # no pair yet after the reversal (awaiting the new Major)

    def test_p3_the_filter_changes_the_pending_state_with_the_series(self):
        """At the pending candle a very narrow filter moves the Major pair back; the pending status then follows the new Major (or disappears)."""
        page = self.page
        p = self.idx('2025-10-16')
        U.goto_index(page, p)
        base = self.adv()
        self.assertEqual(base['pending']['majorLevel'], 108611.9)
        self.assertEqual(page.evaluate('MSASStudio.snapshot().analysis.advanced.external.majorLow.price'), 108611.9)
        self.pair(70, 71)                       # only a pullback of 70-71 % keeps level 1
        narrow = self.adv()
        self.assertEqual(narrow['current'], p)
        self.assertEqual((narrow['policy']['deltaMin'], narrow['policy']['deltaMax']), (0.7, 0.71))
        self.assertEqual(narrow['pending'] is None, page.is_hidden('#mssPending'))
        self.close_settings()
        self.assertEqual(self.adv()['current'], p)


class Narrow(Base):
    W, HH = 375, 740

    def test_p4_no_horizontal_overflow_at_375_px(self):
        page = self.page
        self.use(XAU)
        U.goto_index(page, 47)
        self.no_overflow()
        self.settings()
        self.no_overflow()
        page.fill('#structMin', '70')
        page.press('#structMin', 'Enter')
        self.assertEqual(self.msg(), 'Min must be lower than max.')
        self.no_overflow()
        box = page.locator('#structFilter').bounding_box()
        self.assertLessEqual(box['x'] + box['width'], 375)
        self.lang_in_settings('vi')
        self.no_overflow()
        self.assertLessEqual(page.locator('#structFilter').bounding_box()['x'] + page.locator('#structFilter').bounding_box()['width'], 375)
        self.close_settings()
        self.no_overflow()


class NarrowPending(Base):
    W, HH = 375, 740

    @classmethod
    def setUpClass(cls):
        cls.dataset = U.import_csv(SERVER.base, btc_d1_csv(), 'fb3_btc_d1_narrow.csv')

    def test_p4_pending_state_fits_375_px(self):
        page = self.page
        page.reload(wait_until='networkidle')
        page.wait_for_function("window.MSASStudio&&MSASStudio.viewport&&document.querySelector('#progressCount').textContent.includes('/ 40')")
        self.use(self.dataset)
        U.goto_index(page, page.evaluate("MSASStudio.snapshot().candles.findIndex(c=>c.time.startsWith('2025-10-16'))"))
        self.assertTrue(page.is_visible('#mssPendingChip'))
        self.no_overflow()
        chip = page.locator('#mssPendingChip').bounding_box()
        self.assertLessEqual(chip['x'] + chip['width'], 375)
        page.click('#feedToggle')                                         # expand the bottom sheet: the full sentence
        page.wait_for_timeout(250)
        self.no_overflow()


class LiveScrubbed(unittest.TestCase):
    """Live and scrubbed-live: the in-page result after a change equals a FRESH analysis of the same closed candles under the same policy."""

    FRESH = """p=>{const S=MSASStudio.snapshot(),E=MarketStructureEngine,A=AdvancedStructureEngine,c=S.candles,out={};
      for(const i of [S.current,c.length-1]){const b=E.analyzePrefix(c,i),a=A.analyzeAdvancedPrefix(c,i,b,p);
        out[i]=JSON.stringify([a.external,a.mss,a.events.length]);}
      const head=S.headAnalysis&&S.headAnalysis.advanced;
      return {fresh:out,cur:JSON.stringify([S.analysis.advanced.external,S.analysis.advanced.mss,S.analysis.advanced.events.length]),
        head:head?JSON.stringify([head.external,head.mss,head.events.length]):null,current:S.current,last:c.length-1,pol:S.analysis.advanced.policy}}"""

    def test_p5_live_head_and_scrubbed_live_follow_the_policy(self):
        from test_v71_ui_live import Live, open_live
        live = Live(60)
        self.addCleanup(live.stop)
        ctx, page = open_live(BROWSER, live.base)
        self.addCleanup(ctx.close)
        self.assertEqual(page.evaluate("MSASStudio.isLive()"), True)
        for pct in ((0, 200), (5, 15)):
            page.evaluate("([a,b])=>MSASSettings.structure.set(a,b)", list(pct))
            page.wait_for_timeout(250)
            pol = {'deltaMin': pct[0] / 100, 'deltaMax': pct[1] / 100}
            r = page.evaluate(self.FRESH, pol)
            self.assertEqual(r['pol']['deltaMin'], pol['deltaMin'])
            self.assertEqual(r['current'], r['last'])
            self.assertEqual(r['cur'], r['fresh'][str(r['current'])])
            self.assertEqual(r['head'], r['fresh'][str(r['last'])], 'the live head stream is rebuilt under the new policy')
            live.advance(2)                                                # new closed candles keep using the new policy
            page.wait_for_function('n=>MSASStudio.viewport().head>=n', arg=r['last'] + 2)
            r2 = page.evaluate(self.FRESH, pol)
            self.assertEqual(r2['cur'], r2['fresh'][str(r2['current'])])
            self.assertEqual(r2['head'], r2['fresh'][str(r2['last'])])
        # scrubbed-live: step back, change, the cursor stays, head and cursor both follow
        page.evaluate("()=>{const s=document.getElementById('scrubber');s.value=String(Number(s.max)-6);s.dispatchEvent(new Event('input',{bubbles:true}));}")
        page.wait_for_timeout(200)
        cur0 = page.evaluate('MSASStudio.snapshot().current')
        page.evaluate("MSASSettings.structure.reset()")
        page.wait_for_timeout(250)
        r = page.evaluate(self.FRESH, {'deltaMin': .2, 'deltaMax': .4})
        self.assertEqual(r['current'], cur0)
        self.assertLess(r['current'], r['last'])
        self.assertEqual(r['cur'], r['fresh'][str(r['current'])])
        self.assertEqual(r['head'], r['fresh'][str(r['last'])])
        self.assertEqual(page.errs, [])


if __name__ == '__main__':
    unittest.main()
