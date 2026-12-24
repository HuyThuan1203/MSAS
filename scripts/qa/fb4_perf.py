#!/usr/bin/env python3
"""Feedback 4, D5: speed of the real page (real server, real Chromium, fixed synthetic candles), optionally against another checkout.

    python scripts/qa/fb4_perf.py --bars 1000 --rounds 3 --against ../msas-before --out qa-artifacts/fb4_perf.json

With --against, both checkouts are served at the same time and measured in turn in one browser, so load from other programs hits both.
Printed: the median over the rounds. Per input event: work = the page's event handlers + the animation frames they caused, chart 1 only;
task = every main-thread task of the renderer (script, style, layout, paint, BOTH charts) divided by the number of events.
`2 charts` = side by side with the four sync switches on (only for a checkout that has static/layout.js).
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'tests')]
import v71_ui_harness as H  # noqa: E402

# Wraps requestAnimationFrame before the page scripts run; the capture / bubble pair on window brackets the page's handlers.
PROBE = r"""(()=>{const now=()=>performance.now();let cur=null;const out=[];window.__probe=()=>out.splice(0);
 const raf=window.requestAnimationFrame.bind(window);
 window.requestAnimationFrame=f=>raf(t=>{const a=now();f(t);const b=now();if(cur)cur.frame+=b-a;});
 for(const type of ['mousemove','keydown','input','wheel']){
  window.addEventListener(type,e=>{if(cur)out.push(cur);cur={type,t:now(),handler:0,frame:0};},{capture:true,passive:true});
  window.addEventListener(type,()=>{if(cur)cur.handler=now()-cur.t;},{passive:true});
 }
 window.__flush=()=>{if(cur)out.push(cur);cur=null;};
})();"""
FRAMES = "()=>new Promise(r=>{const f=window.requestAnimationFrame;f(()=>f(()=>f(()=>setTimeout(r,0))));})"
SEEK = "i=>{const s=document.getElementById('scrubber');s.value=String(i);s.dispatchEvent(new Event('input',{bubbles:true}));}"
READY = "()=>window.MSASStudio&&MSASStudio.viewport&&MSASStudio.viewport()"
SYNC = {'symbol': True, 'interval': True, 'crosshair': True, 'range': True}


def run(page, cdp, count, action, kind):
    """Do `action(k)` `count` times, three settled frames after each (the other chart answers one frame later)."""
    task = lambda: {m['name']: m['value'] for m in cdp.send('Performance.getMetrics')['metrics']}['TaskDuration']
    page.evaluate('()=>{__flush();__probe();}')
    before = task()
    for k in range(count):
        action(k)
        page.evaluate(FRAMES)
    total = task() - before
    page.evaluate('__flush()')
    work = [e['handler'] + e['frame'] for e in page.evaluate('__probe()') if e['type'] == kind]
    return {'work p50': H.pct(work, .5), 'work p95': H.pct(work, .95), 'task': total / count * 1000}


def measure(browser, base, dataset, bars, charts):
    """Every number of one build, one series length and one or two charts, in a new browser profile (cold cache)."""
    ctx = browser.new_context(viewport={'width': 1600, 'height': 900}, reduced_motion='reduce', locale='en-US')
    try:
        page = ctx.new_page()
        page.add_init_script(PROBE)
        if charts == 2:
            page.add_init_script("if(!localStorage.getItem('msas.layout.v1'))localStorage.setItem('msas.layout.v1',%s)" % json.dumps(json.dumps(
                {'v': 1, 'layout': '2v', 'ratio': 50, 'sync': SYNC})))
        cdp = ctx.new_cdp_session(page)
        cdp.send('Network.enable')
        cdp.send('Performance.enable')
        size = []
        cdp.on('Network.loadingFinished', lambda e: size.append(e['encodedDataLength']))
        page.goto(base + '/?diagnostics=1')
        page.wait_for_function(READY)
        out = {'first load': {'ms': page.evaluate('performance.now()'), 'KB': 0}}
        if charts == 2:
            page.wait_for_function('()=>{const w=document.getElementById("pane2").contentWindow;return w.MSASStudio&&w.MSASStudio.viewport&&w.MSASStudio.viewport();}')
            out['first load']['ms'] = page.evaluate('performance.now()')
        page.wait_for_load_state('networkidle')
        out['first load']['KB'] = sum(size) / 1000
        H.load_dataset(page, dataset)
        if charts == 2:
            page.wait_for_function('n=>document.getElementById("pane2").contentWindow.MSASStudio.viewport()?.rows===n', arg=bars)
        page.evaluate('document.activeElement&&document.activeElement.blur()')
        # The first jump to the far end is not repeatable in one page: the median over the rounds is what counts.
        out['first far seek'] = run(page, cdp, 1, lambda k: page.evaluate(SEEK, bars - 1), 'input')
        order = [bars - 1 - (k * 7919) % (bars - 1) for k in range(1, 21)]
        out['far seek'] = run(page, cdp, len(order), lambda k: page.evaluate(SEEK, order[k]), 'input')
        page.evaluate(SEEK, bars - 41)
        out['step forward'] = run(page, cdp, 30, lambda k: page.keyboard.press('ArrowRight'), 'keydown')
        page.evaluate(SEEK, bars // 2)   # not a position the forward run has just visited
        out['step backward'] = run(page, cdp, 30, lambda k: page.keyboard.press('ArrowLeft'), 'keydown')
        box = page.locator('#chart').bounding_box()
        v = page.evaluate('MSASStudio.viewport()')
        x0, y0 = box['x'] + v['left'] + 10, box['y'] + (v['top'] + v['bottom']) / 2
        out['pointer move'] = run(page, cdp, 60, lambda k: page.mouse.move(x0 + k * (v['innerW'] - 20) / 60, y0 + (k % 9) * 6), 'mousemove')
        page.mouse.move(x0 + v['innerW'] / 2, y0)
        out['zoom'] = run(page, cdp, 24, lambda k: page.mouse.wheel(0, 100 if k % 12 < 6 else -100), 'wheel')
        page.mouse.down()
        out['pan'] = run(page, cdp, 40, lambda k: page.mouse.move(x0 + v['innerW'] / 2 + (k + 1) * 6, y0), 'mousemove')
        page.mouse.up()
        # Live: the newest 60 candles arrive one at a time (the closed-candle call of static/live_controller.js).
        out['live append'] = page.evaluate("""async()=>{
          const rows=MSASStudio.snapshot().candles.map((c,index)=>({...c,index,revision:1})),n=rows.length-60,cost=[];
          MSASStudio.load({candles:rows.slice(0,n),dataset:{id:'live:perf:X:M15',filename:'x',live:true},meta:{timeframe:'M15',interval_seconds:900,rows:n}});
          const frame=()=>new Promise(r=>requestAnimationFrame(()=>setTimeout(r,0)));await frame();await frame();
          for(const c of rows.slice(n)){const t=performance.now();if(MSASStudio.appendClosed(c)!=='ok')throw Error('append');cost.push(performance.now()-t);await frame();}
          cost.sort((a,b)=>a-b);return {'call p50':cost[30],'call p95':cost[56]};}""")
        cdp.send('HeapProfiler.collectGarbage')
        out['heap'] = {'MB': {m['name']: m['value'] for m in cdp.send('Performance.getMetrics')['metrics']}['JSHeapUsedSize'] / 1e6}
        return {f'{name}, {unit}': value for name, units in out.items() for unit, value in units.items()}
    finally:
        ctx.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--against', type=Path, help='another checkout (the "before")')
    ap.add_argument('--bars', type=int, nargs='+', default=[500, 1000, 5000])
    ap.add_argument('--rounds', type=int, default=3)
    ap.add_argument('--out', type=Path)
    args = ap.parse_args()
    builds = [('before', args.against.resolve())] if args.against else []
    builds.append(('after', ROOT))
    servers, got = {}, {}
    pw, browser = H.require_browser()
    try:
        for tag, root in builds:
            H.ROOT = root                                  # the harness starts app/server.py of this folder
            servers[tag] = H.Server().__enter__()
        cases = [(tag, charts) for charts in (1, 2) for tag, root in builds if charts == 1 or (root / 'static/layout.js').exists()]
        for bars in args.bars:
            data = {tag: H.import_dataset(s.base, bars) for tag, s in servers.items()}
            for r in range(args.rounds):
                for tag, charts in cases[::-1 if r % 2 else 1]:
                    for name, value in measure(browser, servers[tag].base, data[tag], bars, charts).items():
                        got.setdefault(f'{bars} | {name}', {}).setdefault(f'{tag} {charts}', []).append(value)
    finally:
        for s in servers.values():
            s.__exit__(None, None, None)
        browser.close()
        pw.stop()
    columns = [f'{tag} {charts}' for tag, charts in cases]
    print(f"{'candles | metric':38}" + ''.join(f'{c + (" chart" if c[-1] == "1" else " charts"):>17}' for c in columns))
    for name, row in got.items():
        print(f'{name:38}' + ''.join(f'{statistics.median(row[c]):>17.1f}' for c in columns))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(got, indent=1), encoding='utf-8')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
