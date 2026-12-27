"""Lane B2 / HELP-01 + HELP-02 (acceptance T30-T36) in real Chromium with real clicks and keys.

  T30  Help -> choose a topic: only that article is in the DOM, the directory is gone, no all-expanded list
  T31  Back -> another topic -> Close / Esc / contextual link; directory + scroll restored; focus returns to the Help button;
       chart / replay cursor / viewport / manual Y / dataset / language identical before and after
  T32  Tab / Shift+Tab / Enter / Esc / Alt+Left, 768x600 sheet and 1280x720: buttons reachable and never clipped, internal scroll,
       no horizontal overflow for any topic in EN and VI
  T33  EN <-> VI on the directory and on an article keeps the selection and scroll; the replay keeps running and a live series keeps
       advancing underneath without a viewport reset
  T35  every diagram: annotation y == data-to-pixel mapping of the annotated price, real canvas pixels agree (tokens, wick/level rows),
       labels do not overlap candles, the numbers equal the catalog values; DPR 1 and 2
  T36  EN vs VI structural parity, no empty text, the FVG experimental notice, no unimplemented feature advertised
  plus: the drawer has no scrim (chart pixels outside the drawer are identical, the chart stays clickable).
Screenshots go to $MSAS_B2_RECEIPTS, default qa-artifacts/fb-b2/ (git-ignored).
Run: python -m unittest tests.test_fb_b2_help   (skips when Playwright/Chromium are missing)
"""
import json
import os
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests')]
import fb_u1_support as U  # noqa: E402
import test_v71_ui_live as L  # noqa: E402

H = U.H
SHOTS = Path(os.environ['MSAS_B2_RECEIPTS']) if os.environ.get('MSAS_B2_RECEIPTS') else ROOT / 'qa-artifacts' / 'fb-b2'   # git-ignored
PW = BROWSER = SERVER = None
TOPICS = ['H%02d' % i for i in range(1, 14)]
CATALOG_TOPICS = TOPICS[3:]
BG = (198, 210, 223)


def setUpModule():
    global PW, BROWSER, SERVER
    PW, BROWSER = H.require_browser()
    SERVER = H.Server().__enter__()
    SHOTS.mkdir(parents=True, exist_ok=True)


def tearDownModule():
    if SERVER:
        SERVER.__exit__()
    if BROWSER:
        BROWSER.close()
    if PW:
        PW.stop()


STATE_JS = """(()=>{const v=MSASStudio.viewport();const q=id=>document.getElementById(id);
 return {vp:v,cur:MSASStudio.snapshot().current,mode:q('modeBadge').textContent,tf:q('canvasTimeframe').textContent,ds:q('datasetSelect').value,
  ym:q('autoScale').getAttribute('aria-pressed'),lang:document.documentElement.lang,scrub:q('scrubber').value,prog:q('progressCount').textContent,
  layers:['toggleInside','toggleReversal','toggleRaw'].map(i=>q(i).getAttribute('aria-pressed')),speed:q('speed').value,
  prefs:Object.keys(localStorage).sort().map(k=>k+'='+localStorage.getItem(k))};})()"""


class Base(unittest.TestCase):
    W, Hh, DPR = 1280, 720, 1

    def setUp(self):
        self.ctx, self.page = U.open_page(BROWSER, SERVER.base, self.W, self.Hh, self.DPR)
        self.addCleanup(self.ctx.close)
        U.goto_index(self.page, 22)
        U.park(self.page)

    def tearDown(self):
        self.assertEqual(self.page.errs, [], 'console / page errors')

    def state(self):
        return self.page.evaluate(STATE_JS)

    def open_help(self):
        self.page.click('#helpData')
        self.page.wait_for_selector('#helpDrawer:not([hidden])')
        self.page.wait_for_timeout(120)

    def drawer_open(self):
        return self.page.evaluate("MSASHelp.isOpen()&&!document.getElementById('helpDrawer').hidden")

    def topic(self, tid):
        self.page.click(f'#helpDrawer [data-topic="{tid}"].mh-topic')
        self.page.wait_for_selector(f'#helpDrawer article[data-topic="{tid}"]')
        self.page.wait_for_timeout(100)

    def shot(self, name, **kw):
        self.page.screenshot(path=str(SHOTS / name), **kw)

    def active(self):
        return self.page.evaluate("(()=>{const a=document.activeElement;return a?{id:a.id,fid:a.getAttribute('data-fid'),tag:a.tagName,inDrawer:!!a.closest('#helpDrawer'),topic:a.getAttribute('data-topic')}:null})()")


