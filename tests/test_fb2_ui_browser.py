"""Feedback 2 (slides 4-5) in the REAL page: real Chromium, real server, the canvas ops of #chart recorded as they are drawn.

FVG display eligibility (static/fvg_projection.js, policy feedback2_candidate_v1 - PROPOSED, not owner-approved), judged by an INDEPENDENT
Python oracle that re-derives the rule from the raw ledger (never from the module under test), on the four approved samples:
F1  at every prefix the set of projected zones == the oracle; raw FVGs exist but only eligible ones are drawn (the slide 5 symptom);
F2  each drawn rectangle sits exactly at the data-to-pixel box of its zone; no weak zone and no 'FVG-' label is ever drawn;
F3  pan / zoom never change the eligible set; the layer toggles only hide;
F4  the in-app notice fires once, on the +1 step that makes a zone eligible; a seek, a rewind + replay or a context switch is silent;
F5  the panel / notice carry the real numbers in EN and VI; the hero never repeats a raw (weak) FVG sentence while the audit keeps it;
F6  the JSON export carries the raw ledger AND every decision; B / C events are audit-only and listed as rejected.
Run: python -m unittest tests.test_fb2_ui_browser   (skips when Playwright/Chromium are missing)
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
DATASETS = [('btcusd-sample', 40), ('xauusd-sample', 40), ('btcusd-20250618', 48), ('xauusd-20250618', 48)]
# Feedback 3: these expectations pin the V7.1 Major selection (hand-built fixtures / owner-approved values), so the page runs with the MSS pullback
# filter OPEN (0-200 %) via its stored setting; the default 20-40 % is covered by tests/test_fb3_ui*.py. Expected values are unchanged.
OPEN_FILTER = "localStorage.setItem('msas.structure.v1',JSON.stringify({v:1,minPct:0,maxPct:200}))"
PREFS = "localStorage.setItem('msas.prefs.v1',JSON.stringify({v:3,layers:{reversal:true,mhml:true,priceLabels:true,fvg:true,fvgZones:true}}));localStorage.setItem('msas.feedCollapsed','0');" + OPEN_FILTER
WATCH = """
window.__live=[];
document.addEventListener('DOMContentLoaded',()=>{new MutationObserver(()=>window.__live.push(document.getElementById('railLive').textContent)).observe(document.getElementById('railLive'),{childList:true,characterData:true,subtree:true});});
"""
MIN_GAP_RANGE2 = 0.1


def setUpModule():
    global PW, BROWSER, SERVER
    PW, BROWSER = H.require_browser()
    SERVER = H.Server().__enter__()


def tearDownModule():
    SERVER.__exit__(None, None, None)
    BROWSER.close()
    PW.stop()


def oracle(adv, candles, cursor):
    """Independent re-derivation of the display rule from the RAW ledger and the prefix's Major state."""
    ext = adv['external']
    mh, ml = ext.get('majorHigh'), ext.get('majorLow')
    if ext['trend'] not in ('up', 'down') or not mh or not ml:
        return []
    start, end = (ml, mh) if ext['trend'] == 'up' else (mh, ml)
    if not start['index'] < end['index']:
        return []
    out = []
    for f in adv['fvgs']:
        if f['at'] > cursor or f['strength'] != 'strong' or f['direction'] != ext['trend']:
            continue
        if not (f['at'] - 2 >= start['index'] and f['at'] <= end['index']):
            continue
        lo, hi = min(f['top'], f['bottom']), max(f['top'], f['bottom'])
        band_noise = 8 * 2**-52 * max(map(abs, (lo, hi, ml['price'], mh['price'])))
        if lo < ml['price'] - band_noise or hi > mh['price'] + band_noise:
            continue
        c2 = candles[f['at'] - 1]
        r2 = c2['high'] - c2['low']
        if r2 <= 0:
            continue
        noise = min(8 * 2**-52 * max(abs(lo), abs(hi)), 1e-5 * r2)
        if hi - lo + noise < MIN_GAP_RANGE2 * r2:
            continue
        out.append((f['at'], f['direction']))
    return sorted(out)


def y_of(v, price):
    return v['top'] + (v['max'] - price) / (v['max'] - v['min']) * v['innerH']


def x_of(v, i):
    return v['left'] + (i - v['first'] + .5) * v['step']


