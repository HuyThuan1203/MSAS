"""V7 G3 end-to-end latency: gateway receive -> SSE -> real Chromium frame.

Private diagnostic (never commit output). Starts the real LiveManager against
Binance Spot (REST = V6 path or WS = V7 path), the real HTTP/SSE server and
headless Chromium on the same machine (one clock). For every candle event the
page records the browser receive time and the next animation frame after
``MSASStudio.setPartial/appendClosed`` ran, and joins it with the event's
``trace.receive_ms`` (gateway receive) and ``source_event_ms`` (venue time).

  python scripts/perf/v7_browser_latency.py --transport ws --minutes 5 --out qa-artifacts/v7

Limitations: localhost (no LAN hop), headless frame callback ~= paint start,
venue time corrected by one Binance /time offset (uncertainty = min RTT / 2).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / 'app'), str(ROOT / 'scripts' / 'perf')]
from playwright.sync_api import sync_playwright  # noqa: E402

import server  # noqa: E402
from market_gateway import config as C  # noqa: E402
from market_gateway.manager import LiveManager  # noqa: E402
from v7_latency_probe import clock_offset, dist  # noqa: E402

HOOK = r"""
(()=>{
 window.__lat=[];window.__last=null;
 const ES=window.EventSource;
 window.EventSource=function(url,opt){
  const es=new ES(url,opt);
  for(const t of ['candle.partial','candle.closed','candle.corrected','message'])
   es.addEventListener(t,e=>{try{window.__last={recv:Date.now(),data:JSON.parse(e.data)};}catch(_){}});
  return es;
 };
 window.EventSource.prototype=ES.prototype;
 const wrap=()=>{
  const S=window.MSASStudio;if(!S||S.__wrapped)return !!S;
  for(const name of ['setPartial','appendClosed']){
   const f=S[name].bind(S);
   S[name]=(c)=>{
    const a=window.__last,called=Date.now(),r=f(c);
    requestAnimationFrame(()=>{const frame=Date.now();
     if(a&&a.data&&a.data.candle&&c&&a.data.candle.open_ms===c.open_ms&&window.__lat.length<200000)
      window.__lat.push({type:a.data.type,transport:a.data.transport,finality:a.data.finality||null,
       receive_ms:a.data.trace&&a.data.trace.receive_ms,commit_ms:a.data.trace&&a.data.trace.commit_ms,
       publish_ms:a.data.trace&&a.data.trace.publish_ms,emit_ms:a.data.emit_ms,source_event_ms:a.data.source_event_ms,
       close_ms:a.data.candle.close_ms,browser_recv:a.recv,called,frame,result:r===undefined?null:r});});
    return r;};
  }
  S.__wrapped=true;return true;
 };
 const iv=setInterval(()=>{if(wrap())clearInterval(iv);},20);
})();
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--transport', choices=['ws', 'rest'], default='ws')
    ap.add_argument('--symbol', default='BTCUSDT')
    ap.add_argument('--tf', default='M1')
    ap.add_argument('--minutes', type=float, default=5)
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    tag = f'browser_{a.transport}_{a.symbol}_{a.tf}_{time.strftime("%Y%m%dT%H%M%S")}'
    clk = clock_offset()
    off = clk['offset_ms']
    tmp = tempfile.mkdtemp(prefix='msas_v7_browser_')
    cfg = C.load(path=os.devnull, overrides={'realtime': {
        'enabled': True, 'transport': a.transport, 'fallback_providers': [], 'engine_worker': 'auto',
        'autostart': [{'provider': 'binance', 'symbol': a.symbol, 'timeframes': [a.tf]}]},
        'storage': {'data_dir': tmp}}, env={})
    mgr = LiveManager(cfg)
    server.LIVE = mgr
    mgr.start()
    key = f'binance:{a.symbol}:{a.tf}'
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and mgr.get(key).status != 'live':
        time.sleep(0.5)
    rows = []
    errors = []
    with ThreadingHTTPServer(('127.0.0.1', 0), server.Handler) as http:
        threading.Thread(target=http.serve_forever, daemon=True).start()
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={'width': 1440, 'height': 900})
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.add_init_script(HOOK)
            page.goto(f'http://127.0.0.1:{http.server_port}/')
            page.wait_for_function('window.MSASStudio?.isLive() && window.MSASStudio.__wrapped', timeout=60000)
            end = time.monotonic() + a.minutes * 60
            while time.monotonic() < end:
                time.sleep(5)
                rows += page.evaluate('()=>window.__lat.splice(0)')
            shot = out / f'{tag}.png'
            page.screenshot(path=str(shot))
            browser.close()
        http.shutdown()
    status = mgr.get(key).status_view()
    engine = mgr.engine.status() if mgr.engine else None
    mgr.stop()

    def lat(sel, f):
        return dist([f(r) for r in rows if sel(r) and f(r) is not None])
    partial = lambda r: r['type'] == 'candle.partial'
    closed = lambda r: r['type'] == 'candle.closed'
    summary = {
        'tag': tag, 'transport': a.transport, 'symbol': a.symbol, 'tf': a.tf, 'minutes': a.minutes,
        'clock': clk, 'events': len(rows), 'page_errors': errors[:5], 'final_status': status.get('status'),
        'stream_transport_at_end': status.get('transport'), 'engine': engine,
        'partial_gateway_receive_to_frame_ms': lat(partial, lambda r: r['frame'] - r['receive_ms'] if r['receive_ms'] else None),
        'partial_sse_to_frame_ms': lat(partial, lambda r: r['frame'] - r['browser_recv']),
        'partial_venue_event_to_frame_ms': lat(partial, lambda r: r['frame'] + off - r['source_event_ms'] if r['source_event_ms'] else None),
        'closed_gateway_receive_to_frame_ms': lat(closed, lambda r: r['frame'] - r['receive_ms'] if r['receive_ms'] else None),
        'closed_candle_end_to_frame_ms': lat(closed, lambda r: r['frame'] + off - r['close_ms']),
        'closed_receive_to_commit_ms': lat(closed, lambda r: r['commit_ms'] - r['receive_ms'] if r['commit_ms'] and r['receive_ms'] else None),
        'closed_results': sorted({str(r['result']) for r in rows if closed(r)}),
        'screenshot': str(shot),
        'limitations': ['localhost only (no LAN)', 'frame = first requestAnimationFrame after the studio call',
                        'venue clock offset uncertainty = min RTT / 2'],
    }
    (out / f'{tag}.summary.json').write_text(json.dumps(summary, indent=1), encoding='utf-8')
    (out / f'{tag}.rows.jsonl').write_text('\n'.join(json.dumps(r) for r in rows), encoding='utf-8')
    print(json.dumps({k: v for k, v in summary.items() if k not in ('clock', 'limitations')}, indent=1))


if __name__ == '__main__':
    main()
