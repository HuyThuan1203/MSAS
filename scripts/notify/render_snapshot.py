#!/usr/bin/env python3
"""Render chart PNGs for notification records (offline canvas renderer).

Usage:
  python scripts/notify/render_snapshot.py outbox.jsonl --out-dir DIR [--limit N] [--kinds a,b] [--window 60]
         [--only-status new] [--size 1280x720]

Reads <outbox>.timeline.json written by extract_signals.js. Draws the last N CLOSED candles up to and
including the record's candle (nothing after it: no lookahead), MH/ML/Internal step lines, the signal
marker, the FVG box, using static/chart-theme.js (canvas #c6d2df, no grid). Headless Chromium via
Playwright, page = minimal self-contained HTML (NOT the real app page: the app has no
"render at candle index" entry point, and driving it would couple the notifier to UI layout).
Writes image {path,width,height,sha256} back into the record (jsonl rewritten in place).
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NA = lambda v: 'n/a' if v is None else v
ARROW = {'up': '\u2191', 'down': '\u2193'}
HTML = """<!doctype html><meta charset=utf-8><body style="margin:0"><canvas id=c></canvas><script>
%THEME%
const T=(typeof MSASChartTheme!=='undefined')?MSASChartTheme:globalThis.MSASChartTheme;
function draw(d){
 const W=d.w,H=d.h,cv=document.getElementById('c');cv.width=W;cv.height=H;const g=cv.getContext('2d');
 g.fillStyle=T.background;g.fillRect(0,0,W,H);                                  // solid, no grid
 const L=24,R=96,TOP=84,B=44,pw=W-L-R,ph=H-TOP-B,n=d.candles.length,slots=n+4,step=pw/slots,bw=Math.max(2,step*.62);
 let lo=Infinity,hi=-Infinity;
 d.candles.forEach(c=>{lo=Math.min(lo,c.l);hi=Math.max(hi,c.h)});
 d.levels.forEach(v=>['MH','ML','ih','il'].forEach(k=>{if(v[k]!=null){lo=Math.min(lo,v[k]);hi=Math.max(hi,v[k])}}));
 const pad=(hi-lo)*.06||1;lo-=pad;hi+=pad;
 const X=i=>L+(i+.5)*step,Y=p=>TOP+(hi-p)/(hi-lo)*ph;
 const rgba=(h,a)=>{const v=parseInt(h.slice(1),16);return `rgba(${v>>16&255},${v>>8&255},${v&255},${a})`};
 // FVG box (3 candles window, extends to the signal candle)
 if(d.fvg){const f=d.fvg,x0=X(f.from)-step/2,x1=X(d.sig)+step/2;g.fillStyle=f.strength==='strong'?'rgba(21,101,192,.28)':'rgba(120,120,120,.22)';
  g.fillRect(x0,Y(f.top),x1-x0,Y(f.bottom)-Y(f.top));g.strokeStyle='rgba(21,101,192,.8)';g.setLineDash([4,3]);g.strokeRect(x0,Y(f.top),x1-x0,Y(f.bottom)-Y(f.top));g.setLineDash([])}
 // signal column highlight
 g.fillStyle='rgba(255,255,255,.28)';g.fillRect(X(d.sig)-step/2,TOP,step,ph);
 // level step lines
 const line=(key,color,dash,label)=>{g.strokeStyle=color;g.lineWidth=1.6;g.setLineDash(dash);g.beginPath();let pen=false,last=null;
  d.levels.forEach((v,i)=>{const p=v[key];if(p==null){pen=false;return}const x=X(i),y=Y(p);if(!pen){g.moveTo(x-step/2,y);pen=true}else g.lineTo(x-step/2,y);g.lineTo(x+step/2,y);last=[x+step/2,y,p]});g.stroke();g.setLineDash([]);
  if(last){g.fillStyle=color;g.font='bold 13px Consolas,monospace';g.textAlign='left';g.fillText(label+' '+last[2].toFixed(d.dec),last[0]+6,last[1]+4)}};
 line('MH','#b71c1c',[],'MH');line('ML','#0d47a1',[],'ML');line('ih','#e65100',[6,4],'iSH');line('il','#6a1b9a',[6,4],'iSL');
 if(d.broken!=null){g.strokeStyle='#000';g.setLineDash([2,3]);g.lineWidth=1;g.beginPath();g.moveTo(L,Y(d.broken));g.lineTo(W-R,Y(d.broken));g.stroke();g.setLineDash([])}
 // candles: wicks only OUTSIDE the body (a 90 % body must not show the wick through it), opaque; every edge on a whole pixel
 let bwI=Math.max(3,Math.round(bw));if(bwI%2===0)bwI+=1;
 d.candles.forEach((c,i)=>{const t=c.c>=c.o?T.candles.up:T.candles.down,L0=Math.round(X(i)-bwI/2),wl=L0+(bwI-1)/2;
  const yt=Math.round(Y(Math.max(c.o,c.c))),bh=Math.max(1,Math.round(Y(Math.min(c.o,c.c)))-yt),yh=Math.round(Y(c.h)),yl=Math.round(Y(c.l));
  g.fillStyle=rgba(t.wick,t.wickOpacity);if(yh<yt)g.fillRect(wl,yh,1,yt-yh);if(yl>yt+bh)g.fillRect(wl,yt+bh,1,yl-yt-bh);
  g.fillStyle=rgba(t.body,t.bodyOpacity);g.fillRect(L0,yt,bwI,bh);
  g.fillStyle=rgba(t.border,t.borderOpacity);g.fillRect(L0,yt,bwI,1);if(bh>1)g.fillRect(L0,yt+bh-1,bwI,1);
  if(bh>2){g.fillRect(L0,yt+1,1,bh-2);g.fillRect(L0+bwI-1,yt+1,1,bh-2)}});
 // price tick labels (no grid lines)
 g.fillStyle='#37474f';g.font='12px Consolas,monospace';g.textAlign='right';
 for(let k=0;k<=5;k++){const p=lo+(hi-lo)*k/5;g.fillText(p.toFixed(d.dec),W-8,Y(p)+4)}
 // marker
 const sc=d.candles[d.sig],up=d.dir==='up',my=up?Y(sc.l)+22:Y(sc.h)-12;
 g.font='bold 20px Segoe UI,Arial,sans-serif';g.textAlign='center';const w=g.measureText(d.label).width+14;
 g.fillStyle=up?'#1b5e20':'#b71c1c';g.fillRect(X(d.sig)-w/2,my-19,w,26);g.fillStyle='#fff';g.fillText(d.label,X(d.sig),my);
 // header + footer text
 g.textAlign='left';g.fillStyle='#102027';g.font='bold 22px Segoe UI,Arial,sans-serif';g.fillText(d.title,L,34);
 g.font='15px Segoe UI,Arial,sans-serif';g.fillText(d.sub,L,60);
 g.font='13px Segoe UI,Arial,sans-serif';g.fillStyle='#37474f';g.fillText(d.foot,L,H-16);
 g.textAlign='right';g.fillText('closed candles only',W-L,H-16);
 return true}
