"""Feedback 4 D1 / D2 in a real page: what a pointer move and a replay step are allowed to touch, and what they may cost.

Real server, real Chromium, real mouse and keyboard. The checks count canvas calls, DOM changes and engine calls; the only time
limit compares two durations measured in the same page, so a slow machine does not change the verdict. Numbers for D5 come from
scripts/qa/fb4_perf.py.
"""
from __future__ import annotations

import json
import sys
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests')]
import v71_ui_harness as H  # noqa: E402

PW = BROWSER = SERVER = DATASET = None
BARS = 600

# Counts frames of the main canvas and records every element whose content or attributes change.
WATCH = r"""()=>{
 const W=window.__watch={clears:0,touched:new Set(),cold:0,appends:0,streams:0};
 const P=CanvasRenderingContext2D.prototype,clear=P.clearRect;
 P.clearRect=function(...a){if(this.canvas.id==='chart')W.clears++;return clear.apply(this,a);};
 const E=window.MarketStructureEngine,A=window.AdvancedStructureEngine;
 W.engine=[E.analyzePrefix,A.analyzeAdvancedPrefix];
 E.analyzePrefix=(...a)=>{W.cold++;return W.engine[0](...a);};A.analyzeAdvancedPrefix=(...a)=>{W.cold++;return W.engine[1](...a);};
 const make=A.createStream;
 A.createStream=(...a)=>{W.streams++;const s=make(...a);return {...s,append:c=>{W.appends++;return s.append(c);}};};
 new MutationObserver(list=>{for(const m of list){const el=m.target.nodeType===1?m.target:m.target.parentElement;W.touched.add(el.closest('[id]')?.id||el.tagName);}})
  .observe(document.documentElement,{subtree:true,childList:true,characterData:true,attributes:true});
}"""
SETTLE = "()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>setTimeout(r,0))))"
# feedState belongs to the one-second clock of settings.js, not to the pointer.
READ = "()=>({clears:__watch.clears,touched:[...__watch.touched].filter(x=>x!=='feedState').sort(),cold:__watch.cold,appends:__watch.appends,streams:__watch.streams})"
RESET = "()=>{Object.assign(__watch,{clears:0,cold:0,appends:0,streams:0});__watch.touched.clear();}"
READOUT = "()=>['openVal','highVal','lowVal','closeVal'].map(i=>Number(document.getElementById(i).textContent.replace(/,/g,'')))"


def setUpModule():
    global PW, BROWSER, SERVER, DATASET
    PW, BROWSER = H.require_browser()
    SERVER = H.Server().__enter__()
    DATASET = H.import_dataset(SERVER.base, BARS)


def tearDownModule():
    if SERVER:
        SERVER.__exit__(None, None, None)
    if BROWSER:
        BROWSER.close()
        PW.stop()


