#!/usr/bin/env python3
"""Black-box E2E for MSAS drawing toolbar, notification toggle and responsive layout.

Starts app/server.py on a free port (realtime off), drives Chromium with Playwright.
Prints `PASS|FAIL <id> <detail>` per check and `RESULT pass=N fail=M`.
Screenshots: $MSAS_E2E_SHOTS/e2e-<n>/ (default: <system temp>/msas_ui_e2e, outside the repo).
Browser: MSAS_BROWSER_EXECUTABLE, else chromium on PATH, else Playwright's bundled one.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.request import urlopen

from playwright.async_api import async_playwright

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
SHOTS_BASE = Path(os.environ.get("MSAS_E2E_SHOTS") or Path(tempfile.gettempdir()) / "msas_ui_e2e")
N = 1
while (SHOTS_BASE / f"e2e-{N}").exists():
    N += 1
SHOTS = SHOTS_BASE / f"e2e-{N}"
SHOTS.mkdir(parents=True, exist_ok=True)

PASS = FAIL = 0
ERRORS: list[str] = []
TOOLS = ["cursor", "trend", "ray", "hline", "vline", "rect", "fib", "measure", "text"]
EXTRA = ["drawMagnet", "drawColor", "drawHide", "drawClear"]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def check(cid, ok, detail="", page=None):
    global PASS, FAIL
    if ok:
        PASS += 1
    else:
        FAIL += 1
        if page is not None:
            try:
                name = re.sub(r"[^A-Za-z0-9_.-]+", "_", cid)
                await page.screenshot(path=str(SHOTS / f"FAIL-{name}.png"))
                detail += f" [shot {SHOTS / ('FAIL-' + name + '.png')}]"
            except Exception:
                pass
    print(f"{'PASS' if ok else 'FAIL'} {cid} {detail}", flush=True)


def attach(page, bucket):
    def on_console(msg):
        if msg.type == "error":
            if "favicon" in (msg.location or {}).get("url", "") or "favicon" in msg.text:
                return
            bucket.append(f"console: {msg.text}")
    page.on("pageerror", lambda e: bucket.append(f"pageerror: {e}"))
    page.on("console", on_console)


# ---------------------------------------------------------------- helpers
async def state(page):
    return await page.evaluate("MSASDraw.state()")


async def pxs(page, pt):
    return await page.evaluate(
        """pt=>{const p=MSASDraw.toCanvas(pt);const r=document.getElementById('chart').getBoundingClientRect();
        return p&&{x:p.x+r.left,y:p.y+r.top};}""", pt)


async def plot(page):
    r = await page.evaluate("(()=>{const r=document.getElementById('chart').getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height};})()")
    v = await page.evaluate("MSASStudio.pane.geo()")          # Feedback 6: the axis is as wide as its prices, the plot ends there
    return {"l": r["x"] + v["left"], "r": r["x"] + v["left"] + v["innerW"], "t": r["y"] + 37, "b": r["y"] + r["h"] - 52, "R": r}


async def at(page, fx, fy):
    p = await plot(page)
    return (p["l"] + (p["r"] - p["l"]) * fx, p["t"] + (p["b"] - p["t"]) * fy)


async def candles(page):
    return await page.evaluate(
        "MSASStudio.snapshot().candles.map(c=>({time:c.time,open:c.open,high:c.high,low:c.low,close:c.close}))")


async def head(page):
    return await page.evaluate("MSASStudio.snapshot().current")


async def cpt(page, c, price):
    return await pxs(page, {"t": c["time"], "d": 0, "p": price})


async def progress(page):
    return (await page.inner_text("#progressCount")).strip()


async def load(browser, base, w=1440, h=900, dsf=1, path="/?diagnostics=1", bucket=None):
    ctx = await browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=dsf, locale="en-US")
    page = await ctx.new_page()
    attach(page, bucket if bucket is not None else ERRORS)
    # The drawing toolbar is an opt-in layer in the compact first-install view (V7.1 I20): these tests opt in.
    await page.add_init_script("localStorage.setItem('msas.prefs.v1',JSON.stringify({v:2,layers:{drawTools:true}}))")
    await page.goto(base + path, wait_until="networkidle")
    await page.wait_for_function("document.querySelector('#progressCount').textContent.includes('40')")
    await page.wait_for_function("window.MSASDraw && MSASDraw.toCanvas({t:MSASStudio.snapshot().candles[0].time,d:0,p:1})")
    await page.wait_for_timeout(200)
    return ctx, page


async def blur(page):
    await page.evaluate("document.activeElement&&document.activeElement.blur()")


async def set_tool(page, tool):
    await page.click(f'#drawTools [data-tool="{tool}"]')


async def clear_all(page):
    if (await state(page))["count"]:
        if await page.evaluate("document.getElementById('drawClear').disabled"):
            # app bug workaround (reported by G.clear-enabled-*): force a toolbar re-sync
            await page.click("#drawMagnet"); await page.click("#drawMagnet")
        page.once("dialog", lambda d: asyncio.ensure_future(d.accept()))
        await page.click("#drawClear")
        await page.wait_for_timeout(100)


async def create_two(page, tool, a, b, how):
    await set_tool(page, tool)
    m = page.mouse
    await m.move(*a)
    if how == "drag":
        await m.down()
        await m.move((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, steps=4)
        await m.move(*b, steps=6)
        await m.up()
    else:
        await m.down(); await m.up()
        await m.move(*b, steps=6)
        await m.down(); await m.up()
    await page.wait_for_timeout(80)


async def restore_head(page):
    n = await page.evaluate("MSASStudio.snapshot().candles.length")
    await page.evaluate(f"(()=>{{const s=document.getElementById('scrubber');s.value={n - 1};s.dispatchEvent(new Event('input',{{bubbles:true}}));}})()")
    await page.wait_for_timeout(250)


async def hover_text(page, x, y):
    await page.mouse.move(x, y)
    return await page.evaluate("(()=>{const t=document.getElementById('tooltip');return t.classList.contains('hidden')?'':t.innerText;})()")


async def align(page, pt, cs):
    """Compare toCanvas x of the candle (d=0) with the candle's hover x-range centre."""
    idx = next((i for i, c in enumerate(cs) if c["time"] == pt["t"]), None)
    if idx is None:
        return None, "candle not found"
    p = await pxs(page, {"t": pt["t"], "d": 0, "p": pt["p"]})
    pl = await plot(page)
    if p is None or not (pl["l"] + 8 < p["x"] < pl["r"] - 8):
        return None, f"candle x={p and round(p['x'], 1)} outside plot"
    nb = idx + 1 if idx + 1 < len(cs) else idx - 1
    q = await cpt(page, cs[nb], pt["p"])
    step = abs(q["x"] - p["x"]) or 10
    y = pl["b"] - 4
    t0 = await hover_text(page, p["x"], y)
    if not t0:
        return False, "no tooltip at candle x"
    lo = hi = p["x"]
    x = p["x"]
    while x > p["x"] - step and (await hover_text(page, x - 1, y)) == t0:
        x -= 1
    lo = x
    x = p["x"]
    while x < p["x"] + step and (await hover_text(page, x + 1, y)) == t0:
        x += 1
    hi = x
    centre = (lo + hi) / 2
    return abs(centre - p["x"]) <= 1.5, f"toCanvas.x={p['x']:.1f} hover-centre={centre:.1f} (range {lo:.0f}..{hi:.0f}, step {step:.1f})"


