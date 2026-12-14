"""Private diagnostic collector. One real venue per process. Never upload its output."""
import argparse
import asyncio
import copy
import json
import os
from pathlib import Path
import shutil
import time
from threading import Thread
from http.server import ThreadingHTTPServer

from playwright.async_api import async_playwright
from v6_browser_parity import COLD, DOM, TRACE, check_dom, compare, server
from market_gateway import config
from market_gateway.manager import LiveManager


async def prepare(browser, base):
    page = await browser.new_page(viewport={'width': 1500, 'height': 920})
    await page.add_init_script(TRACE)
    await page.goto(base + '/?diagnostics=1')
    await page.wait_for_function("document.querySelector('#progressCount').textContent.includes('40')")
    return page


async def watch(page, key, out, seconds):
    summary = dict(series=key, seconds=0, updates=0, frames=0, over100ms=0, over1s=0, status='INCOMPLETE')
    name = key.replace(':', '-')
    start = None
    try:
        await page.evaluate('k=>MSASLive.open(k)', key)
        series = server.LIVE.get(key)
        start = time.monotonic()
        previous = None
        last_id = 0
        with (out / (name+'.jsonl')).open('x', encoding='utf8') as log:
            while True:
                snap = series.snapshot()
                live = snap['live']
                if live['provider'] != key.split(':')[0] or live['status'] != 'live' or live['gaps']:
                    raise ValueError('unhealthy gateway ' + live['status'])
                rows = snap['candles']
                marker = (len(rows), sum(c['revision'] for c in rows))
                if marker != previous:
                    await page.wait_for_function("""m=>{
                      const s=MSASStudio.snapshot();
                      return s.candles.length===m[0] && s.candles.reduce((n,c)=>n+c.revision,0)===m[1]
                    }""", arg=list(marker), timeout=5000)
                    await page.evaluate('()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r())))')
                    ui = await page.evaluate('JSON.parse(JSON.stringify(MSASStudio.snapshot()))')
                    cold = await page.evaluate(COLD, rows)
                    dom = await page.evaluate(DOM)
                    events = [e for e in ui['trace'] if e['id'] > last_id and e['subscription_id'] == key]
                    record = dict(status=live, events=events, levels=dom['levels'], at=time.time())
                    if previous is None:
                        record['initial'] = rows
                    print(json.dumps(record), file=log, flush=True)
                    compare(ui['candles'], rows, 'gateway vs UI')
                    compare(ui['headAnalysis'], cold, 'cold vs live')
                    compare(ui['analysis'], cold, 'visible analysis')
                    check_dom(dom, cold, len(rows)-1)
                    if previous is not None and (len(events) != 1 or marker[0]-previous[0] > 1):
                        raise ValueError('unobserved intermediate update or resync')
                    for e in events:
                        last_id = e['id']
                        summary['updates'] += 1
                        if 'frame' in e:
                            summary['frames'] += 1
                            frame_ms = await page.evaluate('performance.timeOrigin') + e['frame']
                            print(json.dumps(dict(frame_ms=frame_ms, id=e['id'],
                                                  receive_to_frame_ms=frame_ms-e['received_ms'],
                                                  end_to_frame_ms=frame_ms-e['candle']['close_ms'])), file=log, flush=True)
                            summary['over100ms'] += int(frame_ms-e['received_ms'] > 100)
                            summary['over1s'] += int(frame_ms-e['candle']['close_ms'] > 1000)
                    previous = marker
                if time.monotonic()-start >= seconds:
                    break
                await asyncio.sleep(.75)
        if summary['updates'] and summary['frames'] == summary['updates']:
            summary['status'] = 'OBSERVED'
    except Exception as exc:
        summary['error'] = type(exc).__name__
        summary['stage'] = str(exc).split(':')[0][:80] if isinstance(exc, (AssertionError, ValueError)) else 'browser or bootstrap'
        series = server.LIVE.get(key)
        if series:
            summary['gateway'] = series.status_view()['status']
    finally:
        if start is not None:
            summary['seconds'] = round(time.monotonic()-start, 2)
        print(json.dumps(summary), flush=True)
        (out / (name+'.json')).write_text(json.dumps(summary), encoding='utf8')
        await page.close()
    return summary['status'] == 'OBSERVED'


async def run(args):
    out = args.out.resolve()
    if out.is_relative_to(Path(__file__).resolve().parents[1]):
        raise ValueError('Use a fresh private directory outside the checkout')
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    cfg = copy.deepcopy(config.DEFAULTS)
    cfg['realtime'].update(enabled=True, default_provider=args.provider, fallback_providers=[], autostart=[])
    cfg['storage']['data_dir'] = str(out / 'data')
    server.configure(cfg)
    server.LIVE = LiveManager(cfg)
    keys = [f'{args.provider}:{s}:{tf}' for s in ['BTCUSDT','ETHUSDT','SOLUSDT'] for tf in ['M1','M5','M15']]
    if args.single:
        keys = keys[:1]
    with ThreadingHTTPServer(('127.0.0.1', 0), server.Handler) as http:
        Thread(target=http.serve_forever, daemon=True).start()
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(executable_path=os.getenv('MSAS_BROWSER_EXECUTABLE') or shutil.which('chromium'))
                try:
                    base = f'http://127.0.0.1:{http.server_port}'
                    pages = [await prepare(browser, base) for _ in keys]
                    return all(await asyncio.gather(*(watch(p, k, out, args.seconds)
                                                      for p, k in zip(pages, keys))))
                finally:
                    await browser.close()
        finally:
            server.LIVE.stop()
            http.shutdown()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('provider', choices=['binance','bybit'])
    parser.add_argument('--seconds', type=int, default=10800)
    parser.add_argument('--single', action='store_true', help='BTCUSDT M1 smoke only')
    parser.add_argument('--out', type=Path, required=True)
    raise SystemExit(0 if asyncio.run(run(parser.parse_args())) else 1)