class TestT30OneArticle(Base):
    def test_directory_then_only_the_selected_article(self):
        p = self.page
        self.assertFalse(self.drawer_open())
        self.open_help()
        a = p.evaluate("""({role:helpDrawer.getAttribute('role'),modal:helpDrawer.getAttribute('aria-modal'),label:helpDrawer.getAttribute('aria-labelledby'),
          topics:[...document.querySelectorAll('#helpDrawer .mh-topic')].map(b=>b.dataset.topic),articles:document.querySelectorAll('#helpDrawer article').length,
          groups:[...document.querySelectorAll('#helpDrawer .mh-grp')].map(h=>h.textContent),subs:[...document.querySelectorAll('#helpDrawer .mh-topic small')].every(s=>s.textContent.trim().length>3),
          expanded:document.getElementById('helpData').getAttribute('aria-expanded'),backHidden:document.querySelector('#helpDrawer .mh-back').offsetParent===null})""")
        self.assertEqual((a['role'], a['modal'], a['label']), ('dialog', 'false', 'mhDlgTitle'))
        self.assertEqual(a['topics'], TOPICS)
        self.assertEqual(a['articles'], 0, 'the directory shows no article')
        self.assertEqual(a['groups'], ['Workspace & controls', 'Market structure foundations', 'Reversals, gaps & events'])
        self.assertTrue(a['subs'])
        self.assertEqual(a['expanded'], 'true')
        self.assertTrue(a['backHidden'])
        self.shot('01_directory_1280x720.png')
        self.topic('H09')
        b = p.evaluate("""({articles:document.querySelectorAll('#helpDrawer article').length,topics:document.querySelectorAll('#helpDrawer .mh-topic').length,
          title:document.querySelector('#mhArtTitle').textContent,eyebrow:document.querySelector('.mh-eyebrow').textContent,
          otherTitles:['Swing High','Mother bar','Structural eligibility','FVG (fair value gap)','CISD (B)'].filter(t=>document.getElementById('helpDrawer').textContent.includes(t)),
          panels:document.querySelectorAll('#helpDrawer [role=tabpanel]').length,canvases:document.querySelectorAll('#helpDrawer canvas').length,
          backVisible:document.querySelector('#helpDrawer .mh-back').offsetParent!==null,
          focus:document.activeElement.id})""")
        self.assertEqual(b['articles'], 1)
        self.assertEqual(b['topics'], 0, 'the directory is replaced, not kept under the article')
        self.assertEqual(b['title'], 'Major reversal')
        self.assertIn('TOPIC 9 OF 13', b['eyebrow'].upper())
        self.assertEqual(b['otherTitles'], [], 'no other article text is in the DOM')
        self.assertEqual((b['panels'], b['canvases']), (1, 1), 'one diagram at a time')
        self.assertTrue(b['backVisible'])
        self.assertEqual(b['focus'], 'mhArtTitle')
        self.shot('02_article_H09_1280x720.png')


class TestT31BackCloseState(Base):
    def test_back_other_topic_esc_focus_and_untouched_chart(self):
        p = self.page
        # build a non-trivial chart state: panned window, manual Y, cursor inside history
        b = p.locator('#chart').bounding_box()
        v = U.vp(p)
        U.drag(p, b['x'] + v['left'] + 200, b['y'] + 200, 60, 40)
        p.keyboard.press('Escape')
        U.park(p)
        before = self.state()
        self.assertEqual(before['ym'], 'false', 'manual Y is on')
        self.open_help()
        # directory scroll position is restored by Back
        p.evaluate("document.getElementById('mhBody').scrollTop=9999")
        top = p.evaluate("document.getElementById('mhBody').scrollTop")
        self.assertGreater(top, 20, 'directory scrolls inside the drawer at 720 px height')
        self.topic('H12')
        p.click('#helpDrawer .mh-back')
        p.wait_for_selector('#helpDrawer .mh-topic')
        self.assertEqual(p.evaluate("document.getElementById('mhBody').scrollTop"), top, 'Back restores the directory scroll')
        self.assertEqual(self.active()['topic'], 'H12', 'focus returns to the topic that was open')
        self.topic('H04')
        self.assertEqual(p.evaluate("document.querySelectorAll('#helpDrawer article').length"), 1)
        # the keys of the page do not act through the drawer
        p.keyboard.press('ArrowRight')
        p.keyboard.press('r')
        self.assertEqual(self.state()['cur'], before['cur'])
        p.keyboard.press('Escape')
        self.assertFalse(self.drawer_open())
        self.assertEqual(self.active()['id'], 'helpData', 'focus is back on the Help button')
        U.park(p)
        after = self.state()
        self.assertEqual(after, before, 'chart, cursor, viewport, manual Y, mode, timeframe, dataset, layers, storage untouched')
        # Close button path
        self.open_help()
        self.topic('H10')
        p.click('#helpDrawer .mh-close')
        self.assertFalse(self.drawer_open())
        self.assertEqual(self.active()['id'], 'helpData')
        self.assertEqual(self.state(), before)

    def test_contextual_links_and_cross_references(self):
        p = self.page
        before = self.state()
        # any element with data-help-topic opens the relevant article directly
        p.evaluate("(()=>{const b=document.createElement('button');b.id='ctxLink';b.dataset.helpTopic='H10';b.textContent='why B?';b.style.cssText='position:fixed;left:8px;bottom:8px;z-index:5';document.body.append(b);})()")
        p.click('#ctxLink')
        p.wait_for_selector('#helpDrawer article[data-topic="H10"]')
        self.assertEqual(p.evaluate("MSASHelp.current().view"), 'article')
        p.evaluate("MSASHelp.open('H04')")
        p.wait_for_selector('#helpDrawer article[data-topic="H04"]')
        # a cross-reference inside an article opens that article, replacing this one
        p.click('#helpDrawer .mh-xref >> nth=0')
        p.wait_for_function("document.querySelectorAll('#helpDrawer article').length===1&&document.querySelector('#helpDrawer article').dataset.topic!=='H04'")
        # Back goes to the directory; Esc closes and returns focus to the link that opened Help
        p.keyboard.press('Alt+ArrowLeft')
        p.wait_for_selector('#helpDrawer .mh-topic')
        p.keyboard.press('Escape')
        self.assertFalse(self.drawer_open())
        self.assertEqual(self.active()['id'], 'ctxLink')
        # API
        p.evaluate("MSASHelp.open('H13')")
        self.assertEqual(p.evaluate("MSASHelp.current().topic"), 'H13')
        p.evaluate("MSASHelp.close()")
        self.assertFalse(p.evaluate("MSASHelp.isOpen()"))
        p.evaluate("document.getElementById('ctxLink').remove()")
        self.assertEqual(self.state(), before)

    def test_question_mark_key_opens_but_not_while_typing(self):
        p = self.page
        p.focus('#datasetSelect')
        p.keyboard.press('?')
        self.assertFalse(self.drawer_open(), '? inside a form control is not a shortcut')
        p.evaluate("document.activeElement.blur()")
        p.keyboard.press('?')
        self.assertTrue(self.drawer_open())
        self.assertEqual(self.active()['inDrawer'], True)
        p.keyboard.press('Escape')
        self.assertFalse(self.drawer_open())
        # typing "?" in the search box must stay typing
        self.open_help()
        p.fill('#helpDrawer .mh-search-in', 'sw?')
        self.assertTrue(self.drawer_open())
        self.assertEqual(p.evaluate("document.querySelector('.mh-search-in').value"), 'sw?')