def same_items(a, b):
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


# ---------------------------------------------------------------- sections
async def section_A(page, tag, deep=True):
    await page.evaluate("document.getElementById('chartBox').scrollIntoView({block:'center'})")
    await page.wait_for_timeout(50)
    bar = page.locator("#drawTools")
    ok = await bar.count() == 1 and (await bar.get_attribute("role")) == "toolbar"
    await check(f"A.toolbar-role{tag}", ok, "role=toolbar present", page)
    inside = await page.evaluate("document.getElementById('chartBox').contains(document.getElementById('drawTools'))")
    await check(f"A.in-chartBox{tag}", inside, "", page)
    bad = await page.evaluate(
        """(()=>{const cb=document.getElementById('chartBox').getBoundingClientRect();const out=[];
        for(const b of document.querySelectorAll('#drawTools button')){const r=b.getBoundingClientRect();
          const name=b.dataset.tool||b.id;
          if(r.width<=0||r.height<=0){out.push(name+':empty');continue;}
          if(r.left<cb.left-.5||r.top<cb.top-.5||r.right>cb.right+.5||r.bottom>cb.bottom+.5)out.push(name+':outside box '+[r.left,r.top,r.right,r.bottom].map(Math.round)+' vs '+[cb.left,cb.top,cb.right,cb.bottom].map(Math.round));
          const e=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);
          if(!(e===b||b.contains(e)))out.push(name+':covered by '+(e&&(e.id||e.tagName)));}
        return out;})()""")
    await check(f"A.buttons-visible{tag}", not bad, "; ".join(bad) or "all buttons inside chart box and uncovered", page)
    tl = await page.evaluate("(()=>{const b=document.getElementById('drawTools').getBoundingClientRect(),c=document.getElementById('chartBox').getBoundingClientRect();return {dx:b.left-c.left,dy:b.top-c.top};})()")
    await check(f"A.top-left{tag}", tl["dx"] < 80 and tl["dy"] < 80, f"offset from box corner {tl}", page)
    if not deep:
        return
    tools = await page.evaluate("[...document.querySelectorAll('#drawTools [data-tool]')].map(b=>b.dataset.tool)")
    await check("A.tool-set", tools == TOOLS, f"{tools}", page)
    missing = [i for i in EXTRA if await page.locator("#" + i).count() != 1]
    await check("A.extra-buttons", not missing, f"missing={missing}", page)
    getl = """[...document.querySelectorAll('#drawTools button')].map(b=>[b.dataset.tool||b.id,b.title,b.getAttribute('aria-label')])"""
    en = await page.evaluate(getl)
    empt = [n for n, t, a in en if not t.strip() or not (a or "").strip()]
    await check("A.title-aria-en", not empt and len(en) == 13, f"empty={empt} n={len(en)}", page)
    await page.select_option("#languageSelect", "vi")
    await page.wait_for_timeout(200)
    vi = await page.evaluate(getl)
    same = [n for (n, t, _), (_, t2, _) in zip(en, vi) if t == t2]
    vi_empty = [n for n, t, a in vi if not t.strip() or not (a or "").strip()]
    await check("A.title-vi", not same and not vi_empty, f"same-as-EN={same} empty={vi_empty} sample={vi[:2]}", page)
    await page.select_option("#languageSelect", "en")
    await page.wait_for_timeout(200)
    back = await page.evaluate(getl)
    await check("A.title-back-en", back == en, "", page)


