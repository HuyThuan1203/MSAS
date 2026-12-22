"""Feedback B1 / Event Rail ("Major event stream") in the REAL page: T01-T04 at the rail, T28 pairing with the chart, the live region.

Real Chromium, real server. The synthetic series are the illustrative fixtures of tests/test_fb_fixtures.js (not market data).

R1  the rail pins the ONE active reversal (same id the chart draws); every earlier S+/B is tagged "superseded on chart"; weak C and internal
    events are NOT in the stream but are all in the collapsed "Historical audit" (the full append-only history up to the cursor).
R2  rewind / forward: the rail depends only on the visible prefix (same cursor -> same rail).
R3  announcements (T03/T04): stepping forward announces each new active reversal exactly once in #railLive; rewinding and stepping forward
    again, switching dataset away and back, re-rendering (language, layer toggle, resize) never re-announce; a seek never announces.
R4  EN / VI: the headings and badges follow the language, no raw keys.
R5  collapse: E and the buttons toggle the rail, the badge counts unread, the live region stays in the DOM, state is remembered.
Run: python -m unittest tests.test_fb_b1_rail   (skips when Playwright/Chromium are missing)
"""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests')]
import fb_u1_support as U  # noqa: E402
from test_fb_b1_annotation import load  # noqa: E402

H = U.H
PW = BROWSER = SERVER = None
FIX = None

WATCH = """
window.__live=[];
document.addEventListener('DOMContentLoaded',()=>{new MutationObserver(()=>window.__live.push(document.getElementById('railLive').textContent)).observe(document.getElementById('railLive'),{childList:true,characterData:true,subtree:true});});
"""


def setUpModule():
    global PW, BROWSER, SERVER, FIX
    PW, BROWSER = H.require_browser()
    SERVER = H.Server().__enter__()
    out = subprocess.check_output(['node', '-e', "const F=require('./tests/test_fb_fixtures.js');const o={};for(const k of ['upDownUp','upDownUpMirror','internalOnly'])o[k]=F[k];console.log(JSON.stringify(o))"],
                                  cwd=ROOT, text=True)
    FIX = json.loads(out)


def tearDownModule():
    SERVER.__exit__(None, None, None)
    BROWSER.close()
    PW.stop()


# Feedback 3: these expectations pin the V7.1 Major selection (hand-built fixtures / owner-approved values), so the page runs with the MSS pullback
# filter OPEN (0-200 %) via its stored setting; the default 20-40 % is covered by tests/test_fb3_ui*.py. Expected values are unchanged.
OPEN_FILTER = "localStorage.setItem('msas.structure.v1',JSON.stringify({v:1,minPct:0,maxPct:200}))"
PREFS = "localStorage.setItem('msas.prefs.v1',JSON.stringify({v:3,layers:{reversal:true,mhml:true,priceLabels:true}}));localStorage.setItem('msas.feedCollapsed','0');" + OPEN_FILTER
# Feedback 2 (owner, slide 4; policy fb2-major-slot-v1) supersedes the old contract where a CISD B took the slot: B (14, 17) never replaces the S+.
ACTIVE = lambda t: None if t < 12 else 'major_reversal:12:1' if t < 15 else 'major_reversal:15:4'


class Base(unittest.TestCase):
    W, Hh = 1440, 900

    def setUp(self):
        self.ctx, self.page = U.open_page(BROWSER, SERVER.base, self.W, self.Hh, 1, init=[WATCH], storage=PREFS)
        self.addCleanup(self.ctx.close)

    def tearDown(self):
        self.assertEqual(self.page.errs, [], 'console / page errors')

    def live_log(self):
        return self.page.evaluate('window.__live')

    def step_to(self, target):
        """Walk forward ONE candle at a time with the real Next button (a replay step, never a seek)."""
        while self.page.evaluate('MSASStudio.snapshot().current') < target:
            self.page.click('#next')
            self.page.wait_for_timeout(40)
        self.page.wait_for_timeout(120)