class Base(unittest.TestCase):
    def setUp(self):
        self.ctx, self.page = U.open_page(BROWSER, SERVER.base, 1440, 900, 1, init=[U.TRACE, WATCH], storage=PREFS)
        self.addCleanup(self.ctx.close)

    def tearDown(self):
        self.assertEqual(self.page.errs, [], 'console / page errors')

    def use(self, dataset):
        self.page.select_option('#datasetSelect', dataset)
        self.page.wait_for_function('d=>MSASStudio.datasetId()===d', arg=dataset)
        self.page.wait_for_timeout(150)

    def state(self):
        return self.page.evaluate('MSASStudio.snapshot()'), self.page.evaluate('MSASStudio.fvg()')

    def step_to(self, target):
        while self.page.evaluate('MSASStudio.snapshot().current') < target:
            self.page.click('#next')
            self.page.wait_for_timeout(40)
        self.page.wait_for_timeout(120)


class TestEligibility(Base):
    def test_f1_f2_every_prefix_matches_the_independent_oracle_and_only_eligible_zones_are_drawn(self):
        page = self.page
        total = {'prefixes': 0, 'raw_seen': 0, 'visible_prefixes': 0, 'zones': set()}
        for dataset, n in DATASETS:
            self.use(dataset)
            for t in range(n):
                U.goto_index(page, t)
                snap, fvg = self.state()
                adv = snap['analysis']['advanced']
                want = oracle(adv, snap['candles'], t)
                got = sorted((z['at'], z['direction']) for z in fvg['projection']['visible'])
                self.assertEqual(got, want, f'{dataset} @{t}: projected zones == independent oracle')
                texts = [o[1] for o in page.evaluate('window.__ops') if o[0] == 'text' and o[1].startswith('FVG')]
                self.assertNotIn('FVG−', texts, f'{dataset} @{t}: a weak / minus FVG label is never drawn')
                v = U.vp(page)
                drawn = fvg['drawn']
                inview = [z for z in fvg['projection']['visible'] if z['at'] >= v['first']]
                self.assertEqual(len(drawn), len(inview), f'{dataset} @{t}: one rectangle per eligible zone in view')
                self.assertEqual(texts, ['FVG+'] * len(drawn), f'{dataset} @{t}: one FVG+ label per drawn zone')
                for d in drawn:
                    z = next(z for z in fvg['projection']['visible'] if z['id'] == d['id'])
                    top, bottom = max(z['top'], z['bottom']), min(z['top'], z['bottom'])
                    self.assertAlmostEqual(d['y1'], y_of(v, top), places=6, msg=f'{dataset} @{t}: zone top = data-to-pixel y')
                    self.assertAlmostEqual(d['y2'], y_of(v, bottom), places=6, msg=f'{dataset} @{t}: zone bottom = data-to-pixel y')
                    self.assertAlmostEqual(d['x1'], max(v['left'], x_of(v, z['at'] - 2) - v['step'] * .45), places=6)
                total['prefixes'] += 1
                total['raw_seen'] += 1 if adv['fvgs'] else 0
                total['visible_prefixes'] += 1 if want else 0
                total['zones'] |= {(dataset, a, d) for a, d in want}
        self.assertGreater(total['raw_seen'], total['visible_prefixes'], 'raw FVGs are common, eligible ones rare: the filter really filters')
        self.assertEqual(len(total['zones']), 5, 'the four samples contain exactly five zones that are ever eligible (of 8 strong, 65 raw)')

    def test_f1_raw_fvgs_exist_but_nothing_is_drawn(self):
        page = self.page
        self.use('btcusd-sample')
        U.goto_index(page, 39)
        snap, fvg = self.state()
        self.assertEqual(len(snap['analysis']['advanced']['fvgs']), 16, 'sixteen raw FVGs at the last candle')
        self.assertEqual(fvg['projection']['visible'], [])
        self.assertEqual(fvg['drawn'], [])
        self.assertEqual([o for o in page.evaluate('window.__ops') if o[0] == 'text' and o[1].startswith('FVG')], [])
        c = fvg['projection']['counts']
        self.assertEqual((c['raw'], c['visible'], c['hidden']), (16, 0, 16))
        self.assertEqual(c['OUTSIDE_MAJOR_LEG'] + c['WEAK'], 16, 'every hidden FVG carries a reason')

    def test_f3_pan_zoom_and_layer_toggles_never_change_eligibility(self):
        page = self.page
        self.use('btcusd-sample')
        U.goto_index(page, 31)
        ids = lambda: sorted(z['id'] for z in page.evaluate('MSASStudio.fvg()')['projection']['visible'])
        base = ids()
        self.assertEqual(len(base), 1)
        U.zoom(page, -3)
        self.assertEqual(ids(), base, 'zoom in')
        U.zoom(page, 6)
        self.assertEqual(ids(), base, 'zoom out')
        cx, cy = U.plot_center(page)
        U.drag(page, cx, cy, 160, 0)
        self.assertEqual(ids(), base, 'pan')
        page.evaluate("MSASSettings.set('fvgZones',false)")
        page.wait_for_timeout(150)
        self.assertEqual(ids(), base, 'zones layer off: still eligible, only hidden')
        self.assertEqual(page.evaluate('MSASStudio.fvg()')['drawn'], [])
        page.evaluate("MSASSettings.set('fvgZones',true)")
        page.wait_for_timeout(150)
        self.assertEqual(ids(), base)


