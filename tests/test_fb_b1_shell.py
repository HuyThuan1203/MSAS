"""Feedback B1 / "Slate Atelier" shell in the REAL page: T37 parity, T38 layout, T39 tokens and accessibility, 1280x720 live header.

Real Chromium, real server (replay) and the in-process fake-exchange gateway (live) of tests/test_v71_ui_live.py.

T37  every item of the parity inventory (95 kept; only the Structure toggle and the swings setting are removed) is present and, where it is a
     control, reachable and not dead; the removed ones are gone; S+/C/B toggles are the ONE Major reversal layer (documented deviation).
T38  four viewports x DPR 1 and 2 (1280x720, 1440x900, 1920x1080, 768x600): no horizontal scroll, one-row top bar and overlay strip, canvas
     >= 360 px, no overlapping controls (bounding boxes), the rail is a column or a bottom sheet, plot share measured and bounded. Screenshots
     go to $MSAS_B1_RECEIPTS (default: qa-artifacts/fb-b1, which is git-ignored; nothing is tracked).
T39  exact chart tokens (solid #c6d2df, no grid, up white, down #66bb6a at 90%), visible focus ring on every control, status = icon + text.
Run: python -m unittest tests.test_fb_b1_shell
"""
from __future__ import annotations

import json
import os
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests')]
import fb_u1_support as U  # noqa: E402

H = U.H
PW = BROWSER = SERVER = None
RECEIPTS = None
METRICS = {}


def setUpModule():
    global PW, BROWSER, SERVER, RECEIPTS
    PW, BROWSER = H.require_browser()
    SERVER = H.Server().__enter__()
    env = os.environ.get('MSAS_B1_RECEIPTS')
    cand = Path(env) if env else ROOT / 'qa-artifacts' / 'fb-b1'   # qa-artifacts/ is git-ignored
    cand.mkdir(parents=True, exist_ok=True)
    RECEIPTS = cand


def tearDownModule():
    if RECEIPTS and METRICS:
        (RECEIPTS / 'b1_layout_metrics.json').write_text(json.dumps(METRICS, indent=1), encoding='utf8')
    SERVER.__exit__(None, None, None)
    BROWSER.close()
    PW.stop()


BOXES = """(sels)=>{const out={};for(const [k,s] of Object.entries(sels)){const e=document.querySelector(s);if(!e){out[k]=null;continue;}
 const r=e.getBoundingClientRect(),cs=getComputedStyle(e);out[k]=cs.display==='none'||cs.visibility==='hidden'||(r.width===0&&r.height===0)?null:{x:r.x,y:r.y,w:r.width,h:r.height};}
 out.hscroll=document.documentElement.scrollWidth>innerWidth;out.vscroll=document.documentElement.scrollHeight>innerHeight;return out;}"""
SELS = {'top': '#topbar', 'over': '#overlaybar', 'info': '.infobar', 'canvas': '#chart', 'dock': '#replayDock', 'rail': '#feedPanel'}
OVERLAP = """(roots)=>{const items=[];for(const sel of roots){const root=document.querySelector(sel);if(!root)continue;
 const kids=[...root.children];for(const k of kids){const cs=getComputedStyle(k);if(cs.display==='none'||cs.position==='absolute')continue;
  const subs=k.classList.contains('live-slot')||k.classList.contains('topbar-group')||k.classList.contains('status-group')||k.classList.contains('chart-tools')||k.classList.contains('layers')?[...k.children]:[k];
  for(const s of subs){const c=getComputedStyle(s);if(c.display==='none'||c.position==='absolute')continue;const r=s.getBoundingClientRect();if(r.width>0&&r.height>0)items.push({n:(s.id||s.className||s.tagName).toString().slice(0,30),x:r.x,y:r.y,r:r.right,b:r.bottom});}}}
 const bad=[];for(let i=0;i<items.length;i++)for(let j=i+1;j<items.length;j++){const a=items[i],b=items[j];
  if(a.x<b.r-1&&b.x<a.r-1&&a.y<b.b-1&&b.y<a.b-1)bad.push(a.n+' x '+b.n);}
 return {bad,count:items.length,maxRight:Math.max(...items.map(i=>i.r))};}"""