class TestT32Keyboard(Base):
    def test_tab_order_enter_escape_backspace(self):
        p = self.page
        p.focus('#helpData')
        p.keyboard.press('Enter')
        self.assertTrue(self.drawer_open())
        self.assertTrue(self.active()['inDrawer'], 'focus moves into the drawer on open')
        seen = []
        for _ in range(3):
            p.keyboard.press('Tab')
            seen.append(self.active())
        self.assertTrue(all(a['inDrawer'] for a in seen))
        self.assertEqual(seen[0]['fid'], 'close')
        self.assertEqual(seen[1]['fid'], 'search')
        self.assertEqual(seen[2]['fid'], 't-H01')
        p.keyboard.press('Shift+Tab')
        self.assertEqual(self.active()['fid'], 'search')
        p.keyboard.press('Tab')
        p.keyboard.press('Enter')
        p.wait_for_selector('#helpDrawer article[data-topic="H01"]')
        # inside an article: Tab reaches Back, Close, the tabs, the pager and the cross-reference links
        reach = set()
        p.focus('#helpDrawer .mh-back')
        for _ in range(14):
            reach.add(self.active()['fid'] or self.active()['tag'])
            p.keyboard.press('Tab')
        self.assertIn('back', reach)
        self.assertIn('close', reach)
        p.focus('#helpDrawer .mh-back')
        p.keyboard.press('Backspace')
        p.wait_for_selector('#helpDrawer .mh-topic')
        self.topic('H06')
        self.assertTrue(p.locator('[role=tab]').count() == 2)
        p.focus('[data-fid="tab-accepted"]')
        p.keyboard.press('ArrowRight')
        self.assertEqual(p.evaluate("MSASHelp.current().verdict"), 'rejected')
        self.assertEqual(self.active()['fid'], 'tab-rejected', 'arrow keys move between the tabs and keep focus')
        p.focus('[data-fid="ex-next"]')
        p.keyboard.press('Enter')
        self.assertEqual(p.evaluate("MSASHelp.current().example"), 1)
        self.assertEqual(self.active()['fid'], 'ex-next', 'focus survives the in-place re-render')
        p.keyboard.press('Escape')
        self.assertFalse(self.drawer_open())
        self.assertEqual(self.active()['id'], 'helpData')

    def _fits(self, w, h):
        p = self.page
        r = p.evaluate("""(()=>{const d=document.getElementById('helpDrawer').getBoundingClientRect(),vw=innerWidth,vh=innerHeight;
          const inside=s=>{const e=document.querySelector(s);if(!e||e.offsetParent===null)return null;const r=e.getBoundingClientRect();return r.left>=-0.5&&r.top>=-0.5&&r.right<=vw+0.5&&r.bottom<=vh+0.5&&r.width>0};
          const b=document.getElementById('mhBody');
          return {w:d.width,left:d.left,right:d.right,top:d.top,bottom:d.bottom,vw,vh,close:inside('#helpDrawer .mh-close'),back:inside('#helpDrawer .mh-back'),
           scrollsInside:b.scrollHeight>b.clientHeight,overflowY:getComputedStyle(b).overflowY,hOverflow:b.scrollWidth>b.clientWidth+1,
           docH:document.documentElement.scrollWidth>innerWidth+1,foot:inside('#helpDrawer .mh-foot')}})()""")
        return r

    def test_small_window_sheet_and_no_horizontal_overflow_in_both_locales(self):
        p = self.page
        p.set_viewport_size({'width': 768, 'height': 600})
        p.wait_for_timeout(250)
        for loc in ('en', 'vi'):
            p.select_option('#languageSelect', loc)
            p.wait_for_timeout(150)
            if not self.drawer_open():
                self.open_help()
            else:
                p.evaluate("MSASHelp.open()")
            r = self._fits(768, 600)
            self.assertEqual(round(r['w']), 768, '100 percent sheet at 768 px')
            self.assertTrue(r['close'], 'Close never clipped (directory)')
            self.assertTrue(r['scrollsInside'], 'directory scrolls inside the drawer')
            self.assertEqual(r['overflowY'], 'auto')
            self.assertFalse(r['hOverflow'])
            if loc == 'en':
                self.shot('03_directory_768x600.png')
            for tid in TOPICS:
                p.evaluate(f"MSASHelp.open('{tid}')")
                p.wait_for_selector(f'#helpDrawer article[data-topic="{tid}"]')
                r = self._fits(768, 600)
                self.assertTrue(r['close'] and r['back'], f'{tid} {loc}: Back and Close visible')
                self.assertFalse(r['hOverflow'], f'{tid} {loc}: no horizontal overflow')
                self.assertFalse(r['docH'], f'{tid} {loc}: page has no horizontal scroll')
                self.assertTrue(r['foot'], f'{tid} {loc}: footer visible')
                p.evaluate("document.getElementById('mhBody').scrollTop=99999")
                r = self._fits(768, 600)
                self.assertTrue(r['close'] and r['back'], f'{tid} {loc}: sticky bar stays after scrolling')
                self.assertEqual(p.evaluate("(()=>{const b=document.getElementById('mhBody');return Math.abs(b.scrollTop+b.clientHeight-b.scrollHeight)<2})()"), True, f'{tid} reaches the end of the article')
                # no clipped words: every heading and button fits its own box horizontally
                clipped = p.evaluate("[...document.querySelectorAll('#helpDrawer h3,#helpDrawer h4,#helpDrawer button,#helpDrawer .mh-chip')].filter(e=>e.offsetParent&&e.scrollWidth>e.clientWidth+1&&getComputedStyle(e).overflow!=='visible').map(e=>e.className+':'+e.textContent.slice(0,30))")
                self.assertEqual(clipped, [], f'{tid} {loc}')
            if loc == 'en':
                p.evaluate("MSASHelp.open('H09')")
                p.wait_for_selector('#helpDrawer article[data-topic="H09"]')
                self.shot('04_article_H09_768x600.png')
            else:
                self.shot('05_article_H13_VI_768x600.png')
            p.evaluate("MSASHelp.close()")