class TestNotices(Base):
    def live(self):
        return page_live(self.page)

    def test_f4_notice_once_on_the_step_that_makes_a_zone_eligible(self):
        page = self.page
        self.use('btcusd-sample')                     # zone at 27 becomes eligible at 30 (its Major high is confirmed then)
        U.goto_index(page, 0)
        self.assertEqual(self.live(), [], 'opening announces nothing')
        self.step_to(29)
        self.assertEqual([x for x in self.live() if 'FVG' in x], [], 'not eligible yet: nothing announced at 29')
        self.step_to(30)
        notes = [x for x in self.live() if 'FVG' in x]
        self.assertEqual(len(notes), 1, 'announced once, at 30: %r' % notes)
        self.assertTrue(notes[0].startswith('Strong FVG ↑'), notes[0])
        self.step_to(33)
        self.assertEqual(len([x for x in self.live() if 'FVG' in x]), 1, 'staying eligible does not re-announce')
        # rewind and replay the same candles: silent; a seek straight onto the eligibility close: silent
        U.goto_index(page, 5)
        self.step_to(33)
        self.assertEqual(len([x for x in self.live() if 'FVG' in x]), 1, 'rewind + replay is silent')
        U.goto_index(page, 10)
        U.goto_index(page, 30)
        self.assertEqual(len([x for x in self.live() if 'FVG' in x]), 1, 'a seek never announces')

    def test_f4_another_context_is_independent_and_toggle_off_is_silent(self):
        page = self.page
        self.use('xauusd-sample')                      # zones eligible at 9 and 18
        U.goto_index(page, 0)
        page.evaluate("MSASSettings.set('fvg',false);MSASSettings.set('fvgZones',false)")
        self.step_to(20)
        self.assertEqual([x for x in self.live() if 'FVG' in x], [], 'both FVG layers off: silent')

    def test_f5_numbers_en_and_vi_panel_hero_and_audit(self):
        page = self.page
        self.use('btcusd-sample')
        page.click('#fvgSection > summary')
        U.goto_index(page, 31)
        snap, fvg = self.state()
        z = fvg['projection']['visible'][0]
        m = z['metrics']
        pct = lambda x: '%.2f' % (x * 100)
        row = page.inner_text('#fvgList .audit-row')
        for part in ['Strong FVG ↑', f"gap {m['gap']:,.2f}", f"gap / candle 2 range {pct(m['gapRange2'])}% ≥ 10% (proposed)", f"candle 2 body {m['body2']:,.2f} > candle 3 body {m['body3']:,.2f}",
                     f"candle 3 body {pct(m['body3Ratio'])}% of its range ≥ 60%", f"upper / lower wick {pct(m['upperWick3Ratio'])}% / {pct(m['lowerWick3Ratio'])}%", 'ML → MH']:
            self.assertIn(part, row)
        self.assertNotIn('NaN', row)
        self.assertNotIn('Infinity', row)
        raw = len(snap['analysis']['advanced']['fvgs'])
        self.assertIn(f'Raw {raw} · shown 1 · hidden {raw - 1}', page.inner_text('#fvgList .audit-cap'))
        page.select_option('#languageSelect', 'vi')
        page.wait_for_timeout(200)
        vrow = page.inner_text('#fvgList .audit-row')
        for part in ['FVG mạnh ↑', f"khoảng trống {m['gap']:,.2f}", f"biên độ nến 2 = {pct(m['gapRange2'])}% ≥ 10% (đề xuất)", f"thân nến 3 chiếm {pct(m['body3Ratio'])}%", 'ML → MH']:
            self.assertIn(part, vrow)
        self.assertIn(f'Thô {raw} · hiển thị 1 · ẩn {raw - 1}', page.inner_text('#fvgList .audit-cap'))
        raw_keys = page.evaluate(r"[...document.querySelectorAll('#fvgSection *')].map(e=>e.textContent).filter(s=>/^fvg[A-Z_]/.test(s.trim()))")
        self.assertEqual(raw_keys, [], 'no raw i18n keys')

    def test_f5_hero_never_repeats_a_raw_fvg_sentence_but_the_audit_keeps_it(self):
        page = self.page
        found = 0
        for dataset, n in DATASETS:
            self.use(dataset)
            U.goto_index(page, n - 1)
            snap = page.evaluate('MSASStudio.snapshot()')
            with_fvg = [e for e in snap['analysis']['advanced']['events'] if e['kind'] == 'major_reversal' and (e.get('data') or {}).get('fvg')]
            if not with_fvg:
                continue
            found += 1
            hero = page.inner_text('#hero')
            self.assertNotIn('supports the reversal strength', hero, f'{dataset}: no raw FVG sentence on the primary surface')
            self.assertNotIn('Weak FVG', hero)
            # the raw audit record keeps its FVG support untouched (the audit rows list titles; the full text is in the event / JSON export)
            ev = with_fvg[-1]
            self.assertIn('bổ trợ độ mạnh đảo chiều', ev['detail'], f'{dataset}: the raw event detail is immutable')
            self.assertIn(ev['data']['fvg']['strength'], ('strong', 'weak'))
            page.select_option('#languageSelect', 'vi')
            page.wait_for_timeout(150)
            self.assertNotIn('bổ trợ độ mạnh đảo chiều', page.inner_text('#hero'))
            page.select_option('#languageSelect', 'en')
        self.assertGreater(found, 0, 'at least one sample carries an S+ with FVG support')


