"""Deterministic offline REST fixture -> gateway -> HTTP history/SSE -> real Chromium.

Uses bundled XAU price sequences on a synthetic M1 clock. No live or trading
claims. Run from repository root with Playwright + Chromium installed.
"""
import csv
import os
from pathlib import Path
import shutil
import sys
import tempfile
from http.server import ThreadingHTTPServer
from threading import Thread

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'tests')]
from test_live_gateway import FakeExchange, M1, T0, manager
import server

TRACE = """
window.drawn=[];
for(const name of ['clearRect','fillText','moveTo','lineTo']){
 const proto=CanvasRenderingContext2D.prototype,original=proto[name];
 proto[name]=function(...args){
  if(this.canvas.id==='chart'){
    if(name==='clearRect')window.drawn=[];
    else window.drawn.push([name,...args]);
  }
  return original.apply(this,args);
 }
}
"""
# Feedback 3: `policy` is the structure policy the page runs with (undefined = engine default 20-40 %; OPEN = deltaMin 0 / deltaMax 2 = V7.1 Major selection).
COLD = """([rows,policy])=>{
 const i=rows.length-1;
 const b=MarketStructureEngine.analyzePrefix(rows,i);
 b.advanced=AdvancedStructureEngine.analyzeAdvancedPrefix(rows,i,b,policy||undefined);
 b.events=[...b.events,...b.advanced.events].sort((a,b)=>a.at-b.at);
 return JSON.parse(JSON.stringify(b));
}"""
DOM = """()=>({
 levels:['MajorHigh','MajorLow','InternalHigh','InternalLow'].map(
    k=>document.getElementById('feed'+k).textContent.split(' · ')[0]),
 signal:document.querySelector('#chartSignal').textContent,
 status:document.querySelector('#liveStatus').textContent,drawn,
 badges:MSASStudio.badges(),vp:MSASStudio.viewport(),ann:MSASStudio.annotation(),fvg:MSASStudio.fvg()
})"""
# Owner decisions (UI-05 / LOG-01, Feedback 2 slide 4): ONE active reversal slot holds a confirmed S+ (MSS) only, newest wins;
# B (CISD), C and Internal events are audit-only and never occupy it (P-2 closed).
# Re-derived here from the cold analysis, independently of static/reversal_projection.js.
SLOT = dict(major_reversal=('S+', 'MSS', 2))
SIGNALS = dict(major_reversal='MSS S+', mss_weak='MSS C', cisd='CISD B')   # audit labels (the events stay in the stream)


def active_reversal(adv, index):
    pool = [(e['at'], SLOT[e['kind']][2], int(str(e['id']).split(':')[-1]), e) for e in adv['events']
            if e['kind'] in SLOT and e.get('layer') == 'external' and e['data'].get('confirmed') is True and e['at'] <= index]
    return max(pool, key=lambda x: x[:3])[3] if pool else None


def compare(actual, expected, where):
    if actual != expected:
        if isinstance(actual, dict) and isinstance(expected, dict):
            for k in set(actual) | set(expected):
                if k not in actual or k not in expected:
                    raise AssertionError(f'{where}.{k} missing')
                compare(actual[k], expected[k], f'{where}.{k}')
        if isinstance(actual, list) and isinstance(expected, list):
            for i, (a, e) in enumerate(zip(actual, expected)):
                compare(a, e, f'{where}[{i}]')
            raise AssertionError(f'{where} lengths {len(actual)} != {len(expected)}')
        raise AssertionError(f'{where}: {actual!r} != {expected!r}')


VISIBLE = """()=>{const c=document.getElementById('chart'),n=document.getElementById('liveNotice'),
 d=c.getContext('2d').getImageData(0,0,c.width,c.height).data,seen=new Set();
 for(let i=0;i<d.length;i+=4*97)seen.add(d[i]<<16|d[i+1]<<8|d[i+2]);
 return [getComputedStyle(c).visibility==='visible'&&c.clientHeight>0, seen.size>5&&!n.hidden&&!!n.textContent, n.dataset.kind]}"""


def fvg_oracle(adv, candles, cursor):
    """Feedback 2 FVG display rule re-derived from the RAW ledger, independently of static/fvg_projection.js (candidate policy, 10% of range(c2))."""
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
        # Independent bound in double-precision units; no market-sized price padding.
        lo, hi = sorted((f['top'], f['bottom']))
        scale = max(map(abs, (lo, hi, ml['price'], mh['price'])))
        band_noise = 8 * 2**-52 * scale
        if lo < ml['price'] - band_noise or hi > mh['price'] + band_noise:
            continue
        c2 = candles[f['at'] - 1]
        r2 = c2['high'] - c2['low']
        if r2 <= 0:
            continue
        noise = min(8 * 2**-52 * max(abs(lo), abs(hi)), 1e-5 * r2)
        if hi - lo + noise < 0.1 * r2:
            continue
        out.append((f['at'], f['direction']))
    return sorted(out)


