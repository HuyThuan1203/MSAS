"""Shared helpers for the lane U1 chart tests (tests/test_fb_u1_*.py): a page opener with a device pixel ratio, a
deterministic candle-shape fixture, real-mouse drag helpers and the viewport/domain readers. Real Chromium and a real
server only (tests/v71_ui_harness.py); nothing here fakes the renderer."""
from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests')]
import v71_ui_harness as H  # noqa: E402,F401

BG = (198, 210, 223)          # #c6d2df, the solid chart canvas


# Canvas call recorder for #chart: a frame starts at clearRect; records strokes (colour, width, path) and texts.
TRACE = r"""
window.__ops=[];
(()=>{const P=CanvasRenderingContext2D.prototype,wrap=(n,f)=>{const o=P[n];P[n]=function(...a){if(this.canvas&&this.canvas.id==='chart')f(this,a);return o.apply(this,a);};};
 let path=[];
 wrap('clearRect',()=>{window.__ops=[];path=[];});
 wrap('beginPath',()=>{path=[];});
 wrap('moveTo',(c,a)=>path.push(['M',a[0],a[1]]));
 wrap('lineTo',(c,a)=>path.push(['L',a[0],a[1]]));
 wrap('stroke',c=>window.__ops.push(['stroke',String(c.strokeStyle),c.lineWidth,path.slice(),[...c.getLineDash()]]));
 wrap('fillText',(c,a)=>window.__ops.push(['text',String(a[0]),a[1],a[2]]));
 wrap('fillRect',(c,a)=>window.__ops.push(['rect',String(c.fillStyle),a[0],a[1],a[2],a[3],c.globalAlpha]));
})();
"""


def open_page(browser, base, w=1440, h=900, dpr=1, path='/?diagnostics=1', storage=None, touch=False, locale='en-US',
              wait_replay=True, init=()):
    """Like H.open_page with a device scale factor. ``storage`` is a JS snippet run once before the page scripts."""
    ctx = browser.new_context(viewport={'width': w, 'height': h}, device_scale_factor=dpr, has_touch=touch,
                              reduced_motion='reduce', locale=locale)
    page = ctx.new_page()
    page.errs = []
    page.on('pageerror', lambda e: page.errs.append('pageerror: ' + str(e)))
    page.on('console', lambda m: page.errs.append('console: ' + m.text)
            if m.type == 'error' and 'favicon' not in m.text else None)
    for script in init:
        page.add_init_script(script)
    if storage:
        page.add_init_script("if(!sessionStorage.getItem('u1seed')){%s;sessionStorage.setItem('u1seed','1');}" % storage)
    page.goto(base + path, wait_until='networkidle')
    if wait_replay:
        page.wait_for_function("window.MSASStudio&&MSASStudio.viewport&&document.querySelector('#progressCount').textContent.includes('/ 40')")
    page.wait_for_timeout(200)
    return ctx, page


def shapes_csv() -> bytes:
    """60 M15 candles, deterministic: up/down with long wicks, dojis (open == close), tiny bodies, small down bodies."""
    rows = ['Timestamp,Open,High,Low,Close,Volume']
    t, p = datetime(2025, 1, 1), 3000.0
    for i in range(60):
        k = i % 6
        if k == 0:
            o, c, h, lo = p, p + 14, p + 26, p - 9
        elif k == 1:
            o, c, h, lo = p, p - 14, p + 9, p - 26
        elif k == 2:
            o, c, h, lo = p, p, p + 18, p - 18
        elif k == 3:
            o, c, h, lo = p, p - 0.06, p + 16, p - 16
        elif k == 4:
            o, c, h, lo = p, p + 0.06, p + 16, p - 16
        else:
            o, c, h, lo = p, p - 6, p + 3, p - 9
        rows.append(f'{t:%Y-%m-%d %H:%M:%S},{o:.2f},{h:.2f},{lo:.2f},{c:.2f},100')
        p, t = c, t + timedelta(minutes=15)
    return '\n'.join(rows).encode()


def import_csv(base: str, data: bytes, name: str) -> str:
    q = urllib.parse.urlencode({'filename': name, 'label': name.rsplit('.', 1)[0], 'date_order': 'auto'})
    req = urllib.request.Request(base + '/api/import?' + q, data=data, method='POST',
                                 headers={'Content-Type': 'application/octet-stream'})
    return json.load(urllib.request.urlopen(req, timeout=60))['dataset']['id']