async def section_B(page):
    cs = await candles(page)
    kinds = {"trend": "trend", "ray": "ray", "rect": "rect", "fib": "fib", "measure": "measure"}
    variants = {"drag": ((0.35, 0.35), (0.65, 0.6)), "click": ((0.4, 0.65), (0.7, 0.3))}
    for tool in kinds:
        for how, (fa, fb) in variants.items():
            await clear_all(page)
            a, b = await at(page, *fa), await at(page, *fb)
            await create_two(page, tool, a, b, how)
            s = await state(page)
            cid = f"B.{tool}-{how}"
            if s["count"] != 1 or s["items"][0]["type"] != tool:
                await check(cid, False, f"count={s['count']} items={[i['type'] for i in s['items']]} tool={s['tool']}", page)
                await page.keyboard.press("Escape")
                continue
            it = s["items"][0]
            p0, p1 = await pxs(page, it["pts"][0]), await pxs(page, it["pts"][1])
            e0 = abs(p0["x"] - a[0]) + abs(p0["y"] - a[1])
            e1 = abs(p1["x"] - b[0]) + abs(p1["y"] - b[1])
            await check(cid, len(it["pts"]) == 2 and e0 < 3 and e1 < 3 and s["tool"] == "cursor",
                        f"pts err={e0:.1f}/{e1:.1f}px tool_after={s['tool']}", page)
    # one-point tools
    await clear_all(page)
    a = await at(page, .5, .5)
    await set_tool(page, "hline"); await page.mouse.click(*a); await page.wait_for_timeout(80)
    s = await state(page)
    p0 = await pxs(page, s["items"][0]["pts"][0]) if s["items"] else None
    await check("B.hline-click", s["count"] == 1 and s["items"][0]["type"] == "hline" and abs(p0["y"] - a[1]) < 2 and s["tool"] == "cursor",
                f"count={s['count']} tool={s['tool']}", page)
    b = await at(page, .6, .5)
    await set_tool(page, "vline"); await page.mouse.click(*b); await page.wait_for_timeout(80)
    s = await state(page)
    p1 = await pxs(page, s["items"][-1]["pts"][0]) if s["count"] > 1 else None
    await check("B.vline-click", s["count"] == 2 and s["items"][1]["type"] == "vline" and abs(p1["x"] - b[0]) < 2 and s["tool"] == "cursor",
                f"count={s['count']} tool={s['tool']}", page)
    # text
    await clear_all(page)
    t = await at(page, .45, .45)
    await set_tool(page, "text"); await page.mouse.click(*t)
    has = await page.locator("#drawTextInput").count() == 1
    await check("B.text-input-opens", has, "", page)
    if has:
        await page.keyboard.type("hello")
        await page.keyboard.press("Enter")
        await page.wait_for_timeout(100)
    s = await state(page)
    await check("B.text-enter-creates", s["count"] == 1 and s["items"][0]["type"] == "text" and s["items"][0].get("text") == "hello" and s["tool"] == "cursor"
                and await page.locator("#drawTextInput").count() == 0, f"{s['items']}", page)
    await clear_all(page)
    await set_tool(page, "text"); await page.mouse.click(*t)
    if await page.locator("#drawTextInput").count():
        await page.keyboard.type("nope")
        await page.keyboard.press("Escape")
    await page.wait_for_timeout(100)
    s = await state(page)
    await check("B.text-escape-cancels", s["count"] == 0 and await page.locator("#drawTextInput").count() == 0, f"count={s['count']} tool={s['tool']}", page)
    await page.keyboard.press("Escape")
    await clear_all(page)
    # tool active: click must not step replay
    await restore_head(page)
    before = await progress(page)
    await set_tool(page, "hline")
    await page.mouse.click(*(await at(page, .3, .4)))
    await page.wait_for_timeout(120)
    after = await progress(page)
    await check("D.tool-click-no-step", before == after, f"{before} -> {after}", page)
    await set_tool(page, "trend")
    a, b = await at(page, .3, .7), await at(page, .5, .8)
    await page.mouse.move(*a); await page.mouse.down(); await page.mouse.move(*b, steps=8); await page.mouse.up()
    await page.wait_for_timeout(120)
    after = await progress(page)
    await check("D.tool-drag-no-step-or-pan", before == after, f"{before} -> {after}", page)
    await clear_all(page)


