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
  * the swing polyline = analysis.confirmed (every vertex), swing markers for every
    confirmed/pending swing in view (latest accepted pivots, no stale or future ones);
  * MSS S+ / MSS C / CISD B labels: one per event with at<=i in view, anchored at the
    closed event candle, coincident labels never overlap, none from the future;
  * the studio's visible analysis object == cold analysis (no stale cache).

Negative controls prove the comparison rejects a stale MH and a dropped label.
Prints one PASS/FAIL line per dataset. Exit 1 on any failure.
"""
from __future__ import annotations

import json
import os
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
 b.advanced=AdvancedStructureEngine.analyzeAdvancedPrefix(rows,i,b);
 b.events=[...b.events,...b.advanced.events].sort((x,y)=>x.at-y.at);
 const canon=v=>Array.isArray(v)?v.map(canon):v&&typeof v==='object'?Object.fromEntries(Object.keys(v).sort().map(k=>[k,canon(v[k])])):v;
 const r=document.getElementById('chart').getBoundingClientRect(),w=r.width,h=r.height,L=S.layers;
 const left=(w<480?17:27)+(window.MSASDraw?.gutter(w)||0),right=w<480?74:92,top=37,bottom=h-52,innerW=w-left-right,innerH=bottom-top;
 const count=40,first=Math.max(0,i-count+1),step=innerW/count;   // the slot count is the zoom level (40 by default), never the history length
 const xAt=k=>left+(k-first+.5)*step;
 let lo=Infinity,hi=-Infinity;for(let k=Math.max(0,i-79);k<=i;k++){lo=Math.min(lo,rows[k].low);hi=Math.max(hi,rows[k].high);}
 const s=Math.max(1,hi-lo),min=lo-s*.14,max=hi+s*.14,yAt=v=>top+(max-v)/(max-min)*innerH;
 const ex=b.advanced.external,inn=b.advanced.internal,lines=[],used=[];
 const want=[L.mhml&&['MH',ex.majorHigh,'#1c529a',true],L.mhml&&['ML',ex.majorLow,'#00745a',true],
  L.internal&&['iSH',inn.protectedHigh||inn.internalHigh,'#926029',false],L.internal&&['iSL',inn.protectedLow||inn.internalLow,'#926029',false]];
 for(const m of want){if(!m||!m[1])continue;const y=yAt(m[1].price);if(y<top||y>bottom)continue;
  if(!m[3]&&used.some(v=>Math.abs(v-y)<13))continue;used.push(y);
  lines.push({label:m[0],price:m[1].price,color:m[2],x1:Math.max(left,xAt(m[1].index)),x2:left+innerW,y});}
 const majors=L.mhml?[ex.majorHigh,ex.majorLow].filter(Boolean).filter(p=>p.index>=first&&p.index<first+count)
   .map(p=>({x:xAt(p.index),y:yAt(p.price),label:(p.type==='SH'?'MH':'ML')})):[];
 const poly=L.swings&&b.confirmed.length>1?b.confirmed.map(n=>[xAt(n.index),yAt(n.price)]):null;
 const ids=L.mhml?[ex.majorHigh?.id,ex.majorLow?.id]:[];
 const markers=L.swings?b.swings.filter(q=>q.index>=first&&q.index<first+count&&['confirmed','pending'].includes(q.structStatus)&&!ids.includes(q.id))
   .map(q=>({x:xAt(q.index),y:yAt(q.price),r:q.structStatus==='confirmed'?4.3:3.4,text:q.structStatus==='confirmed'?(q.comp||q.type):q.type+'?'})):[];
 const K={major_reversal:'MSS S+',mss_weak:'MSS C',cisd:'CISD B'};
 const signals=b.advanced.events.filter(e=>K[e.kind]&&L[e.kind]&&e.at<=i&&e.at>=first&&e.at<first+count).map(e=>{
   const f=e.data?.fvg,up=e.data?.direction==='up',c=rows[e.at];
   return {at:e.at,kind:e.kind,x:xAt(e.at),anchorY:Math.max(top,Math.min(bottom,yAt(up?c.low:c.high))),
     text:K[e.kind]+(up?' ↑':' ↓')+(f&&L.fvg?' · FVG'+(f.strength==='strong'?'+':'−'):'')};});
 return {visible:JSON.stringify(canon(S.analysis))===JSON.stringify(canon(b)),current:S.current,lines,majors,poly,markers,signals,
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
    drawn_levels = {t[1].split(' ')[0] for t in texts if t[1].split(' ')[0] in ('MH', 'ML', 'iSH', 'iSL') and ' · ' not in t[1]}
    for ln in o['lines']:
        seg = [s for s in strokes if s[1] == ln['color'] and len(s[3]) == 2 and s[3][0][0] == 'M'
               and near(s[3][0][1], ln['x1']) and near(s[3][0][2], ln['y']) and near(s[3][1][1], ln['x2']) and near(s[3][1][2], ln['y'])]
        if not seg:
            bad.append(f'{ln["label"]} line {ln["price"]} not drawn at pivot/price')
        lab = [t for t in texts if t[1].startswith(ln['label'] + ' ') and ' · ' not in t[1]]
        if len(lab) != 1 or str(ln['price']).rstrip('0').rstrip('.') not in lab[0][1].replace(',', ''):
            bad.append(f'{ln["label"]} label {[t[1] for t in lab]} for {ln["price"]}')
    extra = drawn_levels - {ln['label'] for ln in o['lines']}
    if extra:
        bad.append(f'unexpected level lines {sorted(extra)}')
    for m in o['majors']:
        if not any(near(a[1], m['x']) and near(a[2], m['y']) and near(a[3], 5.4) for a in arcs):
            bad.append(f'{m["label"]} pivot marker missing')
    if sum(1 for t in texts if ' · ' in t[1] and t[1].split(' · ')[0] in ('MH', 'ML')) != len(o['majors']):
        bad.append('MH/ML pivot marker label count')
    poly = [s for s in strokes if s[1] == '#265dd4']
    if o['poly'] is None:
        if poly:
            bad.append('swing polyline drawn without two confirmed pivots')
    else:
        pts = [[p[1], p[2]] for p in poly[0][3]] if len(poly) == 1 else None
        if pts is None or len(pts) != len(o['poly']) or not all(near(a[0], b[0]) and near(a[1], b[1]) for a, b in zip(pts, o['poly'])):
            bad.append(f'swing polyline != confirmed pivots ({len(o["poly"])} expected, got {None if pts is None else len(pts)})')
    small = [a for a in arcs if near(a[3], 4.3) or near(a[3], 3.4)]
    if len(small) != len(o['markers']) or not all(any(near(a[1], m['x']) and near(a[2], m['y']) and near(a[3], m['r']) for a in small) for m in o['markers']):
        bad.append(f'swing markers {len(small)} != {len(o["markers"])} accepted/pending in view')
    for m in o['markers']:
        if not any(t[1] == m['text'] for t in texts):
            bad.append(f'swing label {m["text"]} missing')
    sig_texts = [t for t in texts if t[1].startswith(('MSS S+', 'MSS C', 'CISD B'))]
    want = sorted(s['text'] for s in o['signals'])
    if sorted(t[1] for t in sig_texts) != want:
        bad.append(f'signal labels {sorted(t[1] for t in sig_texts)} != {want}')
    for s in o['signals']:
        if not any(len(x[3]) == 2 and near(x[3][1][1], s['x']) and near(x[3][1][2], s['anchorY']) for x in strokes):
            bad.append(f'{s["text"]}@{s["at"]} connector not anchored at its closed candle')
    boxes = [(t[2], t[3]) for t in sig_texts]
    for a in range(len(boxes)):
        for c in range(a + 1, len(boxes)):
            if abs(boxes[a][0] - boxes[c][0]) < 1 and abs(boxes[a][1] - boxes[c][1]) < 22:
                bad.append('coincident signal labels overlap')
    now = [s['text'] for s in o['signals'] if s['at'] == i]
    if sorted(x for x in o['banner'].split('  /  ') if x) != sorted(now):
        bad.append(f'banner {o["banner"]!r} != {now}')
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
        for s in o['signals']:
            seen_signals.add((s['kind'], s['at']))
        # Delayed-frame control: the previous prefix's drawing must NOT pass for this prefix
        # whenever the canonical structure (levels, swing path, markers, signals) changed.
        if prev is not None:
            key = lambda x: json.dumps(rounded([x['lines'], x['poly'], x['markers'], x['signals'], x['majors']]))
            if key(prev) != key(o):
                if not check({**o, 'ops': prev['ops']}, i, 'neg'):
                    diff = [k for k in ('lines', 'poly', 'markers', 'signals', 'majors') if json.dumps(prev[k]) != json.dumps(o[k])]
                    fails.append(f'{where} @{i}: a stale frame from the previous prefix passed the checker; changed {diff}: '
                                 f'{[(prev[k], o[k]) for k in diff]}')
                stats['stale_frames_rejected'] += 1
        prev = o
        # Negative controls, once per sweep, on a frame that has an MH and a signal label.
        if not stats.get('neg_' + where) and o['lines'] and o['signals']:
            stale = json.loads(json.dumps(o))
            stale['lines'][0]['price'] += 1.0
            stale['lines'][0]['y'] += 3.0
            dropped = json.loads(json.dumps(o))
            dropped['ops'] = [x for x in dropped['ops'] if not (x[0] == 'text' and x[1] == o['signals'][-1]['text'])]
            assert check(stale, i, 'neg') and check(dropped, i, 'neg'), 'negative control escaped'
            stats['neg_' + where] = True
            stats['negatives'] += 2
    return fails, seen_signals


CB = [(p - .5, p + 1, p - 1, p) for p in [105, 90, 120, 100, 160]] + \
     [(115, 139, 114, 138), (138, 146, 137, 145), (142, 143, 117, 118), (118, 119, 98, 104)]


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
            page.add_init_script("localStorage.setItem('msas.prefs.v1',JSON.stringify({v:2,layers:{mhml:true,internal:true,swings:true,fvg:true,fvgZones:false,inside:true,raw:false,major_reversal:true,mss_weak:true,cisd:true,volume:false,priceLabels:true,drawTools:true,advancedPanels:true}}))")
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
                if ds == 'xauusd-20250618':
                    goto(page, n - 1)
                    pinned = page.evaluate("['majorDirection','majorHighValue','majorLowValue'].map(i=>document.getElementById(i).textContent)")
                    print('XAU48 final chart readout', pinned, flush=True)
            # Synthetic coincident C+B (same fixture as scripts/v6_browser_parity.py), in REPLAY mode.
            rows = [{'index': k, 'time': f'2026-12-01T00:{k:02d}:00Z', 'open': o, 'high': h, 'low': l, 'close': c, 'volume': None}
                    for k, (o, h, l, c) in enumerate(CB)]
            page.evaluate("rows=>MSASStudio.load({dataset:{id:'g2-cb',filename:'g2-cb.csv',builtin:true},meta:{timeframe:'M1',rows:rows.length},warnings:[],candles:rows})", rows)
            fails, sig = sweep(page, len(rows), 'synthetic-C+B', stats)
            last = page.evaluate(ORACLE, len(rows) - 1)
            kinds_at_end = sorted(s['kind'] for s in last['signals'] if s['at'] == len(rows) - 1)
            if kinds_at_end != ['cisd', 'mss_weak']:
                fails.append(f'synthetic-C+B: expected coincident C+B at last bar, oracle has {kinds_at_end}')
            # EN/VI: signal labels are language-independent tokens; recheck in VI and with toggles.
            page.select_option('#languageSelect', 'vi')
            for toggle in ['', 'B', 'C']:
                if toggle:
                    page.evaluate("id=>document.getElementById('toggle'+id).click()", toggle)
                goto(page, len(rows) - 1)
                fails += check(page.evaluate(ORACLE, len(rows) - 1), len(rows) - 1, f'synthetic-C+B vi toggle{toggle or "-none"}')
                stats['frames'] += 1
            for toggle in ['B', 'C']:
                page.evaluate("id=>document.getElementById('toggle'+id).click()", toggle)
            page.select_option('#languageSelect', 'en')
            results.append(('synthetic-C+B', len(rows), fails, sorted(sig)))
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
