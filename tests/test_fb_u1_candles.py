"""Lane U1 / UI-01 (acceptance T16-T18): candle geometry on the real chart canvas, sampled in device pixels.

T16  down candle: the wick must not show through the body (G0: wick column rgb(92,169,96) vs rgb(112,190,118) beside it);
     wick outside the body is opaque black at DPR 1 / 1.5 / 2 and every zoom; exact theme tokens (tests/test_ui_theme_i18n.js).
T17  doji / tiny bodies keep a visible body line, wick extents sit on High / Low, candle width is constant at one zoom,
     candles do not touch.
T18  replay stepping reveals no future candle: nothing but background right of the cursor candle.
Also: scripts/notify/render_snapshot.py (same flaw) draws wicks outside the body only.

Run: python -m unittest tests.test_fb_u1_candles   (skips when Playwright/Chromium are missing)
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests')]
import fb_u1_support as U  # noqa: E402

H = U.H
PW = BROWSER = SERVER = None
DS = None

# One in-page pass over the whole canvas in DEVICE pixels (canvas.width/height), per visible candle.
SAMPLE = r"""()=>{
 const cv=document.getElementById('chart'),r=cv.getBoundingClientRect(),dpr=cv.width/r.width,ctx=cv.getContext('2d'),
  v=MSASStudio.viewport(),S=MSASStudio.snapshot(),C=S.candles,W=cv.width,Hh=cv.height,D=ctx.getImageData(0,0,W,Hh).data;
 const bg=[198,210,223];
 const P=(X,Y)=>{const k=(Y*W+X)*4;return [D[k],D[k+1],D[k+2]];};
 const lum=c=>.2126*c[0]+.7152*c[1]+.0722*c[2];
 const isBg=c=>c[0]===bg[0]&&c[1]===bg[1]&&c[2]===bg[2];
 const xAt=i=>v.left+(i-v.first+.5)*v.step,yAt=p=>v.top+(v.max-p)/(v.max-v.min)*v.innerH;
 const out=[];
 for(let i=v.first;i<v.first+v.count&&i<=v.current;i++){
  const c=C[i],up=c.close>=c.open,xd=Math.round(xAt(i)*dpr);
  const yt=Math.round(yAt(Math.max(c.open,c.close))*dpr),yb=Math.round(yAt(Math.min(c.open,c.close))*dpr);
  const yh=Math.round(yAt(c.high)*dpr),yl=Math.round(yAt(c.low)*dpr),ym=Math.floor((yt+yb)/2);
  // body extent on a row through the body: walk left / right from the centre until background
  let L=xd,R=xd;
  while(L>0&&!isBg(P(L-1,ym)))L--;
  while(R<W-1&&!isBg(P(R+1,ym)))R++;
  const rec={i,dir:up?'up':'down',kind:(yb-yt)<4?'tiny':'body',xd,L,R,widthDev:R-L+1,yt,yb,yh,yl,hDev:yb-yt};
  if(yb-yt>=8&&R-L+1>=7){          // interior: 3 device px away from the border on every side
   let lo=1e9,hi=-1;const seen=new Set();
   for(let y=yt+3;y<=yb-3;y++)for(let x=L+3;x<=R-3;x++){const p=P(x,y),l=lum(p);lo=Math.min(lo,l);hi=Math.max(hi,l);seen.add(p.join(','));}
   rec.interiorDelta=+(hi-lo).toFixed(3);rec.interiorColours=seen.size;rec.interiorPx=[...seen][0];
  }
  if(yt-yh>6){                      // upper wick: darkest of the 3 columns around the centre, over the rows between High and body
   let worst=0,rows=0;
   for(let y=yh+2;y<yt-2;y++){let best=1e9;for(let x=xd-1;x<=xd+1;x++)best=Math.min(best,lum(P(x,y)));worst=Math.max(worst,best);rows++;}
   rec.wickUpWorstLum=+worst.toFixed(2);rec.wickUpRows=rows;
   let top=null;for(let y=yh-4;y<yt;y++){let best=1e9;for(let x=xd-1;x<=xd+1;x++)best=Math.min(best,lum(P(x,y)));if(best<10){top=y;break;}}
   rec.wickTopDev=top;
  }
  if(yl-yb>6){
   let worst=0;for(let y=yb+3;y<yl-1;y++){let best=1e9;for(let x=xd-1;x<=xd+1;x++)best=Math.min(best,lum(P(x,y)));worst=Math.max(worst,best);}
   rec.wickDownWorstLum=+worst.toFixed(2);
   let bot=null;for(let y=yl+4;y>yb;y--){let best=1e9;for(let x=xd-1;x<=xd+1;x++)best=Math.min(best,lum(P(x,y)));if(best<10){bot=y;break;}}
   rec.wickBottomDev=bot;
  }
  if((yb-yt)<4){                    // doji / tiny: the body row must not be background
   const p=P(Math.min(R,L+2),yt);rec.tinyPx=p;rec.tinyVisible=!isBg(p);
  }
  out.push(rec);
 }
 let right=null;                    // anything but background to the right of the cursor candle + half a slot (replay: no future candle)
 const xr=Math.round((xAt(v.current)+v.step*.5)*dpr)+2,xe=Math.round((v.left+v.innerW)*dpr)-2;
 let dark=0;for(let y=Math.round(v.top*dpr);y<Math.round((v.top+v.innerH)*dpr);y+=2)for(let x=xr;x<xe;x+=2){if(lum(P(x,y))<8)dark++;}
 return {dpr,step:v.step,count:v.count,visibleBars:v.visibleBars,candles:out,darkRightOfCursor:dark};
}"""


def setUpModule():
    global PW, BROWSER, SERVER, DS
    PW, BROWSER = H.require_browser()
    SERVER = H.Server().__enter__()
    DS = U.import_csv(SERVER.base, U.shapes_csv(), 'u1_shapes.csv')


def tearDownModule():
    if SERVER:
        SERVER.__exit__()
    if BROWSER:
        BROWSER.close()
    if PW:
        PW.stop()


# Overlays (levels, pills, badges, the last-price line) are drawn ON TOP of the candles; switch them off so the pixels
# under test are the candles themselves (their own tests: test_fb_u1_lastprice.py, test_fb_u1_structure.py).
BARE = ("localStorage.setItem('msas.prefs.v1',JSON.stringify({v:2,layers:{mhml:false,internal:false,major_reversal:false,"
        "mss_weak:false,cisd:false,priceLabels:false,inside:false,volume:false}}))")


def prepare(dpr, notches, index=59):
    ctx, page = U.open_page(BROWSER, SERVER.base, dpr=dpr, storage=BARE)
    H.load_dataset(page, DS, index)
    U.zoom(page, notches)
    return ctx, page


class TestCandleGeometry(unittest.TestCase):
    CASES = [(1, 0), (1.5, 0), (2, 0), (1, -6), (1, 8)]      # DPR, wheel notches (negative = zoom in)

    def sample(self, dpr, notches):
        ctx, page = prepare(dpr, notches)
        self.addCleanup(ctx.close)
        res = page.evaluate(SAMPLE)
        self.assertEqual(page.errs, [], 'console / page errors')
        self.assertGreater(len(res['candles']), 6)
        return res

    def test_t16_no_wick_through_the_body_and_black_wick_outside(self):
        seen_down = 0
        for dpr, notches in self.CASES:
            res = self.sample(dpr, notches)
            with self.subTest(dpr=dpr, notches=notches, bars=res['visibleBars']):
                for c in res['candles']:
                    if 'interiorDelta' in c:
                        if c['dir'] == 'down':
                            seen_down += 1
                        self.assertEqual(c['interiorDelta'], 0, f'wick/alpha artifact inside the {c["dir"]} body of candle {c["i"]}: {c}')
                        self.assertEqual(c['interiorColours'], 1, f'candle {c["i"]} interior is not one flat colour')
                    for k in ('wickUpWorstLum', 'wickDownWorstLum'):
                        if k in c:
                            self.assertLess(c[k], 1.0, f'{k} of candle {c["i"]}: wick outside the body is not opaque black ({c})')
        self.assertGreater(seen_down, 4, 'fixture produced too few large down bodies to prove anything')

    def test_t16_exact_body_colours(self):
        res = self.sample(1, 0)
        up = [c for c in res['candles'] if 'interiorPx' in c and c['dir'] == 'up']
        dn = [c for c in res['candles'] if 'interiorPx' in c and c['dir'] == 'down']
        self.assertTrue(up and dn)
        self.assertEqual(up[0]['interiorPx'], '255,255,255', 'up body must be #ffffff at 100 %')
        # #66bb6a at 90 % over #c6d2df
        want = [round(.9 * a + .1 * bg) for a, bg in zip((0x66, 0xbb, 0x6a), U.BG)]
        got = [int(x) for x in dn[0]['interiorPx'].split(',')]
        for have, exp in zip(got, want):
            self.assertLessEqual(abs(have - exp), 1, f'down body {got} != 90 % #66bb6a over the canvas {want}')

    def test_t17_geometry_tiny_bodies_widths_and_gaps(self):
        for dpr, notches in self.CASES:
            res = self.sample(dpr, notches)
            cs = res['candles']
            with self.subTest(dpr=dpr, notches=notches, bars=res['visibleBars']):
                # wick extents sit on High / Low within one device pixel
                for c in cs:
                    if c.get('wickTopDev') is not None:
                        self.assertLessEqual(abs(c['wickTopDev'] - c['yh']), 1, f'upper wick end of candle {c["i"]}: {c}')
                    if c.get('wickBottomDev') is not None:
                        self.assertLessEqual(abs(c['wickBottomDev'] - c['yl']), 1, f'lower wick end of candle {c["i"]}: {c}')
                    if c['kind'] == 'tiny':
                        self.assertTrue(c['tinyVisible'], f'doji / tiny body of candle {c["i"]} left no visible body line: {c}')
                # one body width at one zoom (stable candle width)
                widths = {c['widthDev'] for c in cs}
                self.assertLessEqual(max(widths) - min(widths), 0 if res['dpr'] * res['step'] < 40 else 1, f'candle widths vary: {sorted(widths)}')
                # neighbouring bodies never touch once a slot is wide enough to show a gap
                if res['dpr'] * res['step'] >= 6:
                    for a, b in zip(cs, cs[1:]):
                        self.assertGreaterEqual(b['L'] - a['R'] - 1, 1, f'candles {a["i"]} and {b["i"]} touch: {a["R"]} {b["L"]}')

    def test_t17_width_scales_with_zoom(self):
        wide = self.sample(1, -6)
        narrow = self.sample(1, 8)
        w = lambda r: max(c['widthDev'] for c in r['candles'] if c['kind'] == 'body')
        self.assertGreater(w(wide), w(narrow))

    def test_t18_no_future_candle_in_replay(self):
        ctx, page = prepare(1, 0, index=30)
        self.addCleanup(ctx.close)
        res = page.evaluate(SAMPLE)
        self.assertEqual(res['darkRightOfCursor'], 0, 'black (wick / border) pixels right of the replay cursor: a future candle was drawn')
        self.assertEqual(page.errs, [])


class TestSnapshotRenderer(unittest.TestCase):
    """scripts/notify/render_snapshot.py draws the notification PNG with the same flaw (full wick, then a 90 % body)."""

    def test_down_body_is_flat(self):
        sys.path[:0] = [str(ROOT / 'scripts' / 'notify')]
        import render_snapshot as R
        html = R.HTML.replace('%THEME%', (ROOT / 'static' / 'chart-theme.js').read_text(encoding='utf-8'))
        candles = []
        p = 100.0
        for i in range(12):
            o, c = (p, p + 4) if i % 2 == 0 else (p, p - 4)
            candles.append({'o': o, 'h': max(o, c) + 3, 'l': min(o, c) - 3, 'c': c})
            p = c
        data = {'w': 1280, 'h': 720, 'dec': 2, 'sig': 11, 'dir': 'up', 'label': 'S+', 'candles': candles,
                'levels': [{'MH': None, 'ML': None, 'ih': None, 'il': None} for _ in candles], 'broken': None, 'fvg': None,
                'title': 't', 'sub': 's', 'foot': 'f'}
        page = BROWSER.new_page(viewport={'width': 1280, 'height': 720})
        self.addCleanup(page.close)
        page.set_content(html)
        res = page.evaluate("""d=>{draw(d);const cv=document.getElementById('c'),g=cv.getContext('2d'),D=g.getImageData(0,0,cv.width,cv.height).data;
         const L=24,R=96,TOP=84,B=44,pw=cv.width-L-R,ph=cv.height-TOP-B,slots=d.candles.length+4,step=pw/slots;
         let lo=1e9,hi=-1e9;d.candles.forEach(c=>{lo=Math.min(lo,c.l);hi=Math.max(hi,c.h)});const pad=(hi-lo)*.06||1;lo-=pad;hi+=pad;
         const X=i=>L+(i+.5)*step,Y=p=>TOP+(hi-p)/(hi-lo)*ph,lum=(x,y)=>{const k=(y*cv.width+x)*4;return .2126*D[k]+.7152*D[k+1]+.0722*D[k+2];};
         const out=[];d.candles.forEach((c,i)=>{if(c.c>=c.o)return;const x=Math.round(X(i)),yt=Math.round(Y(Math.max(c.o,c.c))),yb=Math.round(Y(Math.min(c.o,c.c)));
          const vals=new Set();for(let y=yt+3;y<yb-2;y++)for(let dx=-3;dx<=3;dx++)vals.add(lum(x+dx,y).toFixed(2));out.push(vals.size);});return out;}""", data)
        self.assertTrue(res and all(n == 1 for n in res), f'snapshot PNG down bodies are not flat (distinct luminances per body: {res})')


if __name__ == '__main__':
    unittest.main()