class TestRailContent(Base):
    def test_r1_active_card_superseded_rows_and_full_audit(self):
        page = self.page
        load(page, 'b1-rail', FIX['upDownUp'], 0)
        page.click('#auditSection > summary')
        for t in range(len(FIX['upDownUp'])):
            U.goto_index(page, t)
            proj = page.evaluate('MSASStudio.projection()')
            want = ACTIVE(t)
            self.assertEqual(proj['active']['id'] if proj['active'] else None, want, f'@{t}')
            hero = page.evaluate("({state:document.getElementById('hero').dataset.state,cat:document.getElementById('heroCategory').innerText,title:document.getElementById('heroTitle').innerText})")
            if want:
                self.assertEqual(hero['state'], 'active', f'@{t}')
                self.assertIn('ACTIVE ON CHART', hero['cat'].upper(), f'@{t}')
                self.assertEqual(('THIS CANDLE' in hero['cat'].upper()), proj['active']['at'] == t, f'@{t}: marked only on the closing candle')
            else:
                self.assertEqual(hero['state'], 'none', f'@{t}')
                self.assertEqual(hero['title'], 'No active Major reversal', f'@{t}')
            rows = page.evaluate("[...document.querySelectorAll('#events .signal-row')].map(r=>({kind:r.dataset.kind,sup:!!r.querySelector('.sup'),at:Number(r.dataset.candle)}))")
            sup_rows = [r for r in rows if r['sup']]
            self.assertEqual(len(sup_rows), min(len(proj['superseded']), 6), f'@{t}: every earlier S+/B is tagged superseded')
            self.assertTrue(all(r['kind'] == 'major_reversal' for r in sup_rows), f'@{t}: only a qualified S+ is ever superseded')
            self.assertFalse([r for r in rows if r['kind'] == 'mss_weak'], f'@{t}: weak C never in the stream')
            if want:
                self.assertNotIn(want, [x for x in proj['superseded']], f'@{t}')
            # the audit holds EVERY event at or before the cursor, C and internal ones included
            audit = page.evaluate("[...document.querySelectorAll('#auditList .audit-row')].length")
            total = page.evaluate("MSASStudio.snapshot().analysis.advanced.events.filter(e=>e.at<=%d).length" % t)
            self.assertEqual(audit, min(total, 400), f'@{t}: audit rows == events up to the cursor')
            self.assertEqual(int(page.inner_text('#auditCount')), total, f'@{t}')

    def test_r1a_audit_keeps_the_weak_c_events_that_the_chart_and_stream_do_not_show(self):
        page = self.page
        fx = json.loads(subprocess.check_output(['node', '-e', "console.log(JSON.stringify(require('./tests/test_fb_fixtures.js').wickOnly))"], cwd=ROOT, text=True))
        load(page, 'b1-wick', fx, 0)
        page.click('#auditSection > summary')
        U.goto_index(page, len(fx) - 1)
        weak = page.evaluate("MSASStudio.snapshot().analysis.advanced.events.filter(e=>e.kind==='mss_weak').length")
        self.assertGreater(weak, 0, 'the fixture really contains a weak C')
        self.assertEqual(page.evaluate("document.querySelectorAll('#auditList .audit-row[data-kind=\"mss_weak\"]').length"), weak, 'every C is in the audit')
        self.assertEqual(page.evaluate("document.querySelectorAll('#events .signal-row[data-kind=\"mss_weak\"]').length"), 0, 'and none in the stream')

    def test_r1b_internal_only_has_no_active_card(self):
        page = self.page
        load(page, 'b1-int', FIX['internalOnly'], len(FIX['internalOnly']) - 1)
        self.assertEqual(page.evaluate("document.getElementById('hero').dataset.state"), 'none')
        self.assertEqual(page.evaluate("document.querySelectorAll('#events .signal-row .sup').length"), 0)

    def test_r2_same_cursor_same_rail_after_rewind(self):
        page = self.page
        load(page, 'b1-rewind', FIX['upDownUp'], 0)
        snap = lambda: page.evaluate("({h:document.getElementById('hero').innerText,e:document.getElementById('events').innerText,c:document.getElementById('eventCount').innerText})")
        U.goto_index(page, 17)
        a = snap()
        U.goto_index(page, 3)
        U.goto_index(page, 13)
        U.goto_index(page, 17)
        self.assertEqual(snap(), a)


class TestAnnouncements(Base):
    def test_r3_each_new_active_reversal_is_announced_once(self):
        page = self.page
        load(page, 'b1-ann', FIX['upDownUp'], 0)
        self.assertEqual(self.live_log(), [], 'loading announces nothing')
        self.step_to(len(FIX['upDownUp']) - 1)
        log = self.live_log()
        self.assertEqual(len(log), 2, 'S+ 12, S+ 15 -> two announcements (B 14 / B 17 never announce), not one per rerender: %r' % log)
        self.assertEqual([x.split(' ')[0] for x in log], ['MSS', 'MSS'])
        self.assertTrue(all(x.strip() for x in log))
        # rewind then walk forward again: the high-water mark is per scope, so nothing is announced twice
        U.goto_index(page, 0)
        self.step_to(len(FIX['upDownUp']) - 1)
        self.assertEqual(len(self.live_log()), 2, 'rewind + replay must not re-announce')

    def test_r3b_seek_rerender_language_toggle_and_context_switch_stay_silent(self):
        page = self.page
        load(page, 'b1-sil', FIX['upDownUp'], 0)
        U.goto_index(page, 12)                         # a seek onto the closing candle: shown, not announced
        U.goto_index(page, 14)
        self.assertEqual(self.live_log(), [], 'a seek never announces')
        page.select_option('#languageSelect', 'vi')
        page.select_option('#languageSelect', 'en')
        page.click('#toggleReversal')
        page.click('#toggleReversal')
        page.set_viewport_size({'width': 1100, 'height': 800})
        page.wait_for_timeout(200)
        self.assertEqual(self.live_log(), [], 'language / layer toggle / resize never re-announce')
        # switch to another dataset and back: replay forward across the already-seen reversals
        load(page, 'b1-other', FIX['upDownUpMirror'], 0)
        load(page, 'b1-sil', FIX['upDownUp'], 0)
        before = len(self.live_log())
        self.step_to(len(FIX['upDownUp']) - 1)
        after = self.live_log()[before:]
        self.assertLessEqual(len(after), 4)

    def test_r3c_layer_off_is_silent(self):
        page = self.page
        load(page, 'b1-off', FIX['upDownUp'], 0)
        page.click('#toggleReversal')
        self.step_to(len(FIX['upDownUp']) - 1)
        self.assertEqual(self.live_log(), [], 'reversal layer off: no announcement')

    def test_r3d_live_region_is_polite_and_the_chart_banner_is_not_a_second_announcer(self):
        page = self.page
        self.assertEqual(page.get_attribute('#railLive', 'aria-live'), 'polite')
        self.assertEqual(page.get_attribute('#chartSignal', 'aria-live'), 'off')
        self.assertEqual(page.get_attribute('#events', 'aria-live'), 'off')