def open_shell(w, h, dpr=1, prefs=None):
    storage = "localStorage.setItem('msas.prefs.v1',JSON.stringify(%s))" % (prefs or '{v:3,layers:{reversal:true,mhml:true,priceLabels:true}}')
    ctx, page = U.open_page(BROWSER, SERVER.base, w, h, dpr, init=[U.TRACE], storage=storage)
    return ctx, page


def shot(page, name):
    if RECEIPTS:
        page.screenshot(path=str(RECEIPTS / (name + '.png')))


class TestLayout(unittest.TestCase):
    CASES = [(1280, 720), (1440, 900), (1920, 1080), (768, 600)]

    def test_t38_viewports_and_dpr(self):
        for dpr in (1, 2):
            for w, h in self.CASES:
                with self.subTest(viewport=f'{w}x{h}@{dpr}'):
                    ctx, page = open_shell(w, h, dpr)
                    try:
                        b = page.evaluate(BOXES, SELS)
                        self.assertFalse(b['hscroll'], 'no horizontal scroll')
                        self.assertFalse(b['vscroll'], 'the shell fits the viewport')
                        self.assertAlmostEqual(b['top']['h'], 48, delta=1)
                        self.assertLessEqual(b['over']['h'], 44, 'overlay strip stays one row')
                        self.assertGreaterEqual(b['canvas']['h'], 360, 'canvas budget')
                        self.assertAlmostEqual(b['canvas']['w'] + (b['rail']['w'] if w > 840 else 0), w, delta=2)
                        if w > 840:
                            self.assertAlmostEqual(b['rail']['w'], {1280: 256, 1440: 280, 1920: 304}[w], delta=1, msg='rail width by breakpoint')
                            self.assertLessEqual(b['rail']['x'] + b['rail']['w'], w + 1)
                        else:
                            self.assertAlmostEqual(b['rail']['w'], w, delta=1, msg='bottom sheet spans the width')
                            self.assertAlmostEqual(b['rail']['h'], 36, delta=1, msg='sheet starts collapsed on a narrow screen')
                            self.assertEqual(page.get_attribute('#feedToggle', 'aria-expanded'), 'false')
                            self.assertTrue(page.is_visible('#layersMenu'), 'layers become a popover button')
                        ov = page.evaluate(OVERLAP, ['#topbar', '#overlaybar'])
                        self.assertEqual(ov['bad'], [], 'controls overlap: %r' % ov['bad'])
                        self.assertLessEqual(ov['maxRight'], w + 1, 'no control pushed past the right edge')
                        share = round(b['canvas']['h'] / h, 4)
                        METRICS[f'{w}x{h}@{dpr}'] = {'plot_share_height': share, 'canvas': [round(b['canvas']['w']), round(b['canvas']['h'])],
                                                     'topbar_h': b['top']['h'], 'overlay_h': b['over']['h'], 'info_h': b['info']['h'],
                                                     'dock_h': b['dock']['h'] if b['dock'] else 0, 'rail': [round(b['rail']['w']), round(b['rail']['h'])]}
                        self.assertGreaterEqual(share, {1280: .74, 1440: .79, 1920: .81, 768: .64}[w], f'plot share {share}')
                        shot(page, f'shell_{w}x{h}_dpr{dpr}')
                        self.assertEqual(page.errs, [])
                    finally:
                        ctx.close()

    def test_t38_text_scale_and_vi_do_not_truncate_or_wrap_the_chrome(self):
        """EN/VI and +25 % text: nothing overflows or overlaps; one row at 1280, at most two rows on a 768 px screen."""
        for lang in ('en', 'vi'):
            for w, h in ((1280, 720), (768, 600)):
                with self.subTest(lang=lang, viewport=f'{w}x{h}'):
                    ctx, page = open_shell(w, h)
                    try:
                        if lang == 'vi':
                            page.select_option('#languageSelect', 'vi')
                        page.add_style_tag(content='html{font-size:125%}#topbar,#overlaybar{font-size:125%}')
                        page.wait_for_timeout(200)
                        b = page.evaluate(BOXES, SELS)
                        self.assertFalse(b['hscroll'], 'no horizontal scroll at +25 % text')
                        # one row at 1280; on a 768 px screen +25 % text may wrap the bar to two rows (never truncate, never overlap)
                        self.assertLessEqual(b['top']['h'], 52 if w >= 1280 else 80)
                        ov = page.evaluate(OVERLAP, ['#topbar', '#overlaybar'])
                        self.assertEqual(ov['bad'], [])
                        self.assertLessEqual(ov['maxRight'], w + 1)
                        clipped = page.evaluate("""()=>[...document.querySelectorAll('#topbar button,#overlaybar button,.segmented button')].filter(e=>{const c=getComputedStyle(e);
                            return c.display!=='none'&&e.scrollWidth>e.clientWidth+1&&c.overflow!=='visible';}).map(e=>e.id||e.textContent.trim())""")
                        self.assertEqual(clipped, [], 'a control clips its own label')
                    finally:
                        ctx.close()

    def test_t38_help_does_not_dim_the_chart(self):
        ctx, page = open_shell(1440, 900)
        try:
            page.click('#helpData')
            page.wait_for_timeout(250)
            page.wait_for_selector('#helpDrawer:not([hidden])')
            self.assertTrue(page.evaluate("MSASHelp.isOpen()"), 'Help opens (drawer, not the old static dialog)')
            # the chart canvas keeps its solid background: sample a pixel that is not covered by a dialog
            has = page.evaluate("getComputedStyle(document.getElementById('chartBox')).filter+'|'+getComputedStyle(document.getElementById('chartBox')).opacity")
            self.assertEqual(has, 'none|1', 'Help must not dim or filter the chart')
        finally:
            ctx.close()