def check_dom(dom, analysis, index, baseline=False):
    adv = analysis['advanced']
    ex, inn = adv['external'], adv['internal']
    levels = [ex.get('majorHigh'), ex.get('majorLow'), inn.get('internalHigh'), inn.get('internalLow')]
    labels = {cmd[1]: cmd[2:] for cmd in dom['drawn'] if cmd[0] == 'fillText'}
    for j, (text, pivot) in enumerate(zip(dom['levels'], levels)):
        if not pivot:
            assert not any(c.isdigit() for c in text), (index, j, text)
            continue
        compare(float(text.replace(',', '')), round(pivot['price'], 6), f'bar {index} DOM {j}')
        if j < 2:
            key = 'MH' if j == 0 else 'ML'          # the badge on the axis: the name, its price in the row below
            # Long live runs can keep a protected Major outside the chart's
            # 80-bar y-range. A forming ghost can expand but never shrink it.
            # Demand the line for every definitely in-range pivot.
            if key not in labels and index >= 80:
                window = analysis['candles'][index-79:index+1]
                lo = min(c['low'] for c in window)
                hi = max(c['high'] for c in window)
                margin = .14 * (hi-lo)
                if not lo-margin <= pivot['price'] <= hi+margin:
                    continue
            # the badge may sit beside its line (stacking); the LINE ends at the right edge of the candle area at exactly the pivot price
            badge = next((b for b in (dom['badges'] or {}).get('placed', []) if b['id'] == key), None)
            assert badge and badge['text'] == key + ' ' + text and text in labels, (index, key, text, badge)
            edge = dom['vp']['left'] + dom['vp']['innerW']
            assert any(cmd[0] == 'lineTo' and abs(cmd[1] - edge) < .01 and abs(cmd[2] - badge['anchorY']) < .01 for cmd in dom['drawn']), (index, key)
    signals = []
    if not baseline:   # live head / replay / SSE: the FVG zones on screen are exactly the independently derived eligible set
        got = sorted((z['at'], z['direction']) for z in dom['fvg']['projection']['visible'])
        assert got == fvg_oracle(adv, analysis['candles'], index), (index, 'FVG projection != independent oracle', got)
        assert all(z['strength'] == 'strong' for z in dom['fvg']['projection']['visible']), (index, 'weak FVG visible')
    act = active_reversal(adv, index)
    rev_texts = [t for t in labels if t.startswith(('MSS ', 'CISD '))]
    if baseline:
        return signals
    if act is None:
        assert not rev_texts and dom['ann'] is None, (index, 'reversal drawn with none active', rev_texts)
    else:
        word, arrow = SLOT[act['kind']][1], '↑' if act['data']['direction'] == 'up' else '↓'
        assert len(rev_texts) == 1 and rev_texts[0].startswith(f'{word} {arrow}'), (index, act['id'], rev_texts)
        # an FVG suffix is a primary-surface element: it may appear only when that exact zone is display-eligible (fvg_projection.js,
        # fixture-tested separately); weak or out-of-leg support is never shown, so a raw FVG alone does not require a suffix.
        assert '· FVG−' not in labels, (index, 'a weak FVG must never be labelled')
        # the suffix is present exactly when the S+ supporting FVG (raw data.fvg) is one of the independently derived eligible zones
        sup = act['data'].get('fvg')
        want = bool(sup) and (sup['at'], sup['direction']) in fvg_oracle(adv, analysis['candles'], index)
        assert ('· FVG+' in labels) == want, (index, act['id'], 'FVG suffix', want, list(labels))
        assert dom['ann'] and dom['ann']['id'] == act['id'], (index, dom['ann'] and dom['ann']['id'], act['id'])
        if act['at'] == index:
            assert dom['signal'].startswith(f'{word} {arrow}'), (index, act['id'], dom['signal'])
            signals.append(SIGNALS[act['kind']])
        else:
            assert dom['signal'] == '', (index, 'banner shown for an older active reversal', dom['signal'])
    return signals


POLICY = None   # structure policy of the page under test (see COLD); set by run()
OPEN = {'deltaMin': 0, 'deltaMax': 2}