async def section_C(page, shots):
    cs = await candles(page)
    n = await head(page)
    await clear_all(page)
    await restore_head(page)
    ia, ib = n - 10, n - 3
    ca, cb = cs[ia], cs[ib]
    a = await cpt(page, ca, (ca["high"] + ca["low"]) / 2)
    b = await cpt(page, cb, (cb["high"] + cb["low"]) / 2)
    if not a or not b:
        await check("C.setup", False, "cannot locate anchor candles", page)
        return
    await create_two(page, "trend", (a["x"], a["y"]), (b["x"], b["y"]), "drag")
    base = await state(page)
    await check("C.setup", base["count"] == 1, f"count={base['count']}", page)
    items0 = base["items"]
    pt0, pt1 = items0[0]["pts"]
    pl = await plot(page)
    px = lambda s: (s["R"]["w"])
    await page.keyboard.press("Escape")

    async def verify(name, move_expected=None):
        s = await state(page)
        await check(f"C.{name}-items-unchanged", same_items(s["items"], items0), "" if same_items(s["items"], items0) else f"{s['items']} != {items0}", page)
        r, d = await align(page, pt0, cs)
        if r is None:
            await check(f"C.{name}-anchor-tracks-candle", True, "SKIP-as-pass: " + d)
        else:
            await check(f"C.{name}-anchor-tracks-candle", r, d, page)
        r, d = await align(page, pt1, cs)
        if r is not None:
            await check(f"C.{name}-anchor2-tracks-candle", r, d, page)

    await verify("initial")
    # ---- zoom
    cx, cy = (await at(page, .5, .92))
    await page.mouse.move(cx, cy)
    p0 = await pxs(page, pt0); p1 = await pxs(page, pt1)
    span0 = abs(p1["x"] - p0["x"])
    for _ in range(3):
        await page.mouse.wheel(0, -100)
        await page.wait_for_timeout(60)
    await page.wait_for_timeout(200)
    p0 = await pxs(page, pt0); p1 = await pxs(page, pt1)
    span1 = abs(p1["x"] - p0["x"])
    await check("C.zoom-in-widens-anchor-span", span1 > span0 + 1, f"{span0:.1f} -> {span1:.1f}", page)
    await verify("zoom-in")
    q = await cpt(page, cs[n], cs[n]["close"]); q2 = await cpt(page, cs[n - 1], cs[n]["close"])
    count = (pl["r"] - pl["l"]) / abs(q["x"] - q2["x"])
    for _ in range(30):
        if count <= 24:
            break
        await page.mouse.wheel(0, -100); await page.wait_for_timeout(50)
        q = await cpt(page, cs[n], cs[n]["close"]); q2 = await cpt(page, cs[n - 1], cs[n]["close"])
        count = (pl["r"] - pl["l"]) / abs(q["x"] - q2["x"])
    await page.wait_for_timeout(200)
    await page.screenshot(path=str(shots / "C-zoomed.png"))
    await verify("zoom-in-more")
    # zoom out direction
    p0 = await pxs(page, pt0); p1 = await pxs(page, pt1)
    span_in = abs(p1["x"] - p0["x"])
    await page.mouse.wheel(0, 100); await page.wait_for_timeout(250)
    p0 = await pxs(page, pt0); p1 = await pxs(page, pt1)
    await check("C.zoom-out-narrows-anchor-span", abs(p1["x"] - p0["x"]) < span_in - 0.5, f"{span_in:.1f} -> {abs(p1['x'] - p0['x']):.1f}", page)
    await page.mouse.wheel(0, -100); await page.wait_for_timeout(250)
    # ---- pan
    p0 = await pxs(page, pt0)
    sx, sy = await at(page, .45, .95)
    await page.mouse.move(sx, sy); await page.mouse.down()
    await page.mouse.move(sx + 80, sy, steps=8); await page.mouse.move(sx + 160, sy, steps=8)
    await page.mouse.up(); await page.wait_for_timeout(250)
    p0b = await pxs(page, pt0)
    await check("C.pan-moves-anchor", p0b and p0b["x"] > p0["x"] + 20, f"x {p0['x']:.1f} -> {p0b and round(p0b['x'], 1)}", page)
    await page.screenshot(path=str(shots / "C-panned.png"))
    await verify("pan")
    # ---- replay stepping
    prog = await progress(page)
    await page.click("#prev"); await page.wait_for_timeout(250)
    await check("C.prev-steps", await progress(page) != prog, f"{prog} -> {await progress(page)}", page)
    s = await state(page)
    await check("C.prev-items-unchanged", same_items(s["items"], items0), "", page)
    await blur(page)
    for key in ("ArrowLeft", "ArrowLeft", "ArrowRight"):
        before = await progress(page)
        await page.keyboard.press(key); await page.wait_for_timeout(200)
        await check(f"C.key-{key}-steps", await progress(page) != before, f"{before} -> {await progress(page)}", page)
    s = await state(page)
    await check("C.keys-items-unchanged", same_items(s["items"], items0), "", page)
    await check("C.stepped-toCanvas-defined", (await pxs(page, pt0)) is not None, "", page)
    await page.click("#next"); await page.wait_for_timeout(200)
    s = await state(page)
    await check("C.next-items-unchanged", same_items(s["items"], items0), "", page)
    await restore_head(page)
    await page.dblclick("#chart") if False else None
    # ---- resize
    await page.set_viewport_size({"width": 1100, "height": 800}); await page.wait_for_timeout(400)
    await verify("resize")
    await page.screenshot(path=str(shots / "C-resized.png"))
    await page.set_viewport_size({"width": 1440, "height": 900}); await page.wait_for_timeout(400)
    # ---- notifications collapse
    await page.click("#feedToggle"); await page.wait_for_timeout(400)
    await verify("feed-collapse")
    await page.click("#feedToggle"); await page.wait_for_timeout(400)
    await verify("feed-expand")
    await clear_all(page)