class TestLiveHeader(unittest.TestCase):
    """The 1280x720 live header used to wrap to three rows (overlay strip + provider controls + tools)."""

    def test_live_strip_is_one_row_at_1280x720(self):
        from test_v71_ui_live import Live, open_live
        live = Live(60)
        self.addCleanup(live.stop)
        for w, h in ((1280, 720), (1440, 900), (1920, 1080)):
            with self.subTest(viewport=f'{w}x{h}'):
                ctx, page = open_live(BROWSER, live.base, w, h)
                try:
                    # a loaded machine can answer before the first layout settles (seen once: 685 px): wait for it, do not race it
                    page.wait_for_function("document.getElementById('topbar').getBoundingClientRect().height<=60", timeout=10000)
                    b = page.evaluate(BOXES, SELS)
                    self.assertFalse(b['hscroll'])
                    self.assertAlmostEqual(b['top']['h'], 48, delta=1)
                    self.assertLessEqual(b['over']['h'], 44, 'live source controls share the overlay strip row')
                    self.assertGreaterEqual(b['canvas']['h'], 360)
                    self.assertIsNone(b['dock'], 'no replay dock while following the live head')
                    ov = page.evaluate(OVERLAP, ['#topbar', '#overlaybar'])
                    self.assertEqual(ov['bad'], [], ov['bad'])
                    self.assertLessEqual(ov['maxRight'], w + 1)
                    for sel in ('#liveProvider', '#liveSymbol', '#liveTimeframe', '#liveOpen', '#liveStatus', '#modeLive', '#modeReplay'):
                        self.assertTrue(page.is_visible(sel), sel)
                    self.assertEqual(page.get_attribute('#modeLive', 'aria-pressed'), 'true')
                    METRICS[f'live_{w}x{h}'] = {'plot_share_height': round(b['canvas']['h'] / h, 4), 'overlay_h': b['over']['h'], 'top_h': b['top']['h']}
                    shot(page, f'shell_live_{w}x{h}')
                    self.assertEqual(page.errs, [])
                finally:
                    ctx.close()

    def test_mode_control_maps_onto_live_and_replay(self):
        from test_v71_ui_live import Live, open_live
        live = Live(60)
        self.addCleanup(live.stop)
        ctx, page = open_live(BROWSER, live.base, 1440, 900)
        try:
            self.assertEqual(page.get_attribute('#modeLive', 'aria-pressed'), 'true')
            page.click('#modeReplay')
            page.wait_for_function("MSASStudio.viewport().current<MSASStudio.viewport().head")
            self.assertEqual(page.get_attribute('#modeReplay', 'aria-pressed'), 'true')
            self.assertTrue(page.is_visible('#replayDock'), 'the replay dock exists only while replaying')
            page.click('#modeLive')
            page.wait_for_function("MSASStudio.viewport().current===MSASStudio.viewport().head")
            self.assertEqual(page.get_attribute('#modeLive', 'aria-pressed'), 'true')
            self.assertFalse(page.is_visible('#replayDock'))
        finally:
            ctx.close()