class TestT33Language(Base):
    def test_toggle_keeps_selection_scroll_and_replay_keeps_running(self):
        p = self.page
        self.open_help()
        p.evaluate("document.getElementById('mhBody').scrollTop=120")
        p.select_option('#languageSelect', 'vi')
        p.wait_for_function("document.querySelector('#helpDrawer .mh-title').textContent==='Trợ giúp MSAS'")
        self.assertEqual(p.evaluate("document.getElementById('mhBody').scrollTop"), 120, 'directory scroll kept')
        self.assertEqual(p.evaluate("[...document.querySelectorAll('.mh-grp')].map(h=>h.textContent)"),
                         ['Không gian làm việc & điều khiển', 'Nền tảng cấu trúc thị trường', 'Đảo chiều, khoảng trống & sự kiện'])
        self.topic('H09')
        p.evaluate("document.getElementById('mhBody').scrollTop=260")
        p.select_option('#languageSelect', 'en')
        p.wait_for_function("document.getElementById('mhArtTitle').textContent==='Major reversal'")
        self.assertEqual(p.evaluate("MSASHelp.current().topic"), 'H09')
        self.assertEqual(p.evaluate("document.querySelectorAll('#helpDrawer article').length"), 1)
        self.assertAlmostEqual(p.evaluate("document.getElementById('mhBody').scrollTop"), 260, delta=2, msg='article scroll kept')
        p.select_option('#languageSelect', 'vi')
        p.wait_for_function("document.getElementById('mhArtTitle').textContent.startsWith('Đảo chiều Major')")
        self.shot('06_article_H09_VI_1280x720.png')
        # the replay keeps running underneath: press Play on the page (outside the drawer) and watch the cursor advance
        c0 = self.state()['cur']
        p.click('#play')
        p.wait_for_function(f"MSASStudio.snapshot().current>{c0}+1", timeout=15000)
        self.assertTrue(self.drawer_open())
        self.assertEqual(p.evaluate("MSASHelp.current().topic"), 'H09')
        p.click('#play')
        self.assertEqual(p.evaluate("document.documentElement.lang"), 'vi')

    def test_live_series_keeps_advancing_while_help_is_open(self):
        live = L.Live(60)
        self.addCleanup(live.stop)
        ctx, page = L.open_live(BROWSER, live.base, 1280, 720)
        self.addCleanup(ctx.close)
        head0 = L.vp(page)['head']
        page.click('#helpData')
        page.wait_for_selector('#helpDrawer:not([hidden])')
        page.evaluate("MSASHelp.open('H02')")
        v0 = L.vp(page)
        live.advance(3)
        page.wait_for_function("n=>MSASStudio.viewport().head===n", arg=head0 + 3)
        # the follow window is repainted on the next animation frame: wait for it instead of racing the head counter
        page.wait_for_function("n=>MSASStudio.viewport().first===n", arg=v0['first'] + 3)
        v1 = L.vp(page)
        self.assertTrue(v1['following'] and v0['following'])
        self.assertEqual(v1['first'], v0['first'] + 3, 'window follows the new candles, no reset')
        self.assertAlmostEqual(v1['step'], v0['step'], places=6)
        self.assertEqual(page.evaluate("MSASHelp.current().topic"), 'H02')
        page.select_option('#languageSelect', 'vi')
        page.wait_for_function("document.getElementById('mhArtTitle').textContent.startsWith('Trực tiếp')")
        live.advance(1)
        page.wait_for_function("n=>MSASStudio.viewport().head===n", arg=head0 + 4)
        page.keyboard.press('Escape')
        self.assertEqual(page.evaluate("MSASHelp.isOpen()"), False)
        self.assertEqual(page.errs, [])