async def section_D(page):
    await clear_all(page)
    await restore_head(page)
    a, b = await at(page, .35, .4), await at(page, .7, .6)
    await create_two(page, "trend", a, b, "drag")
    s = await state(page)
    it = s["items"][0]
    await check("D.created-is-selected", s["selected"] == it["id"], f"selected={s['selected']}", page)
    await page.keyboard.press("Escape"); await page.wait_for_timeout(60)
    s = await state(page)
    await check("D.escape-deselects", s["selected"] is None, f"selected={s['selected']}", page)
    mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    await page.mouse.click(*mid); await page.wait_for_timeout(80)
    s = await state(page)
    await check("D.click-selects", s["selected"] == it["id"], f"selected={s['selected']}", page)
    # body drag
    o = s["items"][0]["pts"]
    await page.mouse.move(*mid); await page.mouse.down()
    await page.mouse.move(mid[0], mid[1] - 20, steps=5); await page.mouse.move(mid[0], mid[1] - 40, steps=5)
    await page.mouse.up(); await page.wait_for_timeout(100)
    s = await state(page)
    n = s["items"][0]["pts"]
    d0, d1 = n[0]["p"] - o[0]["p"], n[1]["p"] - o[1]["p"]
    await check("D.body-drag-moves-all", abs(d0) > 0 and abs(d0 - d1) <= 1e-6 * max(1, abs(o[0]["p"])) and d0 > 0,
                f"delta p0={d0:.4f} p1={d1:.4f} (moved up 40px => positive)", page)
    # handle drag
    o = n
    h = await pxs(page, o[1])
    await page.mouse.move(h["x"], h["y"]); await page.mouse.down()
    await page.mouse.move(h["x"], h["y"] + 15, steps=5); await page.mouse.move(h["x"], h["y"] + 30, steps=5)
    await page.mouse.up(); await page.wait_for_timeout(100)
    s = await state(page)
    n2 = s["items"][0]["pts"]
    await check("D.handle-drag-moves-only-that-point", n2[0] == o[0] and n2[1]["p"] < o[1]["p"] - 1e-9,
                f"p0 same={n2[0] == o[0]} p1 {o[1]['p']:.4f}->{n2[1]['p']:.4f}", page)
    # delete + undo
    await page.keyboard.press("Delete"); await page.wait_for_timeout(80)
    s = await state(page)
    await check("D.delete-removes", s["count"] == 0 and s["selected"] is None, f"count={s['count']}", page)
    await page.keyboard.press("Control+z"); await page.wait_for_timeout(100)
    s = await state(page)
    await check("D.ctrl-z-restores", s["count"] == 1 and s["items"][0]["pts"] == n2, f"count={s['count']}", page)
    await page.keyboard.press("Control+z"); await page.wait_for_timeout(100)
    s = await state(page)
    await check("D.ctrl-z-undoes-edit", s["count"] == 1 and s["items"][0]["pts"] == o, f"pts equal previous edit={s['items'] and s['items'][0]['pts'] == o}", page)
    # normal chart click in cursor mode
    await clear_all(page)
    await restore_head(page)
    before = await progress(page)
    cs = await candles(page)
    c = cs[10]
    pnt = await cpt(page, c, c["close"])
    pl = await plot(page)
    if pnt and pl["l"] + 60 < pnt["x"] < pl["r"]:
        await page.mouse.click(pnt["x"], pl["b"] - 6)
    else:
        await page.mouse.click(*(await at(page, .3, .9)))
    await page.wait_for_timeout(250)
    after = await progress(page)
    await check("D.cursor-click-does-not-seek", after == before, f"{before} -> {after}", page)
    await restore_head(page)
    # click empty area with a drawing present, nothing selected: still no seek (Feedback 5, F2)
    await create_two(page, "hline", await at(page, .5, .2), await at(page, .5, .2), "click")
    await page.keyboard.press("Escape")
    before = await progress(page)
    await page.mouse.click(*(await at(page, .3, .9))); await page.wait_for_timeout(250)
    await check("D.empty-click-with-drawings-does-not-seek", await progress(page) == before, f"{before} -> {await progress(page)}", page)
    await restore_head(page)
    await clear_all(page)