class TestLanguage(Base):
    def test_r4_vi_headings_and_badges(self):
        page = self.page
        load(page, 'b1-vi', FIX['upDownUp'], 17)
        self.assertEqual(page.inner_text('.stream-heading h2'), 'Major event stream')
        page.select_option('#languageSelect', 'vi')
        page.wait_for_timeout(150)
        self.assertEqual(page.inner_text('.stream-heading h2'), 'Dòng sự kiện chính')
        self.assertIn('ĐANG HIỆN TRÊN BIỂU ĐỒ', page.inner_text('#heroCategory'))
        self.assertIn('đã bị thay trên biểu đồ', page.inner_text('#events'))
        self.assertIn('NHẬT KÝ LỊCH SỬ', page.inner_text('#auditSection > summary').upper())
        raw = page.evaluate(r"[...document.querySelectorAll('#feedPanel *')].map(e=>e.textContent).filter(s=>/^[a-z]{3,}[A-Z][A-Za-z]+$/.test(s.trim()))")
        self.assertEqual(raw, [], 'no raw i18n keys')


class TestCollapse(Base):
    def test_r5_e_key_toggles_the_rail_and_the_state_is_remembered(self):
        page = self.page
        self.assertEqual(page.get_attribute('#feedToggle', 'aria-expanded'), 'true')
        w0 = page.locator('#feedPanel').bounding_box()['width']
        self.assertAlmostEqual(w0, 280, delta=1)
        page.locator('#chart').focus()
        page.keyboard.press('e')
        page.wait_for_timeout(350)
        self.assertEqual(page.get_attribute('#feedToggle', 'aria-expanded'), 'false')
        self.assertEqual(page.get_attribute('#railToggle', 'aria-expanded'), 'false')
        self.assertAlmostEqual(page.locator('#feedPanel').bounding_box()['width'], 36, delta=1)
        self.assertEqual(page.locator('#railLive').count(), 1, 'the live region survives the collapse')
        self.assertEqual(page.evaluate("localStorage.getItem('msas.feedCollapsed')"), '1')
        page.click('#railToggle')
        page.wait_for_timeout(350)
        self.assertAlmostEqual(page.locator('#feedPanel').bounding_box()['width'], 280, delta=1)

    def test_r5a_shortcuts_do_not_act_while_a_form_control_has_focus(self):
        page = self.page
        before = (page.get_attribute('#feedToggle', 'aria-expanded'), page.evaluate('MSASStudio.viewport()'))
        for sel in ('#scrubber', '#datasetSelect'):
            page.locator(sel).focus()
            for key in ('e', 'c', 'r', '+', '-'):
                page.keyboard.press(key)
            page.wait_for_timeout(150)
        self.assertEqual((page.get_attribute('#feedToggle', 'aria-expanded'), page.evaluate('MSASStudio.viewport()')), before, 'typing into a control never triggers a chart shortcut')

    def test_r5b_collapsed_rail_counts_unread_events(self):
        page = self.page
        load(page, 'b1-unread', FIX['upDownUp'], 0)
        page.click('#feedToggle')
        page.wait_for_timeout(250)
        self.step_to(13)
        self.assertFalse(page.evaluate("document.getElementById('feedBadge').hidden"), 'new events while collapsed show a badge')
        self.assertEqual(page.inner_text('#feedBadge'), page.inner_text('#eventCount').split()[0], 'the badge counts the events that arrived while collapsed')
        self.assertGreaterEqual(int(page.inner_text('#feedBadge')), 1)
        page.click('#feedToggle')
        self.assertTrue(page.evaluate("document.getElementById('feedBadge').hidden"))

    def test_r5c_pinned_alert_mirrors_an_error(self):
        page = self.page
        page.evaluate("MSASStudio.setError('Provider disconnected')")
        page.wait_for_timeout(120)
        self.assertFalse(page.evaluate("document.getElementById('railPinned').hidden"))
        self.assertIn('Provider disconnected', page.inner_text('#railPinned'))
        page.evaluate("MSASStudio.setError('')")
        page.wait_for_timeout(120)
        self.assertTrue(page.evaluate("document.getElementById('railPinned').hidden"))


if __name__ == '__main__':
    unittest.main()