</script>"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('outbox')
    ap.add_argument('--out-dir', required=True)
    ap.add_argument('--limit', type=int, default=5)
    ap.add_argument('--kinds', default='')
    ap.add_argument('--window', type=int, default=60)
    ap.add_argument('--only-status', default='new')
    ap.add_argument('--size', default='1280x720')
    a = ap.parse_args()
    from playwright.sync_api import sync_playwright
    W, H = (int(x) for x in a.size.lower().split('x'))
    ob = Path(a.outbox)
    records = [json.loads(l) for l in ob.read_text(encoding='utf-8').splitlines() if l.strip()]
    tl = json.loads(Path(str(ob).rsplit('.', 1)[0] + '.timeline.json').read_text(encoding='utf-8'))
    kinds = set(filter(None, a.kinds.split(',')))
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    html = HTML.replace('%THEME%', (ROOT / 'static' / 'chart-theme.js').read_text(encoding='utf-8'))
    done = 0
    with sync_playwright() as p:
        br = p.chromium.launch()
        page = br.new_page(viewport={'width': W, 'height': H})
        page.set_content(html)
        for r in records:
            if done >= a.limit:
                break
            if r['status'] != a.only_status or (kinds and r['kind'] not in kinds) or not r.get('candle'):
                continue
            i = r['candle']['index']
            lo = max(0, i - a.window + 1)
            cs = tl['candles'][lo:i + 1]
            lvl = tl['levels'][lo:i + 1]
            sig = r['signal']
            f = sig.get('fvg')
            dec = 2 if max(c['h'] for c in cs) > 50 else 4
            data = {
                'w': W, 'h': H, 'dec': dec, 'sig': i - lo, 'dir': sig['direction'], 'label': sig['label'],
                'candles': cs,
                'levels': [{'MH': v['MH'], 'ML': v['ML'], 'ih': v['internal_high'], 'il': v['internal_low']} for v in lvl],
                'broken': sig.get('level_broken') if sig['label'] in ('S+', 'C') else None,
                'fvg': ({'strength': f['strength'], 'top': f['top'], 'bottom': f['bottom'],
                         'from': max(0, f['at_index'] - 2 - lo)} if f and f['at_index'] - lo >= 0 else None),
                'title': f"{r['venue']['badge']} {r['symbol']['display']} {r['timeframe']['label']}  {sig['label']} {ARROW[sig['direction']]}  ({r['kind']})",
                'sub': f"Main {r['trend']['main'].upper()} / Internal {r['trend']['internal'].upper()}   candle {r['candle']['open_utc']}   MH {NA(r['levels']['MH'])}  ML {NA(r['levels']['ML'])}"
                       + (f"   FVG {f['strength']}" if f else ''),
                'foot': f"{r['venue']['name']} | {r['timeframe']['id']} | engine {r['source']['engine_version']}",
            }
            assert page.evaluate('d=>draw(d)', data)
            url = page.evaluate("document.getElementById('c').toDataURL('image/png')")
            png = base64.b64decode(url.split(',', 1)[1])
            fp = out / f"{r['id']}_{r['kind']}.png"
            fp.write_bytes(png)
            r['image'] = {'path': str(fp).replace('\\', '/'), 'width': W, 'height': H, 'sha256': hashlib.sha256(png).hexdigest()}
            done += 1
            print(f"{fp.name} {len(png)} bytes")
        br.close()
    ob.write_text(''.join(json.dumps(r, ensure_ascii=False, separators=(',', ':')) + '\n' for r in records), encoding='utf-8', newline='\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