def page_live(page):
    return page.evaluate('window.__live')


class TestExport(Base):
    def test_f6_export_has_the_raw_ledger_every_decision_and_the_rejected_reversals(self):
        page = self.page
        self.use('xauusd-20250618')
        U.goto_index(page, 47)
        with page.expect_download() as dl:
            page.click('#exportAudit')
        data = json.loads(Path(dl.value.path()).read_text(encoding='utf-8'))
        snap = page.evaluate('MSASStudio.snapshot()')
        raw = snap['analysis']['advanced']['fvgs']
        self.assertEqual(len(data['fvgs']), len(raw), 'the RAW ledger is exported untouched')
        fp = data['fvg_projection']
        self.assertEqual(len(fp['decisions']), len(raw), 'one decision per raw FVG')
        self.assertEqual(fp['policy']['id'], 'feedback2_candidate_v1')
        self.assertTrue(fp['policy']['provisional'])
        self.assertTrue(all(d['reason'] and d['policyVersion'] == 'feedback2_candidate_v1' for d in fp['decisions']))
        self.assertEqual(sum(fp['counts'][k] for k in fp['counts'] if k not in ('raw', 'visible', 'hidden')), fp['counts']['hidden'])
        rp = data['reversal_projection']
        self.assertEqual(rp['policy'], 'fb2-major-slot-v1')
        self.assertEqual(rp['activeId'], 'major_reversal:37:7')
        rejected = {r['id']: r['reason'] for r in rp['rejected']}
        self.assertEqual(rejected.get('cisd:38:8'), 'EARLY_DELIVERY_AUDIT_ONLY', 'the B after the S+ is audit-only, not active')
        self.assertEqual(rejected.get('cisd:42:10'), 'EARLY_DELIVERY_AUDIT_ONLY')
        self.assertEqual(rejected.get('mss_weak:36:6'), 'WICK_ATTEMPT_AUDIT_ONLY')
        kinds = [e['kind'] for e in data['events']]
        self.assertIn('cisd', kinds, 'the raw audit still contains every B')
        self.assertIn('mss_weak', kinds)


if __name__ == '__main__':
    unittest.main()