def run(browser, sample, baseline, open_filter=False):
    global POLICY
    POLICY = OPEN if open_filter else None
    errors = []
    with tempfile.TemporaryDirectory() as tmp:
        fx = FakeExchange()
        if sample is None:
            # Rising Major 161/99. Wick to 98 with Close 104 through
            # the bullish cluster Open 115. REV1 C+B, REV2 strong.
            fixture = [(p-.5,p+1,p-1,p) for p in [105,90,120,100,160]]
            fixture += [(115,139,114,138),(138,146,137,145),(142,143,117,118),(118,119,98,104)]
            for i, row in enumerate(fixture):
                fx.add(i, *row)
        else:
            with sample.open(encoding='utf-8-sig') as src:
                for i, row in enumerate(csv.DictReader(src)):
                    fx.add(i, *(float(row[k]) for k in ('open','high','low','close')))
        server.LIVE = manager(tmp, fx)
        series = server.LIVE.subscribe('binance', 'BTCUSDT', 'M1')
        fx.now = T0 + M1 + 1
        series.step()
        with ThreadingHTTPServer(('127.0.0.1', 0), server.Handler) as http:
            Thread(target=http.serve_forever, daemon=True).start()
            page = browser.new_page(viewport={'width':1500,'height':920}, reduced_motion='reduce')
            page.on('pageerror', lambda exc: errors.append(str(exc)))
            page.add_init_script(TRACE)
            if open_filter:   # V7.1 Major selection (these pins are the owner-approved values); the default 20-40 % run follows below
                page.add_init_script("localStorage.setItem('msas.structure.v1',JSON.stringify({v:1,minPct:0,maxPct:200}))")
            # This check compares EVERY on-chart layer with the cold engine (C, B, FVG, levels): seed the full view as a stored
            # choice; the compact first-install view hides most of them (V7.1 I20).
            page.add_init_script("localStorage.setItem('msas.prefs.v1',JSON.stringify({v:3,layers:{mhml:true,internal:true,fvg:true,inside:true,reversal:true,advancedPanels:true}}))")
            page.set_default_timeout(5000)
            try:
                page.goto(f'http://127.0.0.1:{http.server_port}/?diagnostics=1')
                page.wait_for_function('window.MSASStudio?.isLive()')
                checks(page, fx, series, baseline)
                assert not errors, errors
            finally:
                page.close()
                http.shutdown()
                server.LIVE.stop()