class TestNoScrim(Base):
    def test_drawer_does_not_dim_or_block_the_chart(self):
        p = self.page
        U.park(p)
        grab = """n=>{const c=document.getElementById('chart');const r=c.getBoundingClientRect();
           const d=c.getContext('2d').getImageData(0,0,Math.floor(n*(c.width/r.width)),c.height).data;let h=0;for(let i=0;i<d.length;i+=4*5)h=(h*31+d[i]+d[i+1]*3+d[i+2]*7)|0;return h;}"""
        self.open_help()
        n = p.evaluate("Math.floor(document.getElementById('helpDrawer').getBoundingClientRect().left-document.getElementById('chart').getBoundingClientRect().left)-2")
        self.assertGreater(n, 400)
        p.keyboard.press('Escape')
        U.park(p)
        p.wait_for_timeout(200)
        a = p.evaluate(grab, n)
        self.open_help()
        p.mouse.move(5, 5)
        p.wait_for_timeout(300)
        self.assertEqual(a, p.evaluate(grab, n), 'chart pixels left of the drawer are identical with Help open (no dimming)')
        # the same through the real screenshot of that region (what the user sees, DOM overlay included)
        clip = p.evaluate("(()=>{const r=document.getElementById('chart').getBoundingClientRect();return {x:r.left,y:r.top,width:Math.floor(document.getElementById('helpDrawer').getBoundingClientRect().left-r.left)-2,height:r.height}})()")
        open_png = p.screenshot(clip=clip)
        p.keyboard.press('Escape')
        U.park(p)
        p.wait_for_timeout(250)
        self.assertEqual(open_png, p.screenshot(clip=clip), 'screenshot region left of the drawer is byte-identical open vs closed')
        self.open_help()
        # no scrim / backdrop element: nothing but the drawer is fixed over the page, and the chart still takes real clicks
        fixed = p.evaluate("[...document.body.querySelectorAll('*')].filter(e=>getComputedStyle(e).position==='fixed'&&e.offsetParent===null&&e.getBoundingClientRect().width>=innerWidth*.9&&e.getBoundingClientRect().height>=innerHeight*.9).map(e=>e.id||e.className)")
        self.assertEqual(fixed, [])
        self.assertEqual(p.evaluate("getComputedStyle(document.getElementById('helpDrawer'),'::before').content"), 'none')
        pt = p.evaluate("(()=>{const r=document.getElementById('chart').getBoundingClientRect();return {x:r.left+60,y:r.top+r.height/2}})()")
        self.assertTrue(p.evaluate("([x,y])=>document.elementFromPoint(x,y).id==='chart'", [pt['x'], pt['y']]), 'the chart receives pointer events beside the drawer')
        cur = self.state()['cur']
        v = U.vp(p)
        p.mouse.click(pt['x'] + 100, pt['y'])
        p.wait_for_timeout(200)
        self.assertEqual(self.state()['cur'], cur, 'a click on the chart does not move the replay cursor (Feedback 5, F2)')
        self.assertTrue(self.drawer_open(), 'and does not close Help')
        self.assertTrue(p.evaluate("getComputedStyle(document.body).overflow!=='hidden'"), 'page scroll is not locked')