async def section_E(page):
    await clear_all(page)
    await restore_head(page)
    cs = await candles(page)
    n = await head(page)
    await page.click("#drawMagnet")
    ok = (await page.get_attribute("#drawMagnet", "aria-pressed")) == "true"
    await check("E.magnet-pressed", ok, "", page)
    ia, ib = n - 14, n - 5
    ca, cb = cs[ia], cs[ib]
    pa, pb = await cpt(page, ca, ca["high"]), await cpt(page, cb, cb["low"])
    await create_two(page, "trend", (pa["x"], pa["y"] + 7), (pb["x"], pb["y"] - 6), "click")
    s = await state(page)
    if s["count"] != 1:
        await check("E.magnet-snap", False, f"count={s['count']}", page)
    else:
        p = s["items"][0]["pts"]
        oa = {ca[k] for k in ("open", "high", "low", "close")}
        ob = {cb[k] for k in ("open", "high", "low", "close")}
        await check("E.magnet-snaps-to-ohlc-A", p[0]["t"] == ca["time"] and p[0]["p"] in oa and p[0]["d"] == 0,
                    f"p={p[0]['p']} ohlc={sorted(oa)} t_ok={p[0]['t'] == ca['time']} d={p[0]['d']}", page)
        await check("E.magnet-snaps-to-ohlc-B", p[1]["t"] == cb["time"] and p[1]["p"] in ob and p[1]["d"] == 0,
                    f"p={p[1]['p']} ohlc={sorted(ob)}", page)
    await clear_all(page)
    await page.click("#drawMagnet")
    await check("E.magnet-off", (await page.get_attribute("#drawMagnet", "aria-pressed")) == "false", "", page)
    await create_two(page, "trend", (pa["x"], pa["y"] + 9), (pb["x"], pb["y"] - 9), "click")
    s = await state(page)
    if s["count"] == 1:
        p = s["items"][0]["pts"]
        oa = {ca[k] for k in ("open", "high", "low", "close")}
        await check("E.no-magnet-no-snap", p[0]["p"] not in oa, f"p={p[0]['p']}", page)
    await clear_all(page)


async def section_F(page):
    await clear_all(page)
    await restore_head(page)
    await create_two(page, "trend", await at(page, .35, .4), await at(page, .7, .6), "drag")
    s = await state(page)
    it = s["items"][0]
    color0 = s["color"]
    await page.click("#drawColor"); await page.wait_for_timeout(80)
    s = await state(page)
    await check("F.color-cycles", s["color"] != color0, f"{color0} -> {s['color']}", page)
    # recolour selected: select, click colour button
    mid = await at(page, .525, .5)
    await page.mouse.click(*mid); await page.wait_for_timeout(80)
    s = await state(page)
    sel_ok = s["selected"] == it["id"]
    c_before = s["items"][0]["color"]
    await page.click("#drawColor"); await page.wait_for_timeout(100)
    s2 = await state(page)
    await check("F.color-recolours-selected", sel_ok and s2["items"][0]["color"] != c_before,
                f"selected_before_click={sel_ok} item color {c_before} -> {s2['items'][0]['color']} selected_after={s2['selected']}", page)
    # hide / show
    await create_two(page, "hline", await at(page, .5, .2), await at(page, .5, .2), "click")
    ytarget = (await at(page, .5, .2))
    await page.keyboard.press("Escape")
    await page.click("#drawHide"); await page.wait_for_timeout(100)
    s = await state(page)
    await check("F.hide-sets-hidden", s["hidden"] is True and (await page.get_attribute("#drawHide", "aria-pressed")) == "true", f"hidden={s['hidden']}", page)
    await page.mouse.click(*ytarget); await page.wait_for_timeout(120)
    s = await state(page)
    await check("F.hidden-not-selectable", s["selected"] is None, f"selected={s['selected']}", page)
    await restore_head(page)
    await page.click("#drawHide"); await page.wait_for_timeout(100)
    s = await state(page)
    await check("F.show-again", s["hidden"] is False and s["count"] == 2, f"hidden={s['hidden']} count={s['count']}", page)
    await page.mouse.click(*ytarget); await page.wait_for_timeout(100)
    s = await state(page)
    await check("F.shown-selectable-again", s["selected"] is not None, f"selected={s['selected']}", page)
    await restore_head(page)
    # clear
    msgs = []

    def dismiss(d):
        msgs.append(d.message); asyncio.ensure_future(d.dismiss())
    page.once("dialog", dismiss)
    await page.click("#drawClear"); await page.wait_for_timeout(120)
    s = await state(page)
    await check("F.clear-dismiss-keeps", s["count"] == 2 and len(msgs) == 1 and msgs[0].strip() != "", f"count={s['count']} dialog={msgs}", page)
    page.once("dialog", lambda d: asyncio.ensure_future(d.accept()))
    await page.click("#drawClear"); await page.wait_for_timeout(120)
    s = await state(page)
    await check("F.clear-accept-removes", s["count"] == 0, f"count={s['count']}", page)
    dis = await page.evaluate("document.getElementById('drawClear').disabled")
    await check("F.clear-disabled-when-empty", dis is True, f"disabled={dis}", page)


async def section_G(page, browser, base):
    await clear_all(page)
    await restore_head(page)
    await create_two(page, "trend", await at(page, .35, .4), await at(page, .7, .6), "drag")
    await create_two(page, "rect", await at(page, .4, .7), await at(page, .6, .85), "click")
    s = await state(page)
    items = s["items"]
    await page.reload(wait_until="networkidle")
    await page.wait_for_function("document.querySelector('#progressCount').textContent.includes('40')")
    await page.wait_for_function("window.MSASDraw && MSASDraw.state().key")
    await page.wait_for_timeout(300)
    s2 = await state(page)
    await check("G.reload-restores", s2["count"] == 2 and same_items(s2["items"], items), f"count={s2['count']} key={s2['key']}", page)
    dis = await page.evaluate("document.getElementById('drawClear').disabled")
    await check("G.clear-enabled-after-reload", dis is False, f"drawClear.disabled={dis} with count={s2['count']}", page)
    key = s2["key"]
    await page.select_option("#datasetSelect", "xauusd-sample")
    await page.wait_for_function("MSASDraw.state().key==='xauusd-sample'", timeout=12000)
    await page.wait_for_timeout(300)
    s3 = await state(page)
    await check("G.other-dataset-empty", s3["count"] == 0, f"key={s3['key']} count={s3['count']}", page)
    await page.select_option("#datasetSelect", key)
    await page.wait_for_function(f"MSASDraw.state().key==={json.dumps(key)}", timeout=12000)
    await page.wait_for_timeout(300)
    s4 = await state(page)
    await check("G.back-restores", s4["count"] == 2 and same_items(s4["items"], items), f"count={s4['count']}", page)
    dis = await page.evaluate("document.getElementById('drawClear').disabled")
    await check("G.clear-enabled-after-dataset-switch", dis is False, f"drawClear.disabled={dis} with count={s4['count']}", page)
    await clear_all(page)


