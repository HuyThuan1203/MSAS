#!/usr/bin/env python3
"""V7.1 G2 replay render parity: canonical engine timeline == what the chart DRAWS.

Real Chromium (Playwright), real server (app/server.py, uploads in a temp
DATA_DIR, real-time off), the four approved datasets in OFFLINE REPLAY plus a
synthetic coincident C+B fixture. At every closed prefix, forward and then
backward (stale cache), the canvas calls on #chart are recorded
(beginPath/moveTo/lineTo/arc/stroke/fillText) and compared with an oracle that
recomputes, from a cold engine run on rows[0..i] and the chart's own layout
constants, exactly what must be drawn:

  * MH/ML and iSH/iSL lines: stroke colour, start x at the pivot, y at the price, label text;
  * MH/ML pivot markers at the pivot candle;
  * NO swing polyline and NO swing markers / HH-HL-LH-LL labels (the Structure feature was removed from the chart, UI-04;
    the engine still computes the swings: the cold analysis is compared in full);
  * the ONE active Major reversal (owner decision, feedback UI-05 / LOG-01): the oracle picks the newest S+ / B event with at<=i itself
    (independently of static/reversal_projection.js) and requires exactly ONE annotation: a thin line at y == yAt(level) (data-to-pixel,
    never offset) from the start candle (clamped to the left edge) to the end of the candle area, in the direction colour, plus ONE
    badge 'MSS ↓' with '45,205.00' in the row below, on the price axis; no C label, no previous reversal, nothing when none is active;
  * the studio's visible analysis object == cold analysis (no stale cache).

Negative controls prove the comparison rejects a stale MH and a dropped label.
Prints one PASS/FAIL line per dataset. Exit 1 on any failure.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread

ROOT = Path(__file__).resolve().parents[2]
TMP = tempfile.mkdtemp(prefix='msas-g2-')
os.environ['DATA_DIR'] = TMP
os.environ.pop('MSAS_REALTIME', None)
sys.path.insert(0, str(ROOT / 'app'))
import server  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

TRACE = r"""
window.__g2={ops:[],path:[]};
(()=>{const P=CanvasRenderingContext2D.prototype,G=window.__g2;
 const wrap=(n,f)=>{const o=P[n];P[n]=function(...a){if(this.canvas&&this.canvas.id==='chart')f(this,a);return o.apply(this,a);};};
 wrap('clearRect',()=>{G.ops=[];G.path=[];});
 wrap('beginPath',()=>{G.path=[];});
 wrap('moveTo',(c,a)=>G.path.push(['M',a[0],a[1]]));
 wrap('lineTo',(c,a)=>G.path.push(['L',a[0],a[1]]));
 wrap('arc',(c,a)=>{G.path.push(['A',a[0],a[1],a[2]]);G.ops.push(['arc',a[0],a[1],a[2],String(c.strokeStyle)]);});
 wrap('stroke',c=>G.ops.push(['stroke',String(c.strokeStyle),c.lineWidth,G.path.slice()]));
 wrap('fillText',(c,a)=>G.ops.push(['text',String(a[0]),a[1],a[2]]));
})();
"""

# Oracle: cold engine run + the chart's documented layout (static/studio.js draw()).
ORACLE = r"""i=>{
 const S=MSASStudio.snapshot(),rows=S.candles.slice(0,i+1);
 const b=MarketStructureEngine.analyzePrefix(rows,i);
 b.advanced=AdvancedStructureEngine.analyzeAdvancedPrefix(rows,i,b,MSASSettings.structure.policy());   // the structure policy the page runs with (Feedback 3)
 b.events=[...b.events,...b.advanced.events].sort((x,y)=>x.at-y.at);
 const canon=v=>Array.isArray(v)?v.map(canon):v&&typeof v==='object'?Object.fromEntries(Object.keys(v).sort().map(k=>[k,canon(v[k])])):v;
 const r=document.getElementById('chart').getBoundingClientRect(),w=r.width,h=r.height,L=S.layers;
 // Feedback 6, A: one rule at every width. The axis has room for ten characters (every price of the bundled data is shorter): gap 6 + pad 4 + text + pad 4 + end 4.
 const pen=document.createElement('canvas').getContext('2d');pen.font='bold 11px ui-monospace, monospace';
 const left=12+(window.MSASDraw?.gutter()||0),right=Math.ceil(pen.measureText('0'.repeat(10)).width)+18,top=37,bottom=h-52,innerW=w-left-right,innerH=bottom-top;
 const count=40,first=Math.max(0,i-count+1),step=innerW/count;   // the slot count is the zoom level (40 by default), never the history length
 const xAt=k=>left+(k-first+.5)*step;
 let lo=Infinity,hi=-Infinity;for(let k=Math.max(0,i-79);k<=i;k++){lo=Math.min(lo,rows[k].low);hi=Math.max(hi,rows[k].high);}
 const s=hi-lo,min=lo-s*.14,max=hi+s*.14,yAt=v=>top+(max-v)/(max-min)*innerH;
 const ex=b.advanced.external,inn=b.advanced.internal,lines=[],used=[];
 const want=[L.mhml&&['MH',ex.majorHigh,'#1c529a',true],L.mhml&&['ML',ex.majorLow,'#00745a',true],
  L.internal&&['iSH',inn.protectedHigh||inn.internalHigh,'#926029',false],L.internal&&['iSL',inn.protectedLow||inn.internalLow,'#926029',false]];
 for(const m of want){if(!m||!m[1])continue;const y=yAt(m[1].price);if(y<top||y>bottom)continue;
  if(!m[3]&&used.some(v=>Math.abs(v-y)<13))continue;used.push(y);
  lines.push({label:m[0],price:m[1].price,color:m[2],x1:Math.max(left,xAt(m[1].index)),x2:left+innerW,y});}
 const majors=L.mhml?[ex.majorHigh,ex.majorLow].filter(Boolean).filter(p=>p.index>=first&&p.index<first+count)
   .map(p=>({x:xAt(p.index),y:yAt(p.price),label:(p.type==='SH'?'MH':'ML')})):[];
 const poly=null;   // UI-04: the zig-zag is no longer drawn
 const markers=[];  // UI-04: no swing markers / pivot labels
 // ---- the single active reversal, selected here without static/reversal_projection.js: the newest CONFIRMED external S+ only (Feedback 2: B / C / Internal are audit-only)
 const REV={major_reversal:['S+','MSS',2,'brokenLevel']},fmt=n=>Number(n).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:6});
 let best=null;
 b.advanced.events.forEach((e,pos)=>{
  if(!REV[e.kind]||e.layer!=='external'||e.data.confirmed!==true||e.at>i)return;
  const q=Number(String(e.id).split(':').pop()),key=[e.at,REV[e.kind][2],Number.isInteger(q)?q:pos];
  if(!best||key[0]>best.key[0]||(key[0]===best.key[0]&&(key[1]>best.key[1]||(key[1]===best.key[1]&&key[2]>best.key[2]))))best={e,key};
 });
 let rev=null;
 if(L.reversal&&best){
  const e=best.e,r=REV[e.kind],d=e.data,level=d[r[3]],m=/^(SH|SL)-(\d+)$/.exec(String(d.majorPivotId||''));
  const ls=m?Number(m[2]):e.at;
  // the FVG that supports this S+ is shown only when its zone is display-eligible (static/fvg_projection.js; its own rules are fixture-tested)
  const FV=window.MsasFvgProjection.projectVisibleFvgs({fvgs:b.advanced.fvgs,candles:rows,external:b.advanced.external,cursor:i,roleChanges:b.advanced.roleChanges});
  const y=yAt(level),on=y>=top&&y<=bottom,up=d.direction==='up',f=d.fvg,fz=f&&FV.visible.find(z=>z.at===f.at&&z.direction===f.direction);
  rev={id:e.id,kind:e.kind,at:e.at,level,y,on,up,color:up?'#047760':'#b73c52',lw:e.kind==='major_reversal'?2:1.5,x1:Math.max(left,xAt(ls)),x2:left+innerW,
    clamped:xAt(ls)<left,hiddenRight:ls>first+count-1,
    head:(on?'':y<top?'▲ ':'▼ ')+r[1]+' '+(up?'↑':'↓'),price:L.priceLabels?fmt(level):'',base:r[1]+' '+(up?'↑':'↓')+(L.priceLabels?' '+fmt(level):''),fvg:fz&&L.fvg?'· FVG+':''};
 }
 return {visible:JSON.stringify(canon(S.analysis))===JSON.stringify(canon(b)),current:S.current,lines,majors,poly,markers,rev,gutterX:left+innerW+6,ann:MSASStudio.annotation(),
   ops:window.__g2.ops,banner:document.getElementById('chartSignal').textContent,
   dom:['majorHighValue','majorLowValue','internalHighValue','internalLowValue'].map(id=>document.getElementById(id).textContent)};
}"""

EPS = 1e-6
near = lambda a, b: abs(a - b) < EPS


def check(o, i, where):
    """Return a list of mismatch strings (empty == parity)."""
    bad = []
    ops = o['ops']
    strokes = [x for x in ops if x[0] == 'stroke']
    texts = [x for x in ops if x[0] == 'text']
    arcs = [x for x in ops if x[0] == 'arc']
    if o['current'] != i:
        bad.append(f'current {o["current"]} != {i}')
    if not o['visible']:
        bad.append('studio analysis != cold analysis (stale)')
    drawn_levels = {t[1] for t in texts if t[1] in ('MH', 'ML', 'iSH', 'iSL')}
    below = lambda t: texts[texts.index(t) + 1][1] if t in texts[:-1] else ''      # a label on the axis: its name, then its price in the next row
    for ln in o['lines']:
        seg = [s for s in strokes if s[1] == ln['color'] and len(s[3]) == 2 and s[3][0][0] == 'M'
               and near(s[3][0][1], ln['x1']) and near(s[3][0][2], ln['y']) and near(s[3][1][1], ln['x2']) and near(s[3][1][2], ln['y'])]
        if not seg:
            bad.append(f'{ln["label"]} line {ln["price"]} not drawn at pivot/price')
        lab = [t for t in texts if t[1] == ln['label']]
        if len(lab) != 1 or lab[0][2] < o['gutterX'] or str(ln['price']).rstrip('0').rstrip('.') not in below(lab[0]).replace(',', ''):
            bad.append(f'{ln["label"]} label {[t[1] for t in lab]} for {ln["price"]}')
    extra = drawn_levels - {ln['label'] for ln in o['lines']}
    if extra:
        bad.append(f'unexpected level lines {sorted(extra)}')
    for m in o['majors']:
        if not any(near(a[1], m['x']) and near(a[2], m['y']) and near(a[3], 5.4) for a in arcs):
            bad.append(f'{m["label"]} pivot marker missing')
    # G5 F1: the pivot keeps its ring; its text lives ONLY in the badge on the axis (checked above), so no second 'MH · price' pill is drawn.
    if sum(1 for t in texts if ' · ' in t[1] and t[1].split(' · ')[0] in ('MH', 'ML')) != 0:
        bad.append('MH/ML pivot marker label count')
    # UI-04: the Structure feature is gone: no zig-zag polyline, no swing node markers, no HH/HL/LH/LL/SH/SL labels.
    if any(s[1] == '#265dd4' for s in strokes):
        bad.append('swing polyline drawn (the Structure zig-zag was removed)')
    small = [a for a in arcs if near(a[3], 4.3) or near(a[3], 3.4)]
    if small:
        bad.append(f'{len(small)} swing node markers drawn (removed with the Structure feature)')
    pivots = [t[1] for t in texts if t[1] in ('SH', 'SL', 'HH', 'HL', 'LH', 'LL', 'SH?', 'SL?')]
    if pivots:
        bad.append(f'pivot labels drawn {pivots}')
    rev = o['rev']
    # exactly ONE reversal annotation: one badge text (never a C label, never a previous reversal), one line at the exact level
    rev_texts = [t for t in texts if re.match(r'([▲▼] )?(MSS|CISD) ', t[1])]
    if rev is None:
        if rev_texts:
            bad.append(f'reversal text drawn with no active reversal: {[t[1] for t in rev_texts]}')
        if o['ann'] is not None:
            bad.append('annotation state present with no active reversal')
    else:
        said = [(t[1], below(t) if rev['price'] else '') for t in rev_texts]
        if said != [(rev['head'], rev['price'])]:
            bad.append(f'reversal badge text {said} != {[(rev["head"], rev["price"])]}')
        for t in rev_texts:
            if t[2] < o['gutterX']:
                bad.append(f'reversal badge text at x={t[2]} is not on the axis (>= {o["gutterX"]})')
        lines = [s for s in strokes if s[1] == rev['color'] and len(s[3]) == 2 and s[3][0][0] == 'M' and s[2] == rev['lw']
                 and abs(s[3][0][2] - s[3][1][2]) < EPS]
        if rev['on'] and not rev['hiddenRight']:
            want = [s for s in lines if near(s[3][0][1], rev['x1']) and near(s[3][0][2], rev['y']) and near(s[3][1][1], rev['x2'])]
            if len(want) != 1 or len(lines) != 1:
                bad.append(f'reversal line: {len(want)} at (x1={rev["x1"]}, y={rev["y"]}, x2={rev["x2"]}), {len(lines)} candidate lines {[s[3] for s in lines]}')
            ann = o['ann']
            if not ann or ann['state'] != 'drawn' or not near(ann['y'], rev['y']) or ann['id'] != rev['id']:
                bad.append(f'annotation hook {ann and (ann["state"], ann["y"], ann["id"])} != drawn y={rev["y"]} {rev["id"]}')
        elif lines:
            bad.append(f'reversal line drawn although its level is outside the plot / view: {[s[3] for s in lines]}')
        if rev['fvg'] and sum(1 for t in texts if t[1] == rev['fvg']) < 1:
            bad.append(f'FVG suffix {rev["fvg"]} missing')
    want_banner = (rev['base'] + (' ' + rev['fvg'] if rev['fvg'] else '')) if rev and rev['at'] == i else ''
    if o['banner'] != want_banner:
        bad.append(f'banner {o["banner"]!r} != {want_banner!r}')
    return [f'{where} @{i}: {b}' for b in bad]


def rounded(v):
    if isinstance(v, float):
        return round(v, 4)
    if isinstance(v, list):
        return [rounded(x) for x in v]
    if isinstance(v, dict):
        return {k: rounded(x) for k, x in v.items()}
    return v


def frame(page):
    page.evaluate('new Promise(d=>requestAnimationFrame(()=>requestAnimationFrame(()=>d(1))))')


def goto(page, i):
    page.locator('#scrubber').fill(str(i))
    page.locator('#scrubber').dispatch_event('input')
    frame(page)


def sweep(page, n, where, stats):
    fails = []
    order = list(range(n)) + list(range(n - 1, -1, -1))
    seen_signals = set()
    prev = None
    for i in order:
        goto(page, i)
        o = page.evaluate(ORACLE, i)
        fails += check(o, i, where)
        stats['frames'] += 1
        if o['rev']:
            seen_signals.add(o['rev']['id'])
        # Delayed-frame control: the previous prefix's drawing must NOT pass for this prefix
        # whenever the canonical structure (levels, swing path, markers, signals) changed.
        if prev is not None:
            key = lambda x: json.dumps(rounded([x['lines'], x['poly'], x['markers'], x['rev'], x['majors']]))
            if key(prev) != key(o):
                if not check({**o, 'ops': prev['ops']}, i, 'neg'):
                    diff = [k for k in ('lines', 'poly', 'markers', 'rev', 'majors') if json.dumps(prev[k]) != json.dumps(o[k])]
                    fails.append(f'{where} @{i}: a stale frame from the previous prefix passed the checker; changed {diff}: '
                                 f'{[(prev[k], o[k]) for k in diff]}')
                stats['stale_frames_rejected'] += 1
        prev = o
        # Negative controls, once per sweep, on a frame that has an MH and a signal label.
        if not stats.get('neg_' + where) and o['lines'] and o['rev'] and o['rev']['on']:
            stale = json.loads(json.dumps(o))
            stale['lines'][0]['price'] += 1.0
            stale['lines'][0]['y'] += 3.0
            dropped = json.loads(json.dumps(o))
            dropped['ops'] = [x for x in dropped['ops'] if not (x[0] == 'text' and x[1] == o['rev']['head'])]
            shifted = json.loads(json.dumps(o))   # the annotation line drawn 3 px off its level (e.g. offset to dodge a label) must be rejected
            shifted['rev']['y'] += 3.0
            twice = json.loads(json.dumps(o))     # a second (previous) reversal badge must be rejected
            twice['ops'] = twice['ops'] + [['text', 'MSS ↓', twice['gutterX'], 50], ['text', '1.00', twice['gutterX'], 62]]
            assert all(check(x, i, 'neg') for x in (stale, dropped, shifted, twice)), 'negative control escaped'
            stats['neg_' + where] = True
            stats['negatives'] += 4
    return fails, seen_signals


# Synthetic up-down-up (tests/test_fb_fixtures.js upDownUp): S+ down @12, B up @14, S+ up @15, B down @17 -> the active reversal must
# alternate through exactly these four, one at a time. (O, H, L, C); not market data.
CB = [(100, 101, 99, 100), (100, 100.5, 95, 96), (96, 104, 96, 103), (103, 110, 102, 109), (109, 111, 105, 106), (106, 107, 100, 101),
      (101, 102, 98, 99), (99, 106, 99, 105), (105, 116, 104, 115), (115, 118, 113, 114), (114, 115, 108, 109), (109, 110, 104, 105),
      (105, 106, 96, 97), (97, 105, 96.5, 104), (104, 112, 103, 111), (111, 120, 110, 119), (119, 119.5, 112, 113), (113, 114, 108, 109)]


def main():
    stats = {'frames': 0, 'negatives': 0, 'stale_frames_rejected': 0}
    results = []
    exe = os.getenv('MSAS_BROWSER_EXECUTABLE') or None
    class Quiet(server.Handler):
        def log_message(self, *a):
            pass
    with ThreadingHTTPServer(('127.0.0.1', 0), Quiet) as http, sync_playwright() as p:
        Thread(target=http.serve_forever, daemon=True).start()
        browser = p.chromium.launch(executable_path=exe)
        try:
            page = browser.new_page(viewport={'width': 1500, 'height': 920}, reduced_motion='reduce')
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.add_init_script(TRACE)
            # The compact first-install view hides most layers; the parity oracle checks EVERY layer, so seed the full view
            # as an explicit (stored) user choice, exactly what a user of the Full analysis preset has.
            page.add_init_script("localStorage.setItem('msas.prefs.v1',JSON.stringify({v:3,layers:{mhml:true,internal:true,fvg:true,fvgZones:false,inside:true,raw:false,reversal:true,volume:false,priceLabels:true,drawTools:true,advancedPanels:true}}))")
            page.set_default_timeout(10000)
            page.goto(f'http://127.0.0.1:{http.server_port}/?diagnostics=1')
            page.wait_for_function("document.querySelector('#datasetSelect option') && window.MSASStudio?.snapshot")
            for ds in ['btcusd-sample', 'xauusd-sample', 'btcusd-20250618', 'xauusd-20250618']:
                page.select_option('#datasetSelect', ds)
                page.wait_for_function("id=>MSASStudio.datasetId()===id&&!document.getElementById('datasetSelect').disabled", arg=ds)
                n = page.evaluate('MSASStudio.snapshot().candles.length')
                fails, sig = sweep(page, n, ds, stats)
                results.append((ds, n, fails, sorted(sig)))
                if ds == 'xauusd-sample':
                    goto(page, 24)
                    pinned = page.evaluate("['majorDirection','majorHighValue','majorLowValue'].map(i=>document.getElementById(i).textContent)")
                    print('XAU40 25/40 chart readout', pinned, flush=True)
                    if pinned != ['DOWN', '4,001.50', '3,991.00']:   # Feedback 3 default (pullback 20-40 %); V7.1 / filter open showed 3,996.50
                        fails.append(f'XAU40 25/40 readout {pinned}')
                if ds == 'xauusd-20250618':
                    goto(page, n - 1)
                    pinned = page.evaluate("['majorDirection','majorHighValue','majorLowValue'].map(i=>document.getElementById(i).textContent)")
                    print('XAU48 final chart readout', pinned, flush=True)
                    if pinned != ['UP', '3,396.648', '3,378.745']:   # delta 43.6 % at index 35 is too deep: ML 3,378.745, no S+ at 37
                        fails.append(f'XAU48 final readout {pinned}')
            # Synthetic coincident C+B (same fixture as scripts/v6_browser_parity.py), in REPLAY mode. Feedback 3: this hand-built fixture pins
            # the V7.1 Major selection (S+ down @12, S+ up @15), so it runs with the pullback filter open (0-200 %); reset afterwards.
            page.evaluate("MSASSettings.structure.set(0,200)")
            rows = [{'index': k, 'time': f'2026-12-01T00:{k:02d}:00Z', 'open': o, 'high': h, 'low': l, 'close': c, 'volume': None}
                    for k, (o, h, l, c) in enumerate(CB)]
            page.evaluate("rows=>MSASStudio.load({dataset:{id:'g2-cb',filename:'g2-cb.csv',builtin:true},meta:{timeframe:'M1',rows:rows.length},warnings:[],candles:rows})", rows)
            fails, sig = sweep(page, len(rows), 'synthetic-up-down-up', stats)
            if sig != {'major_reversal:12:1', 'major_reversal:15:4'}:   # Feedback 2: the B on 14 / 17 never becomes active
                fails.append(f'synthetic-up-down-up: active reversals seen {sorted(sig)}')
            last = page.evaluate(ORACLE, len(rows) - 1)
            if not last['rev'] or last['rev']['id'] != 'major_reversal:15:4' or not last['rev']['up']:
                fails.append(f'synthetic-up-down-up: final active reversal {last["rev"]}')
            # EN/VI: the badge is a language-independent token; the layer toggle removes the annotation entirely and restores it.
            page.select_option('#languageSelect', 'vi')
            goto(page, len(rows) - 1)
            fails += check(page.evaluate(ORACLE, len(rows) - 1), len(rows) - 1, 'synthetic vi')
            page.evaluate("document.getElementById('toggleReversal').click()")
            goto(page, len(rows) - 1)
            o = page.evaluate(ORACLE, len(rows) - 1)
            fails += check(o, len(rows) - 1, 'synthetic vi reversal-layer-off')
            if o['rev'] is not None:
                fails.append('reversal layer off but the oracle still expects an annotation')
            page.evaluate("document.getElementById('toggleReversal').click()")
            goto(page, len(rows) - 1)
            fails += check(page.evaluate(ORACLE, len(rows) - 1), len(rows) - 1, 'synthetic vi reversal-layer-on')
            stats['frames'] += 3
            page.select_option('#languageSelect', 'en')
            page.evaluate("MSASSettings.structure.reset()")
            results.append(('synthetic-up-down-up', len(rows), fails, sorted(sig)))
            if errors:
                results.append(('page-errors', 0, errors, []))
        finally:
            browser.close()
            http.shutdown()
    ok = True
    for name, n, fails, sig in results:
        ok &= not fails
        print(f'{"PASS" if not fails else "FAIL"} {name}: {n} bars, signals {sig}', flush=True)
        for f in fails[:12]:
            print('   ', f, flush=True)
        if len(fails) > 12:
            print(f'    ... {len(fails) - 12} more', flush=True)
    print(f'frames checked {stats["frames"]}, negative controls {stats["negatives"]}, '
          f'stale previous-prefix frames rejected {stats["stale_frames_rejected"]}', flush=True)
    shutil.rmtree(TMP, ignore_errors=True)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