# ------------------------------------------------------------------ T35 / T36
DIAGRAM_JS = """(()=>{const m=MSASHelp.diagramModel(),c=document.querySelector('#helpDrawer canvas.mh-canvas'),ctx=c.getContext('2d'),dpr=m.geo.dpr;
 const px=(x,y)=>{const d=ctx.getImageData(Math.round(x),Math.round(y),1,1).data;return [d[0],d[1],d[2]]};
 const out={fixture:c.dataset.fixture,dpr:+c.dataset.dpr,cw:c.width,ch:c.height,model:m,
  bg:[px(2,2),px(c.width-3,3),px(c.width/2,c.height-3)],body:[],wick:[],levels:[],below:[]};
 const labelRects=m.labels.map(l=>l.rect).concat(m.dots.map(d=>({x:d.x-5,y:d.y-5,w:10,h:10})));const candRects=m.candles.map(c=>({x:c.x-m.geo.bodyW/2-1,y:c.yHigh,w:m.geo.bodyW+2,h:c.yLow-c.yHigh}));
 const covered=(x,y,withCandles)=>labelRects.concat(withCandles?candRects:[]).some(r=>x>=r.x-3&&x<=r.x+r.w+3&&y>=r.y-3&&y<=r.y+r.h+3);
 m.candles.forEach(cd=>{const r=m.rows?0:0;
  const left=Math.round(cd.x*dpr-m.geo.bodyDev/2),yt=Math.round(cd.yTop*dpr),yb=Math.round(cd.yBottom*dpr),yh=Math.round(cd.yHigh*dpr),yl=Math.round(cd.yLow*dpr);
  const mx=left+2; /* sample inside the body but off its centre column (the dotted known-at line and the wick run down the centre), on the interior row (the 1 px border is 60% black) farthest from every annotation dot (r 3.4 + 0.6 ring) and level line: in a narrow drawer (379 px) a body is only ~8 px tall and a dot on its close covers the centre */let my=Math.floor((yt+yb)/2),bestD=-1;for(let yy=yt+2;yy<=yb-2;yy++){const dmin=m.levels.reduce((a,l)=>mx>=l.x0*dpr-2&&mx<=l.x1*dpr+2?Math.min(a,Math.abs(yy-l.y*dpr)):a,m.dots.reduce((a,d)=>Math.min(a,Math.hypot(mx-d.x*dpr,yy-d.y*dpr)),1e9));if(dmin>bestD){bestD=dmin;my=yy;}}
  out.body.push({i:cd.i,up:cd.up,rgb:px(mx,my),h:yb-yt});
  const inZone=(x,y)=>m.zones.some(z=>x>=z.x0*dpr-2&&x<=z.x1*dpr+2&&y>=z.y0*dpr-3&&y<=z.y1*dpr+3);const wc=left+(m.geo.bodyDev-m.geo.wickDev)/2;if(yt-yh>=3&&!covered(cd.x,yh/dpr+1)&&!covered(cd.x,yh/dpr-2)&&!inZone(wc,yh-2)&&!inZone(wc,yh+1))out.wick.push({i:cd.i,top:px(wc,yh+1),aboveTop:px(wc,yh-2),yh});
 });
 m.levels.forEach(l=>{const y=Math.round(l.y*dpr);let dark=0,n=0;for(let x=Math.round(l.x0*dpr);x<Math.round(l.x1*dpr);x++){if(covered(x/dpr,l.y,true))continue;n++;const p=px(x,y);if(Math.abs(p[0]-198)+Math.abs(p[1]-210)+Math.abs(p[2]-223)>60)dark++;}out.levels.push({key:l.key,price:l.price,dark,n});});
 return out;})()"""


class TestT35Diagrams(Base):
    def check_diagram(self, label):
        d = self.page.evaluate(DIAGRAM_JS)
        m, g = d['model'], d['model']['geo']
        self.assertEqual(d['dpr'], self.DPR)
        self.assertEqual((d['cw'], d['ch']), (round(m['W'] * self.DPR), round(m['H'] * self.DPR)))
        for rgb in d['bg']:
            self.assertEqual(tuple(rgb), BG, f'{label}: solid #c6d2df, no grid')
        yat = lambda p: g['top'] + (g['max'] - p) / (g['max'] - g['min']) * g['innerH']
        cat = self.page.evaluate(f"MsasHelpCatalog.candles('{d['fixture']}')")
        for c, r in zip(m['candles'], cat):
            self.assertAlmostEqual(c['yHigh'], yat(r['high']), places=6)
            self.assertAlmostEqual(c['yLow'], yat(r['low']), places=6)
        for dot in m['dots']:
            self.assertAlmostEqual(dot['y'], yat(dot['price']), places=6, msg=f"{label} dot {dot['key']}")
        for lv in m['levels']:
            self.assertAlmostEqual(lv['y'], yat(lv['price']), places=6, msg=f"{label} level {lv['key']}")
        # real pixels: token colours of body and wick, and the level line on the annotated row
        for b in d['body']:
            if b['h'] < 5:
                continue
            want = (255, 255, 255) if b['up'] else (112, 189, 118)
            tol = (8 if m['zones'] else 2) if not b['up'] else 0   # the 90 percent body lets a translucent zone behind it tint the result by up to 10 percent
            self.assertTrue(all(abs(a - w) <= tol for a, w in zip(b['rgb'], want)), f"{label} candle {b['i']} body {b['rgb']} vs {want}")
        for w in d['wick']:
            self.assertTrue(max(w['top']) < 40, f"{label} candle {w['i']} wick pixel {w['top']} is black")
            self.assertEqual(tuple(w['aboveTop']), BG, f"{label} candle {w['i']}: nothing above the High row")
        for lv in d['levels']:
            if lv['n'] < 6:
                continue   # almost the whole line sits behind candles / labels: nothing statistically meaningful to sample
            self.assertGreater(lv['dark'], lv['n'] * .25, f"{label}: level {lv['price']} drawn on its own pixel row ({lv})")
        # labels: no candle overlap, inside the canvas, numbers equal the catalog
        for lb in m['labels']:
            r = lb['rect']
            self.assertTrue(r['x'] >= 0 and r['y'] >= 0 and r['x'] + r['w'] <= m['W'] and r['y'] + r['h'] <= m['H'], f"{label} label inside {lb['text']}")
            for c in m['candles']:
                bx = (c['x'] - g['bodyW'] / 2, c['yHigh'], g['bodyW'], c['yLow'] - c['yHigh'])
                self.assertFalse(r['x'] < bx[0] + bx[2] and bx[0] < r['x'] + r['w'] and r['y'] < bx[1] + bx[3] and bx[1] < r['y'] + r['h'],
                                 f"{label}: label '{lb['text']}' overlaps candle {c['i']}")
        return d

    def walk(self):
        p = self.page
        seen = []
        self.open_help()
        for tid in CATALOG_TOPICS:
            p.evaluate(f"MSASHelp.open('{tid}')")
            p.wait_for_selector(f'#helpDrawer article[data-topic="{tid}"]')
            art = p.evaluate(f"MsasHelpCatalog.article('{tid}','en')")
            for verdict in ('accepted', 'rejected'):
                exs = [e for e in art['examples'] if e['verdict'] == verdict]
                p.click(f'[data-fid="tab-{verdict}"]')
                for k, ex in enumerate(exs):
                    if len(exs) > 1:
                        while p.evaluate("MSASHelp.current().example") != k:
                            p.click('[data-fid="ex-next"]')
                    p.wait_for_function(f"document.querySelector('#helpDrawer canvas').dataset.fixture==='{ex['fixture']}'")
                    d = self.check_diagram(f"{tid}/{verdict}/{ex['fixture']}")
                    # numbers shown equal the catalog / engine values: the fact list is generated from the verified `expected`
                    facts = p.evaluate("[...document.querySelectorAll('#mhFacts li')].map(l=>l.textContent)")
                    exp = p.evaluate(f"MsasHelpCatalog.FIXTURES['{ex['fixture']}'].expected")
                    self.assertEqual(len(facts), len(exp))
                    for x, t in zip(exp, facts):
                        for key in ('price', 'knownAt', 'index', 'top', 'bottom', 'at'):
                            if key in x and x[key] is not None:
                                self.assertIn(str(x[key]), t, f"{ex['fixture']} fact '{t}' lacks {key}={x[key]}")
                    seen.append(ex['fixture'])
        return seen

    def test_t35_every_diagram_dpr1(self):
        seen = self.walk()
        self.assertEqual(len(seen), 32, 'every catalog example (32 = 10 articles) was rendered and checked')
        self.assertEqual(set(seen), set(self.page.evaluate("Object.keys(MsasHelpCatalog.FIXTURES)")), 'all 25 fixtures are shown somewhere')
        self.page.evaluate("MSASHelp.open('H12')")
        self.shot('07_article_H12_FVG_1280x720.png')