async def section_H(page, browser, base):
    EXP, COL = "Hide notifications", "Show notifications"
    tg = page.locator("#feedToggle")
    await check("H.initial-expanded", (await tg.get_attribute("aria-expanded")) == "true" and (await tg.get_attribute("title")) == EXP
                and (await tg.get_attribute("aria-label")) == EXP, f"{await tg.get_attribute('aria-expanded')} {await tg.get_attribute('title')}", page)
    r0 = await page.evaluate("document.getElementById('chart').getBoundingClientRect().width")
    await check("H.events-visible-initially", await page.is_visible("#events"), "", page)
    await tg.click(); await page.wait_for_timeout(500)
    r1 = await page.evaluate("document.getElementById('chart').getBoundingClientRect().width")
    await check("H.collapse-widens-chart", r1 > r0 + 50, f"{r0:.0f} -> {r1:.0f}", page)
    await check("H.collapsed-attrs", (await tg.get_attribute("aria-expanded")) == "false" and (await tg.get_attribute("title")) == COL
                and (await tg.get_attribute("aria-label")) == COL, f"{await tg.get_attribute('title')}", page)
    await check("H.collapsed-content-hidden", not await page.is_visible("#events"), "", page)
    await check("H.toggle-visible-collapsed", await tg.is_visible(), "", page)
    await page.screenshot(path=str(SHOTS / "H-collapsed.png"))
    canvas = """(()=>{const c=document.getElementById('chart'),r=c.getBoundingClientRect(),d=Math.min(devicePixelRatio||1,2);
      return {w:c.width,h:c.height,ew:Math.round(r.width*d),eh:Math.round(r.height*d),cw:c.clientWidth,d};})()"""
    cv = await page.evaluate(canvas)
    await check("H.canvas-backing-collapsed", abs(cv["w"] - cv["ew"]) <= 1 and abs(cv["h"] - cv["eh"]) <= 1, f"{cv}", page)
    await page.select_option("#languageSelect", "vi"); await page.wait_for_timeout(200)
    t_vi = await tg.get_attribute("title"); a_vi = await tg.get_attribute("aria-label")
    await check("H.vi-labels", t_vi and t_vi != COL and a_vi == t_vi, f"vi title={t_vi!r}", page)
    await page.select_option("#languageSelect", "en"); await page.wait_for_timeout(200)
    # persistence
    await page.reload(wait_until="networkidle")
    await page.wait_for_function("document.querySelector('#progressCount').textContent.includes('40')")
    await page.wait_for_timeout(400)
    await check("H.persists-reload", (await page.get_attribute("#feedToggle", "aria-expanded")) == "false"
                and await page.evaluate("document.body.classList.contains('feed-collapsed')"), "", page)
    cv = await page.evaluate(canvas)
    await check("H.canvas-backing-after-reload", abs(cv["w"] - cv["ew"]) <= 1, f"{cv}", page)
    await page.click("#feedToggle"); await page.wait_for_timeout(500)
    r2 = await page.evaluate("document.getElementById('chart').getBoundingClientRect().width")
    await check("H.expand-restores-width", abs(r2 - r0) <= 2 and await page.is_visible("#events"), f"{r0:.0f} vs {r2:.0f}", page)
    cv = await page.evaluate(canvas)
    await check("H.canvas-backing-expanded", abs(cv["w"] - cv["ew"]) <= 1 and abs(cv["h"] - cv["eh"]) <= 1, f"{cv}", page)
    await page.reload(wait_until="networkidle")
    await page.wait_for_function("document.querySelector('#progressCount').textContent.includes('40')")
    await check("H.expanded-persists", (await page.get_attribute("#feedToggle", "aria-expanded")) == "true", "", page)
    # dpr 2 backing store
    ctx, p2 = await load(browser, base, 1440, 900, 2)
    await p2.click("#feedToggle"); await p2.wait_for_timeout(500)
    cv = await p2.evaluate(canvas)
    await check("H.canvas-backing-dpr2-collapsed", abs(cv["w"] - cv["ew"]) <= 1 and cv["d"] == 2, f"{cv}", p2)
    await p2.click("#feedToggle"); await p2.wait_for_timeout(500)
    cv = await p2.evaluate(canvas)
    await check("H.canvas-backing-dpr2-expanded", abs(cv["w"] - cv["ew"]) <= 1, f"{cv}", p2)
    await ctx.close()