def checks(page, fx, series, baseline):
    signals = []
    for i in range(len(fx.candles)):
        replay = i == 24 and len(fx.candles) == 40
        if replay:
            page.locator('#modeReplay').click()          # the replay dock (scrubber) exists only while replaying: step back first, like a user
            page.locator('#scrubber').fill('17')
            page.locator('#scrubber').dispatch_event('input')
        fx.now = T0 + (i+1)*M1 + 1
        series.step()
        rows = series.snapshot()['candles']
        compare(len(rows), i+1, 'closed count')
        for j, c in enumerate(rows):
            compare(tuple(c[k] for k in ('open','high','low','close','volume')),
                    fx.candles[T0+j*M1], f'provider bar {j}')
        cold = page.evaluate(COLD, [rows, POLICY])
        page.wait_for_function("n=>document.querySelector('#scrubber').max===String(n)", arg=i)
        if replay:
            dom = page.evaluate(DOM)
            print('history view at 24', dom['status'], dom['levels'], flush=True)
            if baseline:
                page.locator('#scrubber').fill(str(i))
                page.locator('#scrubber').dispatch_event('input')
            else:
                assert 'REPLAY' in dom['status']
                state = page.evaluate('JSON.parse(JSON.stringify(MSASStudio.snapshot()))')
                compare(state['headAnalysis'], cold, 'replay head')
                compare(state['analysis'], page.evaluate(COLD, [rows[:18], POLICY]), 'replay view')
                page.locator('#returnLive').click()
        if not baseline:
            state = page.evaluate('JSON.parse(JSON.stringify(MSASStudio.snapshot()))')
            compare(state['candles'], rows, f'bar {i} history')
            compare(state['headAnalysis'], cold, f'bar {i} head')
            compare(state['analysis'], cold, f'bar {i} visible')
        page.evaluate('new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(1))))')
        dom = page.evaluate(DOM)
        signals.extend(check_dom(dom, cold, i, baseline))
        if replay or i == 47:
            expected = ([3996.5,3991.] if replay else [3396.648,3373.545]) if POLICY else ([4001.5,3991.] if replay else [3396.648,3378.745])
            compare([float(x.replace(',','')) for x in dom['levels'][:2]], expected, 'XAU pinned')
            print('pinned', i, dom['levels'], flush=True)
            stale = {**dom, 'levels':['123.00', *dom['levels'][1:]]}
            try:
                check_dom(stale, cold, i)
            except AssertionError as exc:
                assert 'DOM 0' in str(exc)
            else:
                raise AssertionError('stale DOM escaped comparison')
    if len(rows) == 9:
        # the fixture closes C and B on the same bar. Feedback 2 (P-2): neither is a Major reversal, so NO annotation / banner / signal
        # is produced; both stay in the audit (the layer toggle on a real S+ is covered by v71_render_parity.py and test_fb_b1_annotation.py).
        compare(signals,[],'simultaneous C+B -> no Major annotation')
        kinds = page.evaluate(f"MSASStudio.snapshot().analysis.advanced.events.filter(e=>e.at===8).map(e=>e.kind).sort()")
        compare(kinds, ['cisd', 'mss_weak'], 'audit keeps C and B')
        page.set_viewport_size({'width':390,'height':844})
        page.select_option('#languageSelect','vi')
        for toggle, wanted in [(False, 0), (True, 0), (True, 0)]:   # C+B only: nothing to draw with the layer on or off
            if toggle:
                page.evaluate("document.getElementById('toggleReversal').click()")
            page.evaluate('new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(1))))')
            dom = page.evaluate(DOM)
            texts = [cmd for cmd in dom['drawn'] if cmd[0]=='fillText' and cmd[1].startswith(('MSS ', 'CISD '))]
            compare(len(texts), wanted, 'mobile reversal labels')
            compare(bool(dom['signal']), bool(wanted), 'banner')
        print('PASS simultaneous C+B -> NO Major annotation (audit-only), C and B kept in the audit, FVG gated, EN/VI mobile')
        return
    if not baseline:
        # A true revision, identical retry, a missing close, then late repair.
        # The SSE reset must lead to a fresh snapshot, never a shifted append.
        n = len(rows)
        last = rows[-1]
        price = last['close']
        fx.add(n-1, last['open'], last['high']+10, last['low'], price)
        series.step()
        page.wait_for_function('MSASStudio.snapshot().candles.at(-1).revision===2')
        series.step()
        revised = series.snapshot()['candles']
        compare(revised[-1]['revision'], 2, 'revision after retry')
        compare(page.evaluate('JSON.parse(JSON.stringify(MSASStudio.snapshot().headAnalysis))'),
                page.evaluate(COLD, [revised, POLICY]), 'corrected head')
        fx.add(n+1, price, price+1, price-1, price)
        fx.now = T0 + (n+2)*M1 + 1
        series.step()
        page.wait_for_function("document.body.classList.contains('live-gap')")
        compare(page.evaluate('MSASStudio.snapshot().head'), n-1, 'frozen during gap')
        compare(page.evaluate(VISIBLE), [True, True, 'repair'], 'chart stays visible during gap')
        fx.add(n, price, price+2, price-2, price)
        series.step()
        page.wait_for_function("i=>!document.body.classList.contains('live-gap') && MSASStudio.snapshot().head===i", arg=n+1)
        restored = series.snapshot()['candles']
        state = page.evaluate('JSON.parse(JSON.stringify(MSASStudio.snapshot()))')
        compare(state['candles'], restored, 'restored history')
        compare(state['analysis'], page.evaluate(COLD, [restored, POLICY]), 'restored head')
        # A candle the venue never had: the series must not stay frozen (or blank) for ever.
        fx.add(n+3, price, price+1, price-1, price)
        fx.now = T0 + (n+4)*M1 + 1
        for _ in range(series.GAP_ANSWERS):
            series._repair_due = 0
            series.step()
        page.wait_for_function("i=>!document.body.classList.contains('live-gap') && MSASStudio.snapshot().head===i", arg=n+2)
        compare(page.evaluate(VISIBLE), [True, True, 'missing'], 'provider gap is shown, not blocking')
        fx.add(n+4, price, price+1, price-1, price)
        fx.now = T0 + (n+5)*M1 + 1
        series.step()
        page.wait_for_function("i=>MSASStudio.snapshot().head===i", arg=n+3)
        print('PASS correction, retry, gap freeze, reset, rebuilt view, permanent provider gap')
    print('prefixes', len(rows), 'signals', signals, 'negative stale DOM rejected', flush=True)


if __name__ == '__main__':
    with sync_playwright() as p:
        app = p.chromium.launch(executable_path=os.getenv('MSAS_BROWSER_EXECUTABLE') or shutil.which('chromium'))
        try:
            if '--baseline' not in sys.argv:
                run(app, None, False, True)          # the C+B fixture pins the V7.1 selection: filter open
            for path in [ROOT/'samples/XAUUSD_M15_10Hours.csv', next((ROOT/'samples/normalized').glob('XAU*.csv'))]:
                run(app, path, '--baseline' in sys.argv, True)       # owner-approved XAU40 / XAU48 values: filter open
                if '--baseline' not in sys.argv:
                    run(app, path, False, False)                     # the new default (20-40 %): live head == cold analysis, new pins
        finally:
            app.close()