class TestT35Dpr2(TestT35Diagrams):
    DPR = 2

    def test_t35_every_diagram_dpr1(self):
        self.skipTest('DPR 1 covered by the parent class')

    def test_t35_every_diagram_dpr2(self):
        self.assertEqual(len(self.walk()), 32)
        self.page.evaluate("MSASHelp.open('H09')")
        self.page.wait_for_timeout(200)
        self.page.locator('#helpDrawer canvas.mh-canvas').screenshot(path=str(SHOTS / '08_diagram_H09_dpr2.png'))
        self.shot('09_article_H09_dpr2_1280x720.png')


class TestT36Parity(Base):
    def read(self, loc):
        p = self.page
        p.select_option('#languageSelect', loc)
        p.wait_for_timeout(120)
        out = {}
        if not self.drawer_open():
            self.open_help()
        for tid in TOPICS:
            p.evaluate(f"MSASHelp.open('{tid}')")
            p.wait_for_selector(f'#helpDrawer article[data-topic="{tid}"]')
            p.wait_for_timeout(60)
            out[tid] = p.evaluate("""(()=>{const a=document.querySelector('#helpDrawer article');const tx=e=>e.textContent.trim();
              return {status:a.dataset.status,h4:a.querySelectorAll('h4').length,ol:[...a.querySelectorAll('ol')].map(o=>o.children.length),ul:[...a.querySelectorAll('ul:not(.mh-facts)')].map(o=>o.children.length),
               facts:a.querySelectorAll('.mh-facts li').length,tabs:[...a.querySelectorAll('[role=tab]')].map(t=>t.dataset.verdict),canvas:a.querySelectorAll('canvas,svg.mh-svg').length,
               fixture:a.querySelector('[role=tabpanel]')?a.querySelector('[role=tabpanel]').dataset.fixture:null,warn:[...a.querySelectorAll('.mh-warn')].map(w=>w.className.replace('mh-warn ','')),
               xref:[...a.querySelectorAll('.mh-xref')].map(tx),empty:[...a.querySelectorAll('li,p,h3,h4,dd,dt,small,b,span')].filter(e=>!e.children.length&&!tx(e)).length,
               text:a.innerText,title:tx(a.querySelector('h3')),lead:tx(a.querySelector('.mh-lead')),foot:document.querySelector('.mh-foot-l').textContent}})()""")
        return out

    def test_en_vi_parity_no_invention(self):
        en, vi = self.read('en'), self.read('vi')
        for tid in TOPICS:
            a, b = en[tid], vi[tid]
            for k in ('status', 'h4', 'ol', 'ul', 'facts', 'tabs', 'canvas', 'fixture', 'warn', 'xref'):
                self.assertEqual(a[k], b[k], f'{tid}: EN/VI differ in {k}')
            self.assertEqual(a['empty'], 0, f'{tid} EN has empty text nodes')
            self.assertEqual(b['empty'], 0, f'{tid} VI has empty text nodes')
            self.assertNotEqual(a['title'], b['title'] if tid in ('H01', 'H02', 'H03') else '', f'{tid} title translated') if tid in ('H01', 'H02', 'H03') else None
            self.assertTrue(a['title'] and b['title'] and a['lead'] and b['lead'])
            self.assertGreaterEqual(a['canvas'], 0 if tid == 'H02' else 1, f'{tid} has a figure')
            # VI chrome is translated (no English section captions)
            for w in ('What it confirms', 'What it does not confirm', 'Numbered checks', 'Expected output', 'Source documents'):
                self.assertNotIn(w, b['text'], f'{tid} VI still shows "{w}"')
            # nothing unimplemented is advertised
            for bad in ('BoS', 'Break of Structure', 'Historical', 'HISTORICAL'):
                self.assertNotIn(bad, a['text'] + b['text'], f'{tid} advertises {bad}')
            self.assertEqual(a['foot'].split('·')[0].split(':')[0], 'Rule')
        # statuses: source / provisional / experimental / ui, from the catalog flags
        self.assertEqual({t: en[t]['status'] for t in TOPICS}, {'H01': 'ui', 'H02': 'ui', 'H03': 'ui', 'H04': 'source', 'H05': 'source', 'H06': 'prov', 'H07': 'source',
                         'H08': 'prov', 'H09': 'source', 'H10': 'prov', 'H11': 'prov', 'H12': 'exp', 'H13': 'prov'})
        # FVG: the experimental / not-approved notice is shown in both languages and carries the catalog's own provisional-policy sentence
        cat = self.page.evaluate("[MsasHelpCatalog.article('H12','en').checks,MsasHelpCatalog.article('H12','vi').checks]")
        self.assertIn('mh-warn-exp', en['H12']['warn'])
        self.assertIn('mh-warn-exp', vi['H12']['warn'])
        self.assertIn([c for c in cat[0] if 'provisional policy' in c][0], en['H12']['text'])
        self.assertIn([c for c in cat[1] if 'chính sách tạm thời' in c][0], vi['H12']['text'])
        self.assertIn('NOT approved'.lower(), en['H12']['text'].lower().replace('not approved', 'not approved'))
        # no threshold number outside the catalog: every number in the FVG article text is in the catalog text or a candle/price of its fixtures
        allowed = set(re.findall(r'\d+(?:\.\d+)?', json.dumps(self.page.evaluate("MsasHelpCatalog.article('H12','en')"))))
        for ex in ('h12-fvg-strong-up', 'h12-fvg-weak-up', 'h12-fvg-touch', 'h12-fvg-strong-down'):
            allowed |= set(re.findall(r'\d+(?:\.\d+)?', json.dumps(self.page.evaluate(f"MsasHelpCatalog.FIXTURES['{ex}']"))))
        allowed |= {'1', '2', '3', '4', '5', '6', '7', '8', '9', '10', '11', '12', '13'}   # list numbers / topic counters
        for n in re.findall(r'\d+(?:\.\d+)?', en['H12']['text'] + vi['H12']['text']):
            self.assertIn(n, allowed, f'invented number {n} in the FVG article')
        # "Not defined by the current MSAS rules" is shown as such (badge) wherever the catalog says it
        self.page.select_option('#languageSelect', 'en')
        self.page.evaluate("MSASHelp.open('H11')")
        self.assertIn('Not defined by the current MSAS rules', self.page.evaluate("[...document.querySelectorAll('#helpDrawer .mh-nd')].map(e=>e.textContent).join('|')"))
        # H07: the educational note about the removed overlay
        self.assertIn('mh-warn-edu', en['H07']['warn'])
        # screenshots of the three representative articles
        for tid, name in (('H04', '10_article_H04.png'), ('H12', '11_article_H12.png'), ('H03', '12_article_H03_controls.png'), ('H01', '13_article_H01.png')):
            self.page.evaluate(f"MSASHelp.open('{tid}')")
            self.page.wait_for_timeout(120)
            self.shot(name)