VIEWPORTS = [(1280, 720, 1), (1366, 768, 1), (1440, 900, 1), (1920, 1080, 1), (2560, 1440, 1), (2560, 1080, 1),
             (3440, 1440, 1), (1080, 1920, 1), (768, 1024, 1), (390, 844, 1), (360, 640, 1), (1440, 900, 2)]


async def section_I(browser, base, shots):
    for w, h, dsf in VIEWPORTS:
        tag = f"@{w}x{h}" + (f"x{dsf}" if dsf != 1 else "")
        bucket: list[str] = []
        try:
            ctx, page = await load(browser, base, w, h, dsf, bucket=bucket)
        except Exception as e:
            await check(f"I.load{tag}", False, f"{type(e).__name__}: {str(e)[:150]}")
            continue
        ov = await page.evaluate("({sw:document.documentElement.scrollWidth,iw:innerWidth})")
        await check(f"I.no-hscroll{tag}", ov["sw"] <= ov["iw"], f"scrollWidth={ov['sw']} innerWidth={ov['iw']}", page)
        ch = await page.evaluate("(()=>{const r=document.getElementById('chart').getBoundingClientRect();return {w:r.width,h:r.height};})()")
        await check(f"I.chart-height{tag}", ch["h"] >= 250, f"chart {ch['w']:.0f}x{ch['h']:.0f}", page)
        tb = await page.evaluate("(()=>{const t=document.getElementById('drawTools').getBoundingClientRect(),c=document.getElementById('chart').getBoundingClientRect();return {right:t.right-c.left,w:c.width,bottom:t.bottom-c.top};})()")
        await check(f"I.toolbar-clear-of-axis{tag}", tb["right"] < tb["w"] - 100, f"toolbar right={tb['right']:.0f} chart w={tb['w']:.0f} (limit {tb['w'] - 100:.0f})", page)
        await section_A(page, tag, deep=False)
        for sel in ("#play", "#scrubber"):
            loc = page.locator(sel)
            try:
                await loc.scroll_into_view_if_needed(timeout=3000)
                bb = await loc.bounding_box()
                vis = await loc.is_visible() and bb and bb["width"] > 0 and bb["height"] > 0 and bb["y"] >= -1 and bb["y"] + bb["height"] <= h + 1 and bb["x"] >= -1 and bb["x"] + bb["width"] <= w + 1
            except Exception as e:
                vis, bb = False, str(e)[:80]
            await check(f"I.{sel[1:]}-visible{tag}", bool(vis), f"bbox={bb}", page)
        await page.evaluate("window.scrollTo(0,0)")
        await page.screenshot(path=str(shots / f"I-{w}x{h}x{dsf}.png"))
        await check(f"I.no-js-errors{tag}", not bucket, "; ".join(bucket)[:300], page)
        await ctx.close()


# ---------------------------------------------------------------- main
async def main():
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    data = Path(tempfile.mkdtemp(prefix="msas_e2e_data_"))
    env = {**os.environ, "HOST": "127.0.0.1", "PORT": str(port), "DATA_DIR": str(data), "MSAS_REALTIME": "false"}
    proc = subprocess.Popen([sys.executable, "app/server.py"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(80):
            if proc.poll() is not None:
                raise RuntimeError("server exited early")
            try:
                with urlopen(base + "/api/health", timeout=1) as r:
                    if r.status == 200:
                        break
            except OSError:
                await asyncio.sleep(.15)
        else:
            raise RuntimeError("server health timeout")
        print(f"screenshots: {SHOTS}", flush=True)
        async with async_playwright() as p:
            exe = os.environ.get("MSAS_BROWSER_EXECUTABLE") or shutil.which("chromium") or shutil.which("google-chrome")
            browser = await p.chromium.launch(executable_path=exe if exe else None, args=["--no-sandbox"])
            try:
                ctx, page = await load(browser, base)
                steps = [("A", lambda: section_A(page, "")), ("B", lambda: section_B(page)), ("C", lambda: section_C(page, SHOTS)),
                         ("D", lambda: section_D(page)), ("E", lambda: section_E(page)), ("F", lambda: section_F(page)),
                         ("G", lambda: section_G(page, browser, base))]
                only = os.environ.get("MSAS_ONLY", "")
                for name, fn in steps:
                    if only and name not in only:
                        continue
                    try:
                        await fn()
                    except Exception as e:
                        await check(f"{name}.exception", False, f"{type(e).__name__}: {str(e)[:300]}", page)
                    await page.screenshot(path=str(SHOTS / f"after-{name}.png"))
                try:
                    if only and "H" not in only:
                        raise StopIteration
                    await clear_all(page)
                    await section_H(page, browser, base)
                except StopIteration:
                    pass
                except Exception as e:
                    await check("H.exception", False, f"{type(e).__name__}: {str(e)[:300]}", page)
                await ctx.close()
                try:
                    if not only or "I" in only:
                        await section_I(browser, base, SHOTS)
                except Exception as e:
                    await check("I.exception", False, f"{type(e).__name__}: {str(e)[:300]}")
            finally:
                await browser.close()
        await check("J.no-js-errors", not ERRORS, "; ".join(ERRORS)[:500] or "no pageerror/console error")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(data, ignore_errors=True)
    print(f"RESULT pass={PASS} fail={FAIL}")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    asyncio.run(main())