class Speed(unittest.TestCase):
    def open(self, index):
        ctx, page = H.open_page(BROWSER, SERVER.base)
        self.addCleanup(ctx.close)
        page.evaluate(WATCH)
        H.load_dataset(page, DATASET, index)
        page.evaluate('document.activeElement&&document.activeElement.blur()')
        self.ctx, self.page = ctx, page
        return page

    def candle_x(self, index):
        v = self.page.evaluate('MSASStudio.viewport()')
        return self.page.locator('#chart').bounding_box()['x'] + v['left'] + (index - v['first'] + .5) * v['step']

    def test_pointer_moves_touch_the_crosshair_the_tooltip_and_the_readout_only(self):
        page = self.open(300)
        box = page.locator('#chart').bounding_box()
        y = box['y'] + 220
        page.mouse.move(self.candle_x(270), y)
        page.evaluate(SETTLE)
        page.evaluate(RESET)
        for k in range(271, 296):
            page.mouse.move(self.candle_x(k), y + k % 7)
            page.evaluate(SETTLE)
        seen = page.evaluate(READ)
        self.assertEqual(seen['clears'], 0, 'a pointer move redrew the candle canvas')
        self.assertLessEqual(set(seen['touched']), {'crosshair', 'crossLine', 'crossPrice', 'crossTime', 'tooltip', 'openVal', 'highVal', 'lowVal', 'closeVal'}, seen['touched'])
        self.assertEqual((seen['cold'], seen['appends']), (0, 0))
        # and it still shows the right candle
        candle = page.evaluate('i=>{const c=MSASStudio.snapshot().candles[i];return [c.open,c.high,c.low,c.close,c.time];}', 295)
        self.assertEqual(page.evaluate(READOUT), candle[:4])
        self.assertIn(candle[4][:16], page.inner_text('#tooltip'))
        line = page.locator('#crosshair').bounding_box()
        v = page.evaluate('MSASStudio.viewport()')
        self.assertAlmostEqual(line['x'] + .5, self.candle_x(295), delta=1)
        self.assertAlmostEqual(line['y'], box['y'] + v['top'], delta=1)
        self.assertAlmostEqual(line['height'], v['innerH'], delta=1)
        # moving inside one candle writes nothing but the price and the tooltip position
        page.evaluate(RESET)
        page.mouse.move(self.candle_x(295) + 1, y + 3)
        page.evaluate(SETTLE)
        self.assertLessEqual(set(page.evaluate(READ)['touched']), {'crossLine', 'crossPrice', 'tooltip'})
        # leaving the chart: no crosshair, no tooltip, the readout is the cursor candle again, still no redraw
        page.mouse.move(box['x'] + 200, box['y'] - 60)
        page.evaluate(SETTLE)
        self.assertFalse(any(page.is_visible(i) for i in ('#crosshair', '#crossLine', '#crossPrice', '#crossTime', '#tooltip')))
        self.assertEqual(page.evaluate(READOUT), page.evaluate('()=>{const c=MSASStudio.snapshot().candles[300];return [c.open,c.high,c.low,c.close];}'))
        self.assertEqual(page.evaluate(READ)['clears'], 0)
        self.assertEqual(page.errs, [])

    def test_playback_sleeps_between_candles_and_keeps_time(self):
        page = self.open(300)
        page.evaluate(RESET)
        got = page.evaluate("""async()=>{const line=document.getElementById('scanLine'),xs=[],b=document.getElementById('play'),t0=performance.now(),at=[];
          let last=MSASStudio.viewport().current;b.click();
          while(performance.now()-t0<4300){await new Promise(r=>setTimeout(r,40));const v=MSASStudio.viewport();
           if(v.current!==last){last=v.current;at.push(performance.now()-t0);}
           if(!line.hidden){const c=document.getElementById('chart').getBoundingClientRect();xs.push((line.getBoundingClientRect().x+.5-c.x-v.left)/v.step-.5+v.first-v.current);}}
          b.click();await new Promise(r=>requestAnimationFrame(r));return {at,xs,hidden:line.hidden};}""")
        # 1x = one candle per 1.2 s: three in 4.3 s, evenly spaced although the page sleeps in between
        self.assertEqual(len(got['at']), 3, got['at'])
        for a, b in zip(got['at'], got['at'][1:]):
            self.assertAlmostEqual(b - a, 1200, delta=150)
        self.assertLess(page.evaluate(READ)['clears'], 60, 'the chart is redrawn while only the scan line moves')   # was 60 a second
        self.assertGreater(len(got['xs']), 40)
        self.assertTrue(all(-.05 <= x <= 1.05 for x in got['xs']), 'scan line outside the slot being waited for')
        self.assertGreater(max(got['xs']) - min(got['xs']), .7, 'scan line does not move')
        self.assertTrue(got['hidden'], 'scan line stays after pause')

    def test_the_crosshair_follows_zoom_and_disappears_with_the_step_and_the_switch(self):
        page = self.open(300)
        x, y = self.candle_x(285), page.locator('#chart').bounding_box()['y'] + 220
        page.mouse.move(x, y)
        page.evaluate(SETTLE)
        self.assertTrue(page.is_visible('#crosshair'))
        page.mouse.wheel(0, -100)                                     # candles move under the pointer: the line marks the one that is there now
        page.evaluate(SETTLE)
        self.assertLessEqual(abs(page.locator('#crosshair').bounding_box()['x'] + .5 - x), page.evaluate('MSASStudio.viewport().step') / 2 + 1)
        page.keyboard.press('ArrowRight')
        page.evaluate(SETTLE)
        self.assertFalse(page.is_visible('#crosshair'), 'a replay step clears the hover')
        page.mouse.move(x + 2, y)
        page.evaluate(SETTLE)
        self.assertTrue(page.is_visible('#crosshair'))
        page.keyboard.press('c')
        page.evaluate(SETTLE)
        self.assertFalse(page.is_visible('#crosshair'))

    def test_replay_never_analyses_a_prefix_again(self):
        page = self.open(0)
        page.wait_for_function('n=>__watch.appends===n', arg=BARS)     # the idle pass: every candle once
        page.evaluate(RESET)
        for i in (BARS - 1, 20, 411, 410, 555):
            page.evaluate("i=>{const s=document.getElementById('scrubber');s.value=String(i);s.dispatchEvent(new Event('input',{bubbles:true}));}", i)
            page.evaluate(SETTLE)
            same = page.evaluate("""i=>{const s=MSASStudio.snapshot(),r=__watch.engine[0](s.candles,i);r.advanced=__watch.engine[1](s.candles,i,r,MSASSettings.structure.policy());
              r.events=[...r.events,...r.advanced.events].sort((a,b)=>a.at-b.at);
              const canon=v=>Array.isArray(v)?v.map(canon):v&&typeof v==='object'?Object.fromEntries(Object.keys(v).sort().map(k=>[k,canon(v[k])])):v;
              return s.current===i&&JSON.stringify(canon(s.analysis))===JSON.stringify(canon(r));}""", i)
            self.assertTrue(same, f'the view at {i} is not the cold analysis')
        for key in ['ArrowRight'] * 12 + ['ArrowLeft'] * 24:
            page.keyboard.press(key)
        page.evaluate(SETTLE)
        seen = page.evaluate(READ)
        self.assertEqual((seen['cold'], seen['appends'], seen['streams']), (0, 0, 0), 'a replay step ran the engine')
        self.assertEqual(page.errs, [])

    def test_kept_texts_follow_the_dataset_the_timeframe_and_the_language(self):
        """Event texts are kept per event. The same series one year earlier and 1000 higher: every id is equal, every text differs."""
        head, *lines = H.synthetic_csv(BARS).decode().split('\n')
        cells = [x.split(',') for x in lines]
        body = '\n'.join([head] + [','.join(['2024' + c[0][4:]] + [f'{float(v) + 1000:.2f}' for v in c[1:5]] + c[5:]) for c in cells]).encode()
        req = urllib.request.Request(SERVER.base + '/api/import?filename=other.csv&label=other&date_order=auto', data=body, method='POST',
                                     headers={'Content-Type': 'application/octet-stream'})
        other = json.load(urllib.request.urlopen(req, timeout=60))['dataset']['id']
        texts = """()=>['hero','events','auditList','feedPullback','feedMajorHigh','feedMajorLow'].map(i=>document.getElementById(i).innerHTML)"""
        audit = "document.getElementById('auditSection').open=true"

        def fresh(dataset, lang):
            ctx, page = H.open_page(BROWSER, SERVER.base, storage=f"localStorage.setItem('msas-ui-language','{lang}')")
            page.evaluate(audit)
            H.load_dataset(page, dataset, 300)
            got = page.evaluate(texts)
            ctx.close()
            return got
        page = self.open(300)
        page.evaluate(audit)
        want = {(d, l): fresh(d, l) for d in (DATASET, other) for l in ('en', 'vi')}
        self.assertEqual(len({json.dumps(v) for v in want.values()}), 4, 'the four cases must differ')
        for dataset, lang in ((DATASET, 'vi'), (DATASET, 'en'), (other, 'en'), (other, 'vi'), (DATASET, 'vi'), (other, 'vi'), (other, 'en')):
            H.load_dataset(page, dataset, 300)
            page.select_option('#languageSelect', lang)
            page.evaluate(SETTLE)
            self.assertEqual(page.evaluate(texts), want[dataset, lang], (dataset, lang))
        # A timeframe change keeps the dataset and replaces every candle; the way back shows the first texts again.
        frame = "([tf,i])=>{MSASStudio.pane.openFrame(tf);const s=document.getElementById('scrubber');s.value=String(i);s.dispatchEvent(new Event('input',{bubbles:true}));}"
        ctx, clean = H.open_page(BROWSER, SERVER.base)
        clean.evaluate(audit)
        H.load_dataset(clean, other, 0)
        clean.evaluate(frame, ['H1', 90])
        clean.evaluate(SETTLE)
        hourly = clean.evaluate(texts)
        ctx.close()
        self.assertNotEqual(hourly, want[other, 'en'])
        for tf, i, expected in (('H1', 90, hourly), ('M15', 300, want[other, 'en']), ('H1', 90, hourly)):
            page.evaluate(frame, [tf, i])
            page.evaluate(SETTLE)
            self.assertEqual(page.evaluate(texts), expected, tf)
        self.assertEqual(page.errs, [])

    def test_a_corrected_candle_updates_the_open_fvg_list(self):
        """A correction keeps the cursor, the counts and the FVG ids; the open list must still show the new gap."""
        page = self.open(BARS - 1)
        got = page.evaluate("""()=>{
          const sec=document.getElementById('fvgSection'),read=()=>document.getElementById('fvgList').innerHTML;sec.open=true;
          const rows=MSASStudio.snapshot().candles.map((c,index)=>({...c,index,revision:1})),visible=()=>MSASStudio.fvg().projection.visible;
          let n=rows.length;
          do MSASStudio.load({candles:rows.slice(0,n),dataset:{id:'live-test',filename:'x',live:true},meta:{timeframe:'M15',rows:n}});while(!visible().length&&--n>50);
          const before=read(),z=visible().at(-1),c=rows[z.at],ids=visible().map(x=>x.id).join(),d=(c.high-c.low)/20;
          const answer=MSASStudio.correct({...c,revision:2,...(z.direction==='up'?{low:c.low-d}:{high:c.high+d})}),after=read();
          const sameIds=ids===visible().map(x=>x.id).join();
          sec.dispatchEvent(new Event('toggle'));                      // draws the list again from nothing
          return {answer,sameIds,before,after,fresh:read()};}""")
        self.assertEqual((got['answer'], got['sameIds']), ('ok', True))
        self.assertNotEqual(got['before'], got['fresh'], 'the correction must change the listed gap')
        self.assertEqual(got['after'], got['fresh'], 'the list still shows the gap from before the correction')

    def test_a_held_cursor_never_sees_a_later_live_candle(self):
        """Range sync holds a live chart on its newest closed candle. 40 later candles close: what the cursor knows must not change."""
        page = self.open(0)
        got = page.evaluate("""()=>{
          for(const i of ['auditSection','fvgSection'])document.getElementById(i).open=true;
          const rows=MSASStudio.snapshot().candles.map((c,index)=>({...c,index,revision:1})),n=400;
          MSASStudio.load({candles:rows.slice(0,n),dataset:{id:'live:perf:X:M15',filename:'x',live:true},meta:{timeframe:'M15',interval_seconds:900,rows:n}});
          MSASStudio.pane.seek({cursor:n-1,right:n-1,count:null});
          const shown=()=>['hero','events','auditList','fvgList','feedMajorHigh','feedMajorLow','eventCount','auditCount'].map(i=>document.getElementById(i).innerHTML);
          const know=()=>{const s=MSASStudio.snapshot();return {current:s.current,analysis:JSON.stringify(s.analysis),shown:shown().join()};};
          const canon=v=>Array.isArray(v)?v.map(canon):v&&typeof v==='object'?Object.fromEntries(Object.keys(v).sort().map(k=>[k,canon(v[k])])):v;
          const r=__watch.engine[0](rows,n-1);r.advanced=__watch.engine[1](rows,n-1,r,MSASSettings.structure.policy());r.events=[...r.events,...r.advanced.events].sort((a,b)=>a.at-b.at);
          const cold=JSON.stringify(canon(r)),was=know(),leaks=[];
          for(let i=n;i<n+40;i++){
           if(MSASStudio.appendClosed(rows[i])!=='ok')throw Error('append '+i);
           const now=know();if(now.current!==n-1||now.shown!==was.shown||JSON.stringify(canon(JSON.parse(now.analysis)))!==cold)leaks.push(i);
          }
          return {leaks,start:JSON.stringify(canon(JSON.parse(was.analysis)))===cold};}""")
        self.assertEqual(got, {'leaks': [], 'start': True})

    def test_the_open_tooltip_shows_a_corrected_candle(self):
        page = self.open(300)
        page.evaluate("""()=>{const rows=MSASStudio.snapshot().candles.map((c,index)=>({...c,index,revision:1}));
          MSASStudio.load({candles:rows,dataset:{id:'live:perf:X:M15',filename:'x',live:true},meta:{timeframe:'M15',interval_seconds:900,rows:rows.length}});}""")
        page.evaluate(SETTLE)
        page.mouse.move(self.candle_x(BARS - 6), page.locator('#chart').bounding_box()['y'] + 220)
        page.evaluate(SETTLE)
        high = page.evaluate("()=>{const c=MSASStudio.snapshot().candles.at(-6);MSASStudio.correct({...c,revision:2,high:c.high+1.11});return (c.high+1.11).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2});}")
        page.evaluate(SETTLE)
        self.assertEqual(page.text_content('#highVal'), high)
        self.assertTrue(page.is_visible('#tooltip'))
        self.assertIn(high, page.text_content('#tooltip'))

    def test_the_crosshair_stays_with_a_resting_pointer_when_the_chart_moves(self):
        """The view scrolls or zooms under a pointer that does not move: line, tooltip and readout belong to the slot now under it; empty space has no tooltip."""
        page = self.open(400)
        y = page.locator('#chart').bounding_box()['y'] + 220
        state = """x=>{const v=MSASStudio.viewport(),b=document.getElementById('chart').getBoundingClientRect(),c=document.getElementById('crosshair'),t=document.getElementById('tooltip');
          const i=Math.floor((x-b.left-v.left)/v.step)+v.first,on=!c.hidden,tip=!t.classList.contains('hidden');
          const candle=i>=v.first&&i<v.first+v.count&&i<=v.current?MSASStudio.snapshot().candles[i]:null;
          return {on,tip,candle:!!candle,line:on?Math.abs(c.getBoundingClientRect().left+.5-(b.left+v.left+(i-v.first+.5)*v.step))<1:null,
           time:tip?t.textContent.includes(candle?.time.slice(0,16)):null,first:v.first,empty:v.first+v.count-1-v.current,
           high:Number(document.getElementById('highVal').textContent.replace(/,/g,''))===(candle||MSASStudio.snapshot().candles[v.current]).high};}"""
        for index in (400, 396):                                       # the newest candle at the right edge, then one inside
            page.keyboard.press('End')
            page.evaluate("i=>{const s=document.getElementById('scrubber');s.value=String(i);s.dispatchEvent(new Event('input',{bubbles:true}));}", 400)
            page.evaluate(SETTLE)
            x = self.candle_x(index)
            moved = set()
            for dx, dy in ((0, 0), (-240, 0), (-240, 0), (400, 0), (900, 0), (900, 0), (0, -100), (0, 100), (0, 100)):
                page.mouse.move(x, y)
                page.evaluate(SETTLE)
                if dx or dy:
                    page.mouse.wheel(dx, dy)
                    page.evaluate(SETTLE)
                s = page.evaluate(state, x)
                moved.add((s['first'], s['empty'] > 0))
                self.assertEqual((s['on'], s['tip']), (True, s['candle']), (index, dx, dy, s))
                self.assertNotIn(False, (s['line'], s['time'], s['high']), (index, dx, dy, s))
            self.assertGreater(len(moved), 3, moved)
        self.assertEqual(page.errs, [])

    CROSS = """()=>{const r=id=>{const e=document.getElementById(id);if(!e||e.hidden||!e.getClientRects().length)return null;const b=e.getBoundingClientRect();return {x:b.left,y:b.top,w:b.width,h:b.height,text:e.textContent};};
      const v=MSASStudio.viewport(),b=document.getElementById('chart').getBoundingClientRect();
      return {v:r('crosshair'),h:r('crossLine'),price:r('crossPrice'),time:r('crossTime'),tip:!document.getElementById('tooltip').classList.contains('hidden'),
       left:b.left+v.left,right:b.left+v.left+v.innerW,axis:b.left+v.left+v.innerW+v.gutter,edge:b.right,top:b.top+v.top,bottom:b.top+v.bottom,min:v.min,max:v.max,step:v.step,first:v.first,current:v.current,count:v.count};}"""

    def cross(self, x, y):
        self.page.mouse.move(x, y)
        self.page.evaluate(SETTLE)
        return self.page.evaluate(self.CROSS)

    def check_price(self, x, y):
        c = self.cross(x, y)
        self.assertTrue(c['v'] and c['h'] and c['price'], (x, y, c))
        self.assertAlmostEqual(c['h']['y'] + c['h']['h'] / 2, y, delta=1)
        self.assertAlmostEqual(c['h']['x'], c['left'], delta=1)
        self.assertAlmostEqual(c['h']['x'] + c['h']['w'], c['right'], delta=1)
        self.assertRegex(c['price']['text'], r'^-?[\d,]+\.\d\d$')           # two decimals, like the last-price badge of this file
        want = c['max'] - (y - c['top']) / (c['bottom'] - c['top']) * (c['max'] - c['min'])
        self.assertAlmostEqual(float(c['price']['text'].replace(',', '')), want, delta=(c['max'] - c['min']) / (c['bottom'] - c['top']) + .006)
        self.assertAlmostEqual(c['price']['y'] + c['price']['h'] / 2, y, delta=1.5)
        self.assertGreaterEqual(c['price']['x'], c['axis'])
        self.assertLessEqual(c['price']['x'] + c['price']['w'], c['edge'] + 1)
        return c

    def test_the_crosshair_reads_the_price_at_the_pointer(self):
        page = self.open(300)
        c = page.evaluate(self.CROSS)
        x = self.candle_x(280)
        heights = lambda c: (c['top'] + 1, (c['top'] + c['bottom']) / 2 + .4, c['bottom'] - 1)
        for y in heights(c):
            got = self.check_price(x, y)
            self.assertEqual(got['time']['text'], page.evaluate("()=>MSASStudio.snapshot().candles[280].time.slice(0,16).replace('T',' ')"))
            self.assertAlmostEqual(got['time']['x'] + got['time']['w'] / 2, x, delta=1.5)
        # manual price scale: a real drag on the price axis
        page.mouse.move(c['axis'] + 40, c['top'] + 200)
        page.mouse.down()
        page.mouse.move(c['axis'] + 40, c['top'] + 260, steps=5)
        page.mouse.up()
        m = page.evaluate(self.CROSS)
        self.assertTrue(page.evaluate('MSASStudio.viewport().yManual'))
        self.assertGreater(abs(m['max'] - c['max']), 1)
        for y in heights(m):
            self.check_price(x, y)
        # the scale changes under a resting pointer: the price follows without a pointer move
        before = page.evaluate(self.CROSS)['price']['text']
        page.keyboard.press('r')
        page.evaluate(SETTLE)
        after = page.evaluate(self.CROSS)
        self.assertNotEqual(after['price']['text'], before)
        # outside the plot: above, below, badge gutter, price axis
        self.assertGreater(c['axis'] - c['right'], 20)
        for px, py in ((x, c['top'] - 6), (x, c['bottom'] + 6), ((c['right'] + c['axis']) / 2, c['top'] + 90), (c['axis'] + 30, c['top'] + 90)):
            got = self.cross(px, py)
            self.assertEqual((got['v'], got['h'], got['price'], got['time'], got['tip']), (None, None, None, None, False), (px, py))
        # at the height of the last price the pointer's price is on top and readable; the taller last-price badge still shows around it
        last = page.evaluate('MSASStudio.snapshot().candles[300].close')
        a = page.evaluate(self.CROSS)
        got = self.check_price(x, a['top'] + (a['max'] - last) / (a['max'] - a['min']) * (a['bottom'] - a['top']))
        self.assertLessEqual(got['price']['h'], 18)
        # the switch
        page.keyboard.press('c')
        page.evaluate(SETTLE)
        got = page.evaluate(self.CROSS)
        self.assertEqual((got['v'], got['h'], got['price'], got['time']), (None,) * 4)
        self.assertEqual(page.errs, [])

    def test_the_crosshair_works_in_empty_future_space_and_goes_with_a_touch(self):
        page = self.open(BARS - 1)
        self.assertTrue(page.evaluate('MSASStudio.showFuture(12)'))
        page.evaluate(SETTLE)
        c = page.evaluate(self.CROSS)
        x = self.candle_x(BARS - 1 + 6)
        got = self.check_price(x + 1, c['top'] + 120)
        self.assertAlmostEqual(got['v']['x'] + .5, x, delta=1)
        self.assertFalse(got['tip'], 'a price box where there is no candle')
        ahead = page.evaluate("()=>{const s=MSASStudio.snapshot(),c=s.candles;const t=x=>Date.parse(x.time.slice(0,19).replace(' ','T')+'Z'),a=t(c.at(-1));"
                              "return new Date(a+6*(a-t(c.at(-2)))).toISOString().slice(0,16).replace('T',' ')}")
        self.assertEqual(got['time']['text'], ahead, 'the time of the empty slot itself')
        self.assertEqual(page.evaluate(READOUT), page.evaluate('()=>{const c=MSASStudio.snapshot().candles.at(-1);return [c.open,c.high,c.low,c.close];}'))
        cdp = self.ctx.new_cdp_session(page)
        self.check_price(self.candle_x(BARS - 9), c['top'] + 120)
        at = lambda dx: [{'x': x - 300 + dx, 'y': c['top'] + 140}]
        cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': at(0)})
        for dx in (10, 40, 80):
            cdp.send('Input.dispatchTouchEvent', {'type': 'touchMove', 'touchPoints': at(dx)})
            page.evaluate(SETTLE)
            got = page.evaluate(self.CROSS)
            self.assertEqual((got['v'], got['h'], got['price'], got['time'], got['tip']), (None, None, None, None, False), dx)
        cdp.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})
        self.assertEqual(page.errs, [])

    def test_a_synced_crosshair_shows_no_price_in_the_other_chart(self):
        state = json.dumps(json.dumps({'v': 1, 'layout': '2v', 'ratio': 50, 'sync': {'crosshair': True}, 'pane2': {'id': DATASET, 'tf': 'M15'}}))
        self.ctx, self.page = ctx, page = H.open_page(BROWSER, SERVER.base, w=1600, storage=f"localStorage.setItem('msas.layout.v1',{state})")
        self.addCleanup(ctx.close)
        H.load_dataset(page, DATASET, 300)
        page.wait_for_function("()=>{const w=document.getElementById('pane2').contentWindow;return w.MSASStudio?.viewport&&w.MSASStudio.viewport()?.rows>100&&MSASLayout.stats().got.source;}")
        other = next(f for f in page.frames if 'pane=2' in f.url)
        other.evaluate("()=>{const s=document.getElementById('scrubber');s.value='300';s.dispatchEvent(new Event('input',{bubbles:true}));}")
        self.check_price(self.candle_x(285), page.evaluate(self.CROSS)['top'] + 100)
        other.wait_for_function("()=>{const e=document.getElementById('syncCross');return e&&!e.hidden;}")
        got = other.evaluate(self.CROSS)
        self.assertEqual((got['v'], got['h'], got['price'], got['time']), (None,) * 4)

    def test_a_second_tab_revalidates_the_static_files(self):
        ctx = BROWSER.new_context()
        self.addCleanup(ctx.close)
        for _ in range(2):
            page = ctx.new_page()
            cdp = ctx.new_cdp_session(page)
            cdp.send('Network.enable')
            codes = []
            cdp.on('Network.responseReceivedExtraInfo', lambda e, c=codes: c.append(e['statusCode']))
            page.goto(SERVER.base + '/', wait_until='networkidle')
        files = page.evaluate("performance.getEntriesByType('resource').filter(e=>/\\.(js|css)$/.test(e.name)).length")
        self.assertGreater(files, 10)
        self.assertEqual(codes.count(304), files + 1, codes)           # the page itself too; the API replies stay 200 / no-store

    def test_a_step_costs_less_than_one_analysis(self):
        page = self.open(BARS - 60)
        ratio = page.evaluate("""()=>{const C=MSASStudio.snapshot().candles,mid=a=>a.sort((x,y)=>x-y)[a.length>>1],steps=[],cold=[];
          for(let k=0;k<21;k++){let t=performance.now();document.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowRight'}));steps.push(performance.now()-t);
           const i=C.length-60+k;t=performance.now();const r=__watch.engine[0](C,i);__watch.engine[1](C,i,r);cold.push(performance.now()-t);}
          return mid(steps)/mid(cold);}""")
        self.assertLess(ratio, .6, 'a replay step costs as much as analysing the prefix again')

    def test_two_thousand_steps_do_not_leak(self):
        page = self.open(100)
        page.wait_for_function('n=>__watch.appends===n', arg=BARS)
        cdp = self.ctx.new_cdp_session(page)
        cdp.send('Performance.enable')

        def used():
            for _ in range(3):
                cdp.send('HeapProfiler.collectGarbage')
            m = {x['name']: x['value'] for x in cdp.send('Performance.getMetrics')['metrics']}
            return m['JSHeapUsedSize'] / 1e6, m['Nodes']
        run = """async n=>{const go=k=>document.dispatchEvent(new KeyboardEvent('keydown',{key:k}));
          for(let i=0;i<n;i++){go(i%800<400?'ArrowRight':'ArrowLeft');if(i%20===0)await new Promise(r=>requestAnimationFrame(r));}
          await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));}"""
        page.evaluate(run, 800)                                        # fills the caches that are kept on purpose (event texts)
        heap, nodes = used()
        page.evaluate(run, 2000)
        heap2, nodes2 = used()
        self.assertLess(heap2 - heap, 3, f'heap {heap:.1f} -> {heap2:.1f} MB')
        self.assertLess(nodes2 - nodes, 300, f'DOM nodes {nodes} -> {nodes2}')


if __name__ == '__main__':
    unittest.main()