class TestOfflineBuild(unittest.TestCase):
    """The single-file offline build (built into memory, dist/ untouched) contains a working Help with diagrams and makes no request."""

    def test_standalone_help_opens_and_draws_without_network(self):
        sys.path.insert(0, str(ROOT / 'scripts'))
        import build_standalone as B
        html = B.build()
        self.assertIn('MSASHelp', html)
        self.assertIn('.mh-drawer{', html)
        self.assertNotIn('src="/help', html)
        ctx = BROWSER.new_context(viewport={'width': 1280, 'height': 720}, reduced_motion='reduce')
        self.addCleanup(ctx.close)
        page = ctx.new_page()
        errs, reqs = [], []
        page.on('pageerror', lambda e: errs.append(str(e)))
        page.on('request', lambda r: reqs.append(r.url))
        page.set_content(html, wait_until='load', timeout=30000)
        page.wait_for_function('document.querySelector("#progressCount").textContent.includes("40")', timeout=12000)
        page.click('#helpData')
        page.wait_for_selector('#helpDrawer:not([hidden])')
        self.assertEqual(page.evaluate("document.querySelectorAll('#helpDrawer .mh-topic').length"), 13)
        page.click('#helpDrawer [data-topic="H12"]')
        page.wait_for_selector('#helpDrawer canvas.mh-canvas')
        self.assertEqual(page.evaluate("MSASHelp.diagramModel().fixtureId"), 'h12-fvg-strong-up')
        self.assertTrue(page.evaluate("!!document.querySelector('.mh-warn-exp')"))
        self.assertEqual([r for r in reqs if not r.startswith(('data:', 'about:', 'blob:'))], [])
        self.assertEqual(errs, [])


if __name__ == '__main__':
    unittest.main()