# P-number -> selector. 'v' visible in the default replay page, 'h' present but hidden by design / by default.
PARITY = [
    ('P01', '#datasetSelect', 'v'), ('P08', '#uploadData', 'v'), ('P08', '#csvFile', 'h'), ('P10', '#columnDialog', 'h'), ('P11', '#exportAudit', 'v'),
    ('P12', '#removeData', 'h'), ('P13', '#helpData', 'v'), ('P13', '#helpDialog', 'h'), ('P14', '#openSettings', 'v'), ('P15', '#languageSelect', 'v'),
    ('P16', '#dataDetails', 'v'), ('P17', '#errorbox', 'h'), ('P17', '#importToast', 'h'), ('P18', '#lastClose', 'v'), ('P18', '#lastDelta', 'v'),
    ('P19', '#feedState', 'h'), ('P20', '#openVal', 'v'), ('P20', '#highVal', 'v'), ('P20', '#lowVal', 'v'), ('P20', '#closeVal', 'v'),
    ('P21', '#toggleInside', 'v'), ('P22-24', '#toggleReversal', 'v'), ('P25', '#toggleRaw', 'v'),
    ('P42', '#majorStrip', 'v'), ('P43', '#internalStrip', 'h'), ('P44', '#structureSnapshot', 'h'),
    ('P53', '#followLive', 'h'), ('P54', '#chartSignal', 'h'), ('P55', '#liveNotice', 'h'), ('P56', '#canvasTimeframe', 'v'),
    ('P68', '#drawTools', 'h'),
    ('P76', '#restart', 'v'), ('P77', '#prev', 'v'), ('P78', '#play', 'v'), ('P79', '#next', 'v'), ('P80', '#speed', 'v'),
    ('P81', '#progressCount', 'v'), ('P81', '#timeLabel', 'v'), ('P82', '#scrubber', 'v'), ('P82', '#firstTime', 'v'), ('P82', '#lastTime', 'v'),
    ('P83', '#feedToggle', 'v'), ('P83', '#feedBadge', 'h'), ('P84', '#modeBadge', 'v'), ('P85', '#livePulse', 'v'), ('P86', '#feedTime', 'v'),
    ('P87', '#hero', 'v'), ('P87', '#heroCategory', 'v'), ('P87', '#heroTitle', 'v'), ('P87', '#heroDetail', 'v'), ('P87', '#heroMeta', 'v'),
    ('P88', '#eventCount', 'v'), ('P89', '#events', 'v'),
    ('B1', '#modeSwitch', 'v'), ('B1', '#modeLive', 'v'), ('B1', '#modeReplay', 'v'), ('B1', '#railToggle', 'v'), ('B1', '#toolCrosshair', 'v'),
    ('B1', '#toolPan', 'v'), ('B1', '#zoomIn', 'v'), ('B1', '#zoomOut', 'v'), ('B1', '#autoScale', 'v'), ('B1', '#goLive', 'v'),
    ('B1', '#auditSection', 'v'), ('B1', '#railLive', 'h'), ('B1', '#railPinned', 'h'), ('B1', '#replayDock', 'v'),
]
REMOVED = ['#toggleStructure', '#toggleS', '#toggleC', '#toggleB']
DRAW = ['cursor', 'trend', 'ray', 'hline', 'vline', 'rect', 'fib', 'measure', 'text']