def goto_index(page, index):
    page.evaluate("i=>{const s=document.getElementById('scrubber');s.value=String(i);s.dispatchEvent(new Event('input',{bubbles:true}));}", index)
    page.wait_for_function('i=>MSASStudio.snapshot().current===i', arg=index)
    page.wait_for_timeout(250)


def vp(page):
    return page.evaluate('MSASStudio.viewport()')


def box(page):
    return page.locator('#chart').bounding_box()


def plot_center(page):
    b, v = box(page), vp(page)
    return b['x'] + v['left'] + v['innerW'] / 2, b['y'] + (v['top'] + v['bottom']) / 2


def axis_x(page):
    """Client x inside the right price-axis margin."""
    b, v = box(page), vp(page)
    return b['x'] + v['left'] + v['innerW'] + (v['w'] - v['left'] - v['innerW']) / 2   # the axis is all that is right of the plot (Feedback 6, A)


# ---- drawing templates (Feedback 6, B: one menu, "Save as", conflicts are asked about) ----
def templates_open(page, opener='#drawPresetManage'):
    if not page.is_visible('#drawPresetPanel'):
        page.click(opener)
    page.wait_for_selector('#drawPresetSaveAs, #drawPresetName')


def template_save(page, name, replace=False, text=None, opener='#drawPresetManage'):
    templates_open(page, opener)
    if page.is_visible('#drawPresetSaveAs'):
        page.click('#drawPresetSaveAs')
    page.fill('#drawPresetName', name)
    if text is not None:
        page.set_checked('#drawPresetText', text)
    page.click('#drawPresetSave')
    if replace:
        page.click('#drawPresetReplace')


def template_act(page, name, act):
    """act: apply | default | rename | delete"""
    templates_open(page)
    page.locator('#drawPresetList li').filter(has=page.locator('[data-act=apply]').get_by_text(name, exact=True)).locator(f'[data-act={act}]').click()


def template_names(page):
    templates_open(page)
    names = page.locator('#drawPresetList [data-act=apply]').all_inner_texts()
    page.keyboard.press('Escape')
    return names


def template_rename(page, name, new):
    template_act(page, name, 'rename')
    page.fill('#drawPresetRename', new)
    page.keyboard.press('Enter')


def park(page):
    """Park the pointer at the plot corner: no crosshair / tooltip in the pixels."""
    b = box(page)
    page.mouse.move(b['x'] + b['width'] - 5, b['y'] + 5)
    page.wait_for_timeout(200)


def drag(page, x0, y0, dx, dy, steps=20, release_at=None):
    """Real mouse drag. Returns the viewport sampled while the button is still down. ``release_at`` = (x, y) moves
    there (e.g. outside the canvas) before releasing."""
    page.mouse.move(x0, y0)
    page.mouse.down()
    for i in range(1, steps + 1):
        page.mouse.move(x0 + dx * i / steps, y0 + dy * i / steps)
        page.wait_for_timeout(16)
    mid = vp(page)
    if release_at:
        page.mouse.move(*release_at, steps=4)
    page.mouse.up()
    page.wait_for_timeout(220)
    return mid


def zoom(page, notches):
    """Wheel notches over the plot (negative = zoom in), pointer parked afterwards."""
    cx, cy = plot_center(page)
    page.mouse.move(cx, cy)
    for _ in range(abs(notches)):
        page.mouse.wheel(0, 100 if notches > 0 else -100)
        page.wait_for_timeout(60)
    park(page)


def domain(v):
    return (v['min'], v['max'])


def open_live(browser, base, w=1440, h=900, init=(), touch=False):
    """Page on the in-process live gateway of tests/test_v71_ui_live.py (``Live``): waits for the live series."""
    ctx = browser.new_context(viewport={'width': w, 'height': h}, reduced_motion='reduce', locale='en-US', has_touch=touch)
    page = ctx.new_page()
    page.errs = []
    page.on('pageerror', lambda e: page.errs.append('pageerror: ' + str(e)))
    page.on('console', lambda m: page.errs.append('console: ' + m.text)
            if m.type == 'error' and 'favicon' not in m.text else None)
    for script in init:
        page.add_init_script(script)
    page.goto(base + '/?diagnostics=1')
    page.wait_for_function('window.MSASStudio&&MSASStudio.viewport&&MSASStudio.isLive()')
    page.wait_for_timeout(400)
    return ctx, page