class TestParity(unittest.TestCase):
    def setUp(self):
        self.ctx, self.page = open_shell(1440, 900)
        self.addCleanup(self.ctx.close)

    def tearDown(self):
        self.assertEqual(self.page.errs, [], 'console / page errors')

    def test_t37_inventory_present_and_removed_items_gone(self):
        page = self.page
        for p, sel, kind in PARITY:
            self.assertEqual(page.locator(sel).count(), 1, f'{p} {sel} missing')
            vis = page.is_visible(sel)
            if kind == 'v':
                self.assertTrue(vis, f'{p} {sel} should be visible')
        for sel in REMOVED:
            self.assertEqual(page.locator(sel).count(), 0, f'{sel} was removed from the design')
        # settings keep every other group; the swings preference is the only removed row
        page.click('#openSettings')
        page.wait_for_selector('dialog[open]')
        ids = page.evaluate("[...document.querySelectorAll('dialog[open] input[type=checkbox],dialog[open] select,dialog[open] button')].map(e=>e.id).filter(Boolean)")
        for want in ('prefFeed', 'prefLang', 'settingsReset', 'settingsClose'):
            self.assertIn(want, ids, f'settings control {want}')
        self.assertNotIn('pref_swings', ids)
        self.assertNotIn('prefSwings', ids)

    def test_t37_drawing_toolbar_keeps_nine_tools_and_its_actions(self):
        page = self.page
        page.click('#openSettings')
        page.wait_for_selector('dialog[open]')
        page.click('#preset_full')
        page.keyboard.press('Escape')
        page.wait_for_timeout(200)
        self.assertTrue(page.is_visible('#drawTools'))
        tools = page.evaluate("[...document.querySelectorAll('#drawTools [data-tool]')].map(b=>b.dataset.tool)")
        self.assertEqual(sorted(tools), sorted(DRAW))
        for i in ('drawMagnet', 'drawColor', 'drawHide', 'drawClear'):
            self.assertEqual(page.locator('#' + i).count(), 1, i)
        # Pan leaves any drawing tool (a button of the new strip over the existing tool state)
        page.click('#drawTools [data-tool=trend]')
        self.assertTrue(page.evaluate("document.body.classList.contains('drawing-active')"))
        page.click('#toolPan')
        self.assertFalse(page.evaluate("document.body.classList.contains('drawing-active')"))
        self.assertEqual(page.get_attribute('#toolPan', 'aria-pressed'), 'true')

    def test_t37_every_new_control_has_a_name_and_is_wired(self):
        page = self.page
        names = page.evaluate("""()=>[...document.querySelectorAll('#topbar button,#topbar select,#overlaybar button,#overlaybar select,#replayDock button,#replayDock select,#feedPanel button')]
            .filter(e=>getComputedStyle(e).display!=='none').map(e=>({id:e.id||e.className,name:(e.getAttribute('aria-label')||e.title||e.innerText||(e.labels&&e.labels[0]&&e.labels[0].innerText)||'').trim()}))""")
        self.assertGreater(len(names), 20)
        self.assertEqual([n['id'] for n in names if not n['name']], [], 'every control has an accessible name')
        src = ''.join((ROOT / 'static' / f).read_text(encoding='utf8') for f in ('studio.js', 'settings.js', 'live_controller.js', 'drawings.js', 'help.js', 'layout.js') if (ROOT / 'static' / f).exists())
        dead = [i for i in re.findall(r'<button[^>]*\bid="(\w+)"', (ROOT / 'static' / 'index.html').read_text(encoding='utf8'))
                if f"'{i}'" not in src and f'"{i}"' not in src and '#' + i not in src]
        self.assertEqual(dead, [], 'a button in index.html that no script references is a dead control')

    def test_t37_each_new_tool_does_its_job(self):
        page = self.page
        v0 = page.evaluate('MSASStudio.viewport()')
        page.click('#zoomIn')
        page.wait_for_timeout(200)
        v1 = page.evaluate('MSASStudio.viewport()')
        self.assertLess(v1['count'], v0['count'], 'zoom in shows fewer bars')
        page.click('#zoomOut')
        page.click('#zoomOut')
        page.wait_for_timeout(200)
        self.assertGreater(page.evaluate('MSASStudio.viewport()')['count'], v1['count'])
        # crosshair: C and the button hide the hover tooltip and the dashed crosshair
        self.assertEqual(page.get_attribute('#toolCrosshair', 'aria-pressed'), 'true')
        box = page.locator('#chart').bounding_box()
        page.mouse.move(box['x'] + 300, box['y'] + 200)
        page.wait_for_timeout(120)
        self.assertTrue(page.is_visible('#tooltip'))
        page.click('#toolCrosshair')
        page.mouse.move(box['x'] + 310, box['y'] + 210)
        page.wait_for_timeout(120)
        self.assertEqual(page.get_attribute('#toolCrosshair', 'aria-pressed'), 'false')
        self.assertFalse(page.is_visible('#tooltip'))
        page.click('#toolCrosshair')
        # Auto Scale and Go to Latest act on the view, never on the replay cursor
        cur = page.evaluate('MSASStudio.viewport().current')
        page.mouse.move(box['x'] + 300, box['y'] + 200)
        page.mouse.down()
        page.mouse.move(box['x'] + 160, box['y'] + 260, steps=8)
        page.mouse.up()
        page.wait_for_timeout(150)
        self.assertTrue(page.evaluate('MSASStudio.viewport().yManual'), 'a drag switches to a manual range')
        self.assertEqual(page.get_attribute('#autoScale', 'aria-pressed'), 'false')
        page.click('#autoScale')
        page.wait_for_timeout(150)
        self.assertFalse(page.evaluate('MSASStudio.viewport().yManual'))
        self.assertEqual(page.get_attribute('#autoScale', 'aria-pressed'), 'true')
        page.click('#goLive')
        page.wait_for_timeout(150)
        self.assertEqual(page.evaluate('MSASStudio.viewport().current'), cur, 'Go to Latest never moves the replay cursor')
        self.assertTrue(page.evaluate('MSASStudio.viewport().viewRight===null'))

    def test_t37_mode_control_offline_is_replay_and_live_is_unavailable(self):
        page = self.page
        self.assertEqual(page.get_attribute('#modeReplay', 'aria-pressed'), 'true')
        self.assertEqual(page.get_attribute('#modeLive', 'aria-pressed'), 'false')
        self.assertTrue(page.is_disabled('#modeLive'), 'no live feed configured: LIVE cannot be selected')
        self.assertEqual(page.inner_text('#modeBadge'), 'OFFLINE REPLAY')
        self.assertEqual(page.locator('#modeSwitch button').count(), 2, 'no Historical mode exists in the product')

    def test_t37_layers_popover_on_a_narrow_screen(self):
        ctx, page = open_shell(768, 600)
        try:
            self.assertFalse(page.is_visible('#toggleReversal'))
            page.click('#layersMenu')
            self.assertTrue(page.is_visible('#toggleReversal'))
            self.assertEqual(page.get_attribute('#layersMenu', 'aria-expanded'), 'true')
            page.click('#toggleReversal')
            self.assertEqual(page.get_attribute('#toggleReversal', 'aria-pressed'), 'false')
            page.keyboard.press('Escape')
            self.assertFalse(page.is_visible('#toggleReversal'))
            page.click('#feedToggle')                                  # the sheet expands
            page.wait_for_timeout(250)
            self.assertGreater(page.locator('#feedPanel').bounding_box()['height'], 150)
            self.assertGreaterEqual(page.locator('#chart').bounding_box()['height'], 240)
        finally:
            ctx.close()


class TestTokensAndAccessibility(unittest.TestCase):
    def setUp(self):
        self.ctx, self.page = open_shell(1440, 900)
        self.addCleanup(self.ctx.close)

    def test_t39_chart_tokens_are_untouched_by_the_shell(self):
        page = self.page
        U.goto_index(page, 30)
        bg = page.evaluate("getComputedStyle(document.getElementById('chartBox')).backgroundColor")
        self.assertEqual(bg, 'rgb(198, 210, 223)', 'solid #c6d2df canvas')
        px = page.evaluate("""()=>{const c=document.getElementById('chart'),x=c.getContext('2d'),w=c.width,h=c.height;const d=x.getImageData(0,0,w,h).data;
            const cnt={};for(let i=0;i<d.length;i+=4*7){const k=d[i]+','+d[i+1]+','+d[i+2];cnt[k]=(cnt[k]||0)+1;}return cnt;}""")
        self.assertIn('198,210,223', px)
        self.assertIn('255,255,255', px, 'up candle body is opaque white')
        self.assertTrue(any(abs(int(k.split(',')[0]) - 112) <= 2 and abs(int(k.split(',')[1]) - 189) <= 2 for k in px), 'down body #66bb6a at 90 %')
        # no grid, looked for inside the plot (Feedback 6 left no empty margin): the gap between the first two candles holds nothing
        # but the dotted last price, and the rows above every candle hold nothing at all
        gap, above = page.evaluate("""()=>{const v=MSASStudio.viewport(),x=document.getElementById('chart').getContext('2d'),bg='198,210,223';
            const other=(a,b,w,h)=>{const d=x.getImageData(Math.round(a),Math.round(b),w,h).data,o=[];for(let i=0;i<d.length;i+=4)if(d[i]+','+d[i+1]+','+d[i+2]!==bg)o.push(i/4);return o;};
            return [other(v.left+v.step,v.top,1,Math.round(v.bottom-v.top)),other(v.left,v.top+8,Math.round(v.step*20),1)];}""")
        self.assertLessEqual(max(gap, default=0) - min(gap, default=0), 2, f'one line at most, so no horizontal grid ({gap})')
        self.assertEqual(above, [], 'no vertical grid lines')

    def test_t39_every_control_shows_a_focus_ring(self):
        page = self.page
        page.locator('#datasetSelect').focus()
        seen = 0
        for _ in range(28):
            page.keyboard.press('Tab')
            info = page.evaluate("""()=>{const e=document.activeElement;if(!e||e===document.body)return null;const c=getComputedStyle(e);
                return {id:e.id||e.className||e.tagName,style:c.outlineStyle,w:parseFloat(c.outlineWidth)||0,color:c.outlineColor,shown:e.getBoundingClientRect().width>0};}""")
            if not info or not info['shown']:
                continue
            seen += 1
            self.assertNotEqual(info['style'], 'none', f"{info['id']}: focus ring missing")
            self.assertGreaterEqual(info['w'], 2, f"{info['id']}: focus ring too thin")
        self.assertGreater(seen, 12, 'the tab order reaches the shell controls')

    def test_t39_status_is_icon_plus_text_never_colour_alone(self):
        page = self.page
        for status in ('live', 'offline', 'error', 'reconnecting', 'stale', 'gap'):
            page.evaluate("s=>MSASStudio.setLiveStatus({status:s,detail:'x',freshness_ms:1000,continuity:'continuous',transport:'ws'})", status)
            page.wait_for_timeout(200)
            if page.evaluate("document.getElementById('feedState').hidden"):
                continue
            info = page.evaluate("""()=>{const f=document.getElementById('feedState');const icons=[...f.querySelectorAll('svg')].filter(s=>getComputedStyle(s).display!=='none');
                return {text:f.querySelector('b').textContent.trim(),icons:icons.length,status:f.dataset.status};}""")
            self.assertTrue(info['text'], f'{status}: the state is said in words')
            self.assertEqual(info['icons'], 1, f'{status}: exactly one state icon is shown ({info})')
        # modes and trends are words as well as fills
        self.assertTrue(page.inner_text('#modeReplay').strip())
        self.assertTrue(page.inner_text('#majorDirection').strip())


if __name__ == '__main__':
    unittest.main()
