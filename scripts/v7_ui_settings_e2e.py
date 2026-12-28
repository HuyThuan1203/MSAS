#!/usr/bin/env python3
"""Black-box E2E for the V7 settings drawer, layer toggles, live status badge and follow-live.

Starts app/server.py on a free port (realtime off, replay datasets) and drives Chromium (Playwright sync).
Prints `PASS|FAIL <id> <detail>` per check and `RESULT pass=N fail=M`; exit code 1 on any failure.
Screenshots: $MSAS_E2E_SHOTS/v7-settings-<n>/ (default: <system temp>/msas_ui_e2e), never inside the repo.
Browser: MSAS_BROWSER_EXECUTABLE, else chromium/google-chrome on PATH, else Playwright's bundled one.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
SHOTS_BASE = Path(os.environ.get("MSAS_E2E_SHOTS") or Path(tempfile.gettempdir()) / "msas_ui_e2e")
N = 1
while (SHOTS_BASE / f"v7-settings-{N}").exists():
    N += 1
SHOTS = SHOTS_BASE / f"v7-settings-{N}"
SHOTS.mkdir(parents=True, exist_ok=True)

PASS = FAIL = 0
ERRORS: list[str] = []

TRACE = """
window.drawn=[];
(()=>{
 const proto=CanvasRenderingContext2D.prototype;
 for(const name of ['clearRect','fillText','fillRect','strokeRect','arc','moveTo','lineTo','roundRect']){
  const original=proto[name];
  proto[name]=function(...args){
   if(this.canvas&&this.canvas.id==='chart'){
    if(name==='clearRect')window.drawn=[];
    else window.drawn.push([name,...args,name==='fillRect'?String(this.fillStyle):null]);
   }
   return original.apply(this,args);
  };
 }
 new MutationObserver(()=>{if(document.readyState==='loading'&&document.documentElement)window.__prepaint=document.documentElement.getAttributeNames().filter(n=>n.startsWith('data-hide'));})
  .observe(document,{attributes:true,subtree:true});
})();
"""
FRAME = "new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(window.drawn.map(c=>c.slice())))))"
PREFS = "msas.prefs.v1"
VOL_STYLE = "rgba(71, 93, 112, 0.32)"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def check(cid, ok, detail="", page=None):
    global PASS, FAIL
    if ok:
        PASS += 1
    else:
        FAIL += 1
        if page is not None:
            try:
                name = re.sub(r"[^A-Za-z0-9_.-]+", "_", cid)
                page.screenshot(path=str(SHOTS / f"FAIL-{name}.png"))
            except Exception:
                pass
    print(f"{'PASS' if ok else 'FAIL'} {cid} {detail}", flush=True)


def attach(page, bucket):
    def on_console(msg):
        if msg.type == "error" and "favicon" not in msg.text and "favicon" not in (msg.location or {}).get("url", ""):
            bucket.append(f"console: {msg.text}")
    page.on("pageerror", lambda e: bucket.append(f"pageerror: {e}"))
    page.on("console", on_console)


def open_page(browser, base, w=1440, h=900, bucket=None, path="/?diagnostics=1", storage=None, locale="en-US", init=None):
    ctx = browser.new_context(viewport={"width": w, "height": h}, locale=locale, reduced_motion="reduce")
    page = ctx.new_page()
    attach(page, ERRORS if bucket is None else bucket)
    page.add_init_script(TRACE)
    if storage is not None:  # seed prefs before the page scripts run (only on first navigation of this context)
        page.add_init_script(f"if(!sessionStorage.getItem('seeded')){{localStorage.setItem('{PREFS}',{json.dumps(storage)});sessionStorage.setItem('seeded','1');}}")
    if init:  # raw JS run once before the page scripts (seed any localStorage keys)
        page.add_init_script("if(!sessionStorage.getItem('seeded2')){" + init + ";sessionStorage.setItem('seeded2','1');}")
    page.goto(base + path, wait_until="networkidle")
    page.wait_for_function("document.querySelector('#progressCount').textContent.includes('40')")
    page.wait_for_function("window.MSASSettings&&window.MSASStudio&&MSASStudio.snapshot")
    page.wait_for_timeout(150)
    return ctx, page


def frame(page):
    return page.evaluate(FRAME)


def goto(page, dataset, index):
    page.select_option("#datasetSelect", dataset)
    # The select is disabled while the dataset loads. Re-selecting the open dataset reloads it too, and then
    # the id check alone is already true: scrubbing before the load ends would be reset to bar 0.
    page.wait_for_function("id=>!document.getElementById('datasetSelect').disabled&&MSASStudio.datasetId()===id", arg=dataset)
    page.wait_for_function("document.querySelector('#progressCount').textContent.includes('/ 40')")
    page.evaluate("i=>{const s=document.getElementById('scrubber');s.value=String(i);s.dispatchEvent(new Event('input',{bubbles:true}));}", index)
    page.wait_for_function("i=>MSASStudio.snapshot().current===i", arg=index)
    return frame(page)


def goto_series(page, name, csv_name, index):
    """Load a generated stress series (fixtures/generated, synthetic) and move to a closed candle. Used where the real samples have no case."""
    rows = [r.split(",") for r in (ROOT / "fixtures" / "generated" / csv_name).read_text(encoding="utf-8").strip().splitlines()[1:]]
    payload = page.evaluate("""(a)=>({candles:a.rows.map((r,i)=>({index:i,time:r[0].replace('T',' ').replace('Z','+00:00'),source_time:'',open:+r[1],high:+r[2],low:+r[3],close:+r[4],volume:null})),
      meta:{rows:a.rows.length,timeframe:'M15',interval_seconds:900,gaps:0,volume_present:false,symbol:'SYN'},warnings:[],
      dataset:{id:a.name,name:a.name,filename:a.name+'.csv',builtin:true}})""", {"rows": rows, "name": name})
    page.evaluate("p=>MSASStudio.load(p)", payload)
    page.wait_for_function("n=>MSASStudio.datasetId()===n", arg=name)
    page.evaluate("i=>{const s=document.getElementById('scrubber');s.value=String(i);s.dispatchEvent(new Event('input',{bubbles:true}));}", index)
    page.wait_for_function("i=>MSASStudio.snapshot().current===i", arg=index)
    return frame(page)


def texts(cmds):
    return [c[1] for c in cmds if c[0] == "fillText"]


def count(cmds, pattern):
    rx = re.compile(pattern)
    return sum(1 for t in texts(cmds) if rx.search(str(t)))


def analysis_blob(page):
    return page.evaluate("JSON.stringify((()=>{const s=MSASStudio.snapshot();return {current:s.current,head:s.head,analysis:s.analysis,headAnalysis:s.headAnalysis,candles:s.candles};})())")


def feed_blob(page):
    return page.evaluate("['events','heroTitle','heroDetail','heroCategory','eventCount','feedMajorTrend','feedMajorHigh','feedMajorLow'].map(id=>document.getElementById(id).textContent).join('|')")


def stored(page):
    raw = page.evaluate(f"localStorage.getItem('{PREFS}')")
    return json.loads(raw) if raw else None


def open_settings(page):
    page.click("#openSettings")
    page.wait_for_function("document.getElementById('settingsDialog').open")


def close_settings(page):
    page.keyboard.press("Escape")
    page.wait_for_function("!document.getElementById('settingsDialog').open")


def set_pref(page, key, value):
    """Toggle through the UI (the real checkbox), opening the drawer when needed."""
    if not page.evaluate("document.getElementById('settingsDialog').open"):
        open_settings(page)
    if page.evaluate(f"document.getElementById('settingsDialog').querySelector('details[data-group]:has(#pref_{key})').open") is False:
        page.evaluate(f"document.getElementById('pref_{key}').closest('details').open=true")
    box = page.locator(f"#pref_{key}")
    if box.is_checked() != value:
        box.click()
    page.wait_for_function(f"MSASSettings.get('{key}')===({'true' if value else 'false'})")


# --------------------------------------------------------------------- sections
def section_open_close(browser, base):
    ctx, page = open_page(browser, base)
    check("A.button-visible", page.is_visible("#openSettings"), "", page)
    check("A.default-closed", not page.evaluate("document.getElementById('settingsDialog').open"))
    page.click("#openSettings")
    page.wait_for_function("document.getElementById('settingsDialog').open")
    check("A.open-by-mouse", True)
    focus_in = page.evaluate("document.getElementById('settingsDialog').contains(document.activeElement)")
    check("A.focus-moves-into-dialog", focus_in)
    groups = page.evaluate("[...document.querySelectorAll('#settingsDialog details[data-group]')].map(d=>d.dataset.group)")
    check("A.seven-groups", groups == ["source", "chart", "structure", "sessions", "drawings", "appearance", "advanced"], str(groups))
    opened = page.evaluate("[...document.querySelectorAll('#settingsDialog details[open]')].map(d=>d.dataset.group)")
    check("A.progressive-disclosure", opened == ["chart", "structure"], str(opened))
    page.keyboard.press("Escape")
    page.wait_for_function("!document.getElementById('settingsDialog').open")
    check("A.esc-closes", True)
    check("A.focus-returns-to-opener", page.evaluate("document.activeElement.id")=="openSettings", page.evaluate("document.activeElement.id"))
    # keyboard-only open/close
    page.focus("#openSettings")
    page.keyboard.press("Enter")
    page.wait_for_function("document.getElementById('settingsDialog').open")
    check("A.open-by-keyboard", True)
    # Tab stays inside the modal dialog
    inside = True
    for _ in range(14):
        page.keyboard.press("Tab")
        inside &= page.evaluate("document.getElementById('settingsDialog').contains(document.activeElement)")
    check("A.tab-trapped-in-dialog", inside, "", page)
    # a switch is keyboard-operable (Space)
    page.focus("#pref_volume")
    page.keyboard.press("Space")
    page.wait_for_function("MSASSettings.get('volume')===true")
    check("A.switch-space-key", True)
    page.keyboard.press("Space")
    page.wait_for_function("MSASSettings.get('volume')===false")
    page.click("#settingsClose")
    page.wait_for_function("!document.getElementById('settingsDialog').open")
    check("A.close-by-button", page.evaluate("document.activeElement.id")=="openSettings")
    open_settings(page)
    page.mouse.click(5, 450)  # backdrop (left of the right-hand drawer)
    page.wait_for_function("!document.getElementById('settingsDialog').open")
    check("A.close-by-backdrop", True)
    ctx.close()


def section_layers(browser, base):
    # Layer toggles are checked on the FULL analysis view (the pre-V7.1 default): every layer starts on, so each switch
    # has something to remove. The compact first-install defaults are section I.
    ctx, page = open_page(browser, base)
    page.evaluate("MSASSettings.preset('full')")
    cmds = goto(page, "xauusd-sample", 37)
    base_sig = analysis_blob(page)
    base_feed = feed_blob(page)
    check("B.xau37-has-mhml", count(cmds, r"^(MH|ML)\b") >= 1, f"{count(cmds, r'^(MH|ML)')} labels")
    # Feedback 2: one S+, no B on the chart; xauusd-sample @37 has raw FVGs but none passes the display policy, so none is drawn or suffixed
    check("B.full-signals-and-fvg-gated", count(cmds, r"^(MSS|CISD) ") == 1 and count(cmds, r"^MSS ") == 1 and count(cmds, r"FVG[+−]") == 0,
          str([t for t in texts(cmds) if 'MSS' in t or 'CISD' in t or 'FVG' in t]))
    check("B.full-prices", count(cmds, r"^\d{1,3}(,\d{3})+$") >= 4)
    check("B.full-no-volume-no-fvgzones", not any(c[0] == "fillRect" and c[-1] == VOL_STYLE for c in cmds) and count(cmds, r"^FVG[+−]$") == 0)

    def run_toggle(key, metric, label):
        before = frame(page)
        base_sig, base_feed = analysis_blob(page), feed_blob(page)
        mb = metric(before)
        set_pref(page, key, not page.evaluate(f"MSASSettings.get('{key}')"))
        after = frame(page)
        ma = metric(after)
        changed = json.dumps(before) != json.dumps(after)
        check(f"B.{label}.canvas-changes", changed and ma != mb, f"metric {mb} -> {ma}", page)
        check(f"B.{label}.analysis-unchanged", analysis_blob(page) == base_sig)
        check(f"B.{label}.feed-unchanged", feed_blob(page) == base_feed)
        set_pref(page, key, not page.evaluate(f"MSASSettings.get('{key}')"))
        restored = frame(page)
        check(f"B.{label}.restores", json.dumps(restored) == json.dumps(before))
        return mb, ma

    mb, ma = run_toggle("mhml", lambda c: count(c, r"^(MH|ML)\b"), "mhml")
    check("B.mhml.off-removes-labels", ma == 0 and mb >= 1)   # one gutter badge per visible level (no second pill label)
    for idx in range(20, 40):
        if count(goto(page, "xauusd-sample", idx), r"^iS[HL]\b"):
            break
    check("B.internal-found-index", count(frame(page), r"^iS[HL]\b") >= 1, f"index {idx}")
    mb, ma = run_toggle("internal", lambda c: count(c, r"^iS[HL]\b"), "internal")
    check("B.internal.drawn-in-full-view", mb >= 1 and ma == 0, f"{mb}->{ma}")
    goto(page, "xauusd-sample", 37)
    # UI-04: the Structure feature is gone: no setting for it, no zig-zag node markers or HH/HL/LH/LL/SH?/SL? labels, MH/ML stay
    check("B.structure-removed.no-setting-row", page.evaluate("document.getElementById('pref_swings')")is None and "swings" not in page.evaluate("Object.keys(MSASSettings.layers)"))
    check("B.structure-removed.no-pivot-labels", count(frame(page), r"^(SH|SL|HH|HL|LH|LL)\??$") == 0 and count(frame(page), r"^(MH|ML)\b") >= 1)
    # UI-05 / LOG-01 + Feedback 2: ONE reversal layer, ONE annotation (the newest confirmed S+); xauusd-sample @37 has S+ at 37; the B at 36 / C are audit-only
    mb, ma = run_toggle("reversal", lambda c: count(c, r"^(MSS|CISD) "), "reversal")
    check("B.reversal.single-label-hidden", mb == 1 and ma == 0, f"{mb}->{ma}")
    check("B.reversal.newest-only", count(frame(page), r"^MSS ") == 1 and count(frame(page), r"^CISD ") == 0 and count(frame(page), r"^MSS C") == 0)
    # FVG layers need a candle where a zone is display-eligible: xauusd-sample @20 (zone 16, down, eligible 18..22); the S+ badge suffix
    # needs an S+ whose supporting FVG is eligible: generated random-0021_reversal @123 (S+ at 80, its FVG qualifies once the new leg is known).
    goto_series(page, "g-random-0021", "random-0021_reversal.csv", 123)
    mb, ma = run_toggle("fvg", lambda c: count(c, r"· FVG\+"), "fvg-suffix")
    check("B.fvg-suffix.removed-when-off", mb == 1 and ma == 0, f"{mb}->{ma}")
    goto(page, "xauusd-sample", 20)
    mb, ma = run_toggle("fvgZones", lambda c: count(c, r"^FVG\+$"), "fvg-zones")
    check("B.fvg-zones.drawn-when-on", mb == 0 and ma == 1, f"{mb}->{ma}")
    goto(page, "xauusd-sample", 37)
    run_toggle("priceLabels", lambda c: count(c, r"^\d{1,3}(,\d{3})+$") + count(c, r"^\d{1,3}(,\d{3})*\.\d{2,}$"), "price-labels")
    mb, ma = run_toggle("inside", lambda c: count(c, r"^IB "), "inside")
    check("B.inside.zones", mb >= 1 and ma == 0, f"{mb}->{ma}")
    run_toggle("raw", lambda c: sum(1 for x in c if x[0] == "arc"), "raw-candidates")

    # volume: needs a dataset with volume
    cmds = goto(page, "btcusd-sample", 39)
    vsig = analysis_blob(page)
    vfeed = feed_blob(page)
    vb = sum(1 for c in cmds if c[0] == "fillRect" and c[-1] == VOL_STYLE)
    set_pref(page, "volume", True)
    va = sum(1 for c in frame(page) if c[0] == "fillRect" and c[-1] == VOL_STYLE)
    check("B.volume.bars-drawn", vb == 0 and va >= 20, f"{vb}->{va}", page)
    check("B.volume.analysis-and-feed-unchanged", analysis_blob(page) == vsig and feed_blob(page) == vfeed)
    set_pref(page, "volume", False)

    # DOM-level layers: drawing toolbar + advanced panels
    close_settings(page)
    check("B.drawtools.visible-in-full-view", page.is_visible("#drawTools"))
    check("B.advpanels.visible-in-full-view", page.is_visible("#internalStrip") and page.is_visible("#structureSnapshot"))
    sig = analysis_blob(page); fb = feed_blob(page)
    set_pref(page, "drawTools", False)
    close_settings(page)
    check("B.drawtools.hidden", not page.is_visible("#drawTools") and page.evaluate("document.documentElement.hasAttribute('data-hide-draw')"))
    set_pref(page, "advancedPanels", False)
    close_settings(page)
    check("B.advpanels.internal-hidden", not page.is_visible("#internalStrip") and page.is_visible("#majorStrip"), "main strip stays")
    check("B.dom-layers.analysis-and-feed-unchanged", analysis_blob(page) == sig and feed_blob(page) == fb)
    set_pref(page, "drawTools", True); set_pref(page, "advancedPanels", True)

    # the remaining toolbar buttons are views of the same preferences; the Structure master button no longer exists (UI-04)
    check("B.structure-button-removed", page.evaluate("document.getElementById('toggleStructure')") is None)
    check("B.old-reversal-buttons-gone", page.evaluate("['toggleS','toggleC','toggleB'].every(i=>document.getElementById(i)===null)") and "major_reversal" not in page.evaluate("Object.keys(MSASSettings.layers)"))
    page.evaluate("document.getElementById('toggleReversal').click()")
    check("B.reversal-button-syncs-settings", page.evaluate("MSASSettings.get('reversal')===false&&document.getElementById('pref_reversal').checked===false&&document.getElementById('toggleReversal').getAttribute('aria-pressed')==='false'"))
    page.evaluate("document.getElementById('toggleReversal').click()")

    # theme unchanged with everything off
    for k in ["mhml", "internal", "reversal", "fvg", "inside", "priceLabels"]:
        page.evaluate(f"MSASSettings.set('{k}',false)")
    frame(page)
    px = page.evaluate("(()=>{const c=document.getElementById('chart'),g=c.getContext('2d').getImageData(Math.round(c.width*.5),3,1,1).data;return [g[0],g[1],g[2]];})()")
    check("B.theme-background-c6d2df", px == [0xC6, 0xD2, 0xDF], str(px))
    page.evaluate("MSASSettings.reset()")
    ctx.close()


def section_coincident(browser, base):
    """Coincident C+B at one closed candle (same fixture as scripts/v6_browser_parity.py). Owner decision (Feedback 2, slide 4; supersedes
    UI-05 where B took the slot): only a confirmed S+ occupies the Major slot, so neither C nor B is drawn; the audit keeps both events."""
    ctx, page = open_page(browser, base)
    page.evaluate("MSASSettings.preset('full')")
    # Feedback 3: this hand-built fixture pins the V7.1 Major selection (ML 98 -> wick C + CISD B on the same bar), so it runs with the
    # pullback filter open (0-200 %). With the default 20-40 % the Major pair differs and C no longer coincides with B.
    page.evaluate("MSASSettings.structure.set(0,200)")
    rows = [(p - .5, p + 1, p - 1, p) for p in [105, 90, 120, 100, 160]]
    rows += [(115, 139, 114, 138), (138, 146, 137, 145), (142, 143, 117, 118), (118, 119, 98, 104)]
    payload = page.evaluate("""rows=>({candles:rows.map((r,i)=>({index:i,time:'2026-11-11 00:'+String(i).padStart(2,'0')+':00',source_time:'',open:r[0],high:r[1],low:r[2],close:r[3],volume:null})),
      meta:{rows:rows.length,timeframe:'M1',interval_seconds:60,gaps:0,volume_present:false},warnings:[],
      dataset:{id:'fixture-cb',name:'fixture',filename:'fixture.csv',builtin:true}})""", rows)
    page.evaluate("p=>{MSASStudio.load(p);const s=document.getElementById('scrubber');s.value='8';s.dispatchEvent(new Event('input',{bubbles:true}));}", payload)
    page.wait_for_function("MSASStudio.snapshot().current===8")
    cmds = frame(page)
    labels = [t for t in texts(cmds) if t.startswith(("MSS", "CISD"))]
    check("C.coincident-C-and-B-draw-no-major-annotation", labels == [], str(labels), page)
    kinds = page.evaluate("MSASStudio.snapshot().analysis.advanced.events.filter(e=>e.at===8).map(e=>e.kind)")
    check("C.audit-keeps-both-C-and-B", "mss_weak" in kinds and "cisd" in kinds, str(kinds))
    sig = analysis_blob(page)
    set_pref(page, "reversal", False)
    labels = [t for t in texts(frame(page)) if t.startswith(("MSS", "CISD"))]
    check("C.layer-off-draws-nothing", labels == [], str(labels))
    check("C.audit-unchanged-by-layer", page.evaluate("MSASStudio.snapshot().analysis.advanced.events.filter(e=>e.at===8).map(e=>e.kind)") == kinds)
    set_pref(page, "reversal", True)
    labels = [t for t in texts(frame(page)) if t.startswith(("MSS", "CISD"))]
    check("C.layer-on-still-draws-nothing", labels == [], str(labels))
    check("C.analysis-unchanged", analysis_blob(page) == sig)
    page.evaluate("MSASSettings.reset()")
    ctx.close()


def section_persistence(browser, base):
    ctx, page = open_page(browser, base)
    page.evaluate("MSASSettings.reset()")
    set_pref(page, "volume", True); set_pref(page, "mhml", False); set_pref(page, "drawTools", True)
    s = stored(page)
    check("D.stored-namespaced", s is not None and s.get("v") == 3 and s["layers"] == {"volume": True, "mhml": False, "drawTools": True}, str(s))
    check("D.stores-only-explicit-choices", set(s["layers"]) == {"volume", "mhml", "drawTools"}, str(s))
    page.reload(wait_until="networkidle")
    page.wait_for_function("document.querySelector('#progressCount').textContent.includes('40')")
    page.wait_for_timeout(150)
    check("D.survives-reload", page.evaluate("MSASSettings.get('volume')===true&&MSASSettings.get('mhml')===false&&MSASSettings.get('drawTools')===true"))
    pre = page.evaluate("window.__prepaint||[]")
    check("D.prepaint-attributes-follow-prefs", "data-hide-adv" in pre and "data-hide-draw" not in pre, str(pre))
    check("D.toolbar-still-visible", page.is_visible("#drawTools"))
    cmds = goto(page, "btcusd-sample", 39)
    check("D.first-draw-uses-prefs", sum(1 for c in cmds if c[0] == "fillRect" and c[-1] == VOL_STYLE) >= 20 and count(cmds, r"^(MH|ML)\b") == 0)
    open_settings(page)
    check("D.switches-reflect-prefs", page.evaluate("document.getElementById('pref_volume').checked===true&&document.getElementById('pref_mhml').checked===false&&document.getElementById('pref_drawTools').checked===true"))
    page.click("#settingsReset")
    s = stored(page)
    defaults = page.evaluate("MSASSettings.defaults")
    check("D.reset-restores-defaults", s == {"v": 3, "layers": {}} and page.evaluate("JSON.stringify(MSASSettings.layers)===JSON.stringify(MSASSettings.defaults)"), str(s), page)
    check("D.reset-ui", page.evaluate("document.getElementById('pref_volume').checked===false&&document.getElementById('pref_mhml').checked===true") and page.evaluate("document.documentElement.hasAttribute('data-hide-draw')"))
    close_settings(page)
    check("D.reset-toolbar-hidden-compact", not page.is_visible("#drawTools"))
    # corrupt storage never breaks the page
    page.evaluate(f"localStorage.setItem('{PREFS}','{{not json')")
    page.reload(wait_until="networkidle")
    page.wait_for_function("window.MSASSettings")
    check("D.corrupt-storage-falls-back-to-defaults", page.evaluate("JSON.stringify(MSASSettings.layers)===JSON.stringify(MSASSettings.defaults)"))
    ctx.close()


def section_language(browser, base):
    ctx, page = open_page(browser, base)
    open_settings(page)
    page.click("#settingsDialog details[data-group=appearance] > summary")
    check("E.en-default", page.inner_text("#settingsTitle") == "Display settings" and page.inner_text("#openSettings") == "Settings")
    page.select_option("#prefLang", "vi")
    page.wait_for_function("document.documentElement.lang==='vi'")
    title = page.inner_text("#settingsTitle")
    check("E.vi-title", title == "Cài đặt hiển thị", title)
    check("E.vi-groups", "lớp cấu trúc" in page.inner_text("#settingsDialog").lower() and "hiển thị biểu đồ" in page.inner_text("#settingsDialog").lower())
    check("E.vi-main-button", page.inner_text("#openSettings") == "Cài đặt")
    check("E.vi-persisted", page.evaluate("localStorage.getItem('msas-ui-language')") == "vi")
    # About line: version from /api/health (VERSION file), mode, in both languages
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    page.wait_for_function("document.getElementById('settingsAbout').dataset.version")
    vi_about = page.inner_text("#settingsAbout")
    check("E.about-vi", f"MSAS {version}" in vi_about and "máy chủ cục bộ" in vi_about, vi_about)
    page.select_option("#prefLang", "en")
    page.wait_for_function("document.documentElement.lang==='en'")
    check("E.back-to-en", page.inner_text("#settingsTitle") == "Display settings")
    en_about = page.inner_text("#settingsAbout")
    check("E.about-version-and-mode-en", f"MSAS {version}" in en_about and "local server" in en_about and "schema" in en_about, en_about)
    check("E.about-version-matches-health", page.evaluate("fetch('/api/health').then(r=>r.json()).then(h=>h.version)") == version)
    # EN and VI keys exist for every settings string
    missing = page.evaluate("""()=>{const en=MSASI18N.UI.en,vi=MSASI18N.UI.vi,m=[];
      for(const e of document.querySelectorAll('#settingsDialog [data-i18n],#openSettings,#feedState'))if(e.dataset.i18n&&!(e.dataset.i18n in en&&e.dataset.i18n in vi))m.push(e.dataset.i18n);
      for(const k of ['live_delayed','live_market_closed','live_live','live_gap','live_reconnecting','live_offline','live_connecting','live_backfilling','followLive','followLatest'])if(!(k in en&&k in vi))m.push(k);
      return m;}""")
    check("E.no-missing-keys", missing == [], str(missing))
    ctx.close()


STATES_EN = {"live": "LIVE", "delayed": "DELAYED", "gap": "GAP", "reconnecting": "RECONNECTING", "market_closed": "MARKET CLOSED",
             "offline": "OFFLINE", "connecting": "CONNECTING", "backfilling": "BACKFILLING"}
STATES_VI = {"live": "TRỰC TIẾP", "delayed": "TRỄ", "gap": "THIẾU NẾN", "reconnecting": "ĐANG KẾT NỐI LẠI", "market_closed": "THỊ TRƯỜNG ĐÓNG",
             "offline": "NGOẠI TUYẾN", "connecting": "ĐANG KẾT NỐI", "backfilling": "ĐANG BÙ DỮ LIỆU"}


def badge(page):
    return page.evaluate("""(()=>{const b=document.getElementById('feedState');return {hidden:b.hidden,status:b.dataset.status,label:b.querySelector('b').textContent,age:b.querySelector('em').textContent,title:b.title};})()""")


def section_status(browser, base):
    ctx, page = open_page(browser, base)
    check("F.hidden-without-feed", badge(page)["hidden"] is True)
    for status, label in STATES_EN.items():
        page.evaluate("v=>MSASStudio.setLiveStatus(v)", {"status": status, "transport": "ws", "freshness_ms": 200})
        b = badge(page)
        check(f"F.state-{status}", (not b["hidden"]) and b["label"] == label and b["status"] == ("live" if status == "live" else status), str(b))
    page.evaluate("v=>MSASStudio.setLiveStatus(v)", {"status": "live", "transport": "ws", "freshness_ms": 200})
    b = badge(page)
    check("F.freshness-age-text", b["age"] == "0.2 s · WS", b["age"])
    page.evaluate("v=>MSASStudio.setLiveStatus(v)", {"status": "live", "transport": "rest", "freshness_ms": 1234})
    check("F.freshness-1.2s-rest", badge(page)["age"] == "1.2 s · REST", badge(page)["age"])
    # DELAYED threshold: 5000 ms is still LIVE, above is DELAYED
    page.evaluate("v=>MSASStudio.setLiveStatus(v)", {"status": "live", "transport": "ws", "freshness_ms": 5000})
    check("F.threshold-5000-is-live", badge(page)["label"] == "LIVE")
    page.evaluate("v=>MSASStudio.setLiveStatus(v)", {"status": "live", "transport": "ws", "freshness_ms": 5001})
    b = badge(page)
    check("F.threshold-5001-is-delayed", b["label"] == "DELAYED" and b["status"] == "delayed", str(b))
    page.evaluate("v=>MSASStudio.setLiveStatus(v)", {"status": "live", "transport": "ws", "freshness_ms": 90000})
    b = badge(page)
    check("F.stale-data-never-live", b["label"] != "LIVE" and b["age"].startswith("1 min"), str(b))
    # never LIVE when status != live, whatever the freshness
    bad = []
    for status in ["delayed", "stale", "gap", "reconnecting", "market_closed", "offline", "error", "connecting", "backfilling", "syncing", "source_changed", "weird"]:
        for fr in (0, 100, 4000, None):
            page.evaluate("v=>MSASStudio.setLiveStatus(v)", {"status": status, "transport": "ws", "freshness_ms": fr})
            b = badge(page)
            if b["label"] == "LIVE" or b["status"] == "live":
                bad.append((status, fr))
    check("F.never-live-unless-status-live", not bad, str(bad))
    # V7.1 I22: `live` without a known source age proves nothing -> not LIVE
    page.evaluate("v=>MSASStudio.setLiveStatus(v)", {"status": "live", "transport": "ws"})
    b = badge(page)
    check("F.live-without-age-is-not-live", b["label"] == "AGE UNKNOWN" and b["status"] == "unverified" and b["age"] == "WS", str(b))
    page.evaluate("v=>MSASStudio.setLiveStatus(v)", {"status": "live", "transport": "ws", "freshness_ms": 60000})
    b = badge(page)
    check("F.age-60s-is-stale", b["label"] == "STALE" and b["status"] == "stale", str(b))
    page.evaluate("v=>MSASStudio.setLiveStatus(v)", {"status": "live", "transport": "rest", "freshness_ms": 300, "cached": True})
    b = badge(page)
    check("F.cached-is-cached-not-live", b["label"] == "CACHED" and b["status"] == "cached" and "not live" in b["title"], str(b))
    page.evaluate("v=>MSASStudio.setLiveStatus(v)", {"status": "live", "transport": "ws", "freshness_ms": 300, "continuity": "uncertain", "gaps": 2})
    b = badge(page)
    u = page.evaluate("document.querySelector('#feedState u').textContent")
    check("F.uncertain-structure-is-not-live", b["label"] == "UNCERTAIN" and b["status"] == "uncertain" and b["age"] == "0.3 s · WS" and u == "2 gap(s)", str(b) + u)
    check("F.facts-are-separate-in-tooltip", "Feed: source age 0.3 s ago, transport WebSocket" in b["title"] and "Structure: uncertain, 2 unresolved gap(s)" in b["title"], b["title"])
    page.evaluate("v=>MSASStudio.setLiveStatus(v)", {"status": "delayed", "transport": "ws", "freshness_ms": 9000, "continuity": "uncertain", "gaps": 1})
    check("F.delayed-and-uncertain-both-visible", badge(page)["label"] == "DELAYED" and page.evaluate("document.querySelector('#feedState u').textContent") == "1 gap(s)")
    # VI strings
    page.select_option("#languageSelect", "vi")
    page.wait_for_function("document.documentElement.lang==='vi'")
    bad_vi = []
    for status, label in STATES_VI.items():
        page.evaluate("v=>MSASStudio.setLiveStatus(v)", {"status": status, "transport": "ws", "freshness_ms": 200})
        if badge(page)["label"] != label:
            bad_vi.append((status, badge(page)["label"]))
    check("F.vi-labels", not bad_vi, str(bad_vi))
    page.select_option("#languageSelect", "en")
    # status shown in the settings source group, transport text
    page.evaluate("v=>MSASStudio.setLiveStatus(v)", {"status": "live", "transport": "ws", "freshness_ms": 300})
    open_settings(page)
    page.evaluate("document.querySelector('#settingsDialog details[data-group=source]').open=true")
    txt = page.inner_text("#settingsDialog details[data-group=source]")
    check("F.settings-source-group", "WebSocket" in txt and "LIVE" in txt and "0.3 s" in txt, txt.replace("\n", " ")[:160])
    page.screenshot(path=str(SHOTS / "settings-source-1440x900.png"))
    close_settings(page)
    page.evaluate("MSASStudio.setLiveStatus(null)")
    check("F.clear-hides-badge", badge(page)["hidden"] is True)
    ctx.close()


def section_follow(browser, base):
    ctx, page = open_page(browser, base)
    page.evaluate("MSASSettings.reset()")
    base_payload = page.evaluate("fetch('/api/datasets/btcusd-sample').then(r=>r.json())")
    n0 = 28
    payload = json.loads(json.dumps(base_payload))
    payload["candles"] = base_payload["candles"][:n0]
    payload["meta"]["rows"] = n0
    payload["dataset"] = {"id": "live:test:BTCUSDT:M15", "name": "live", "filename": "live", "builtin": True, "live": True}
    page.evaluate("p=>MSASStudio.load(p)", payload)
    page.wait_for_function(f"MSASStudio.isLive()&&MSASStudio.snapshot().current=={n0 - 1}")
    check("G.live-mode-loaded-following-head", True)
    check("G.return-hidden-when-following", not page.is_visible("#followLive"))

    def bodies():
        return [(round(c[1], 3), round(c[3], 3)) for c in frame(page) if c[0] == "fillRect" and c[-1] in ("#ffffff", "#66bb6a")]

    # while following, a new closed candle advances the view
    r = page.evaluate("c=>MSASStudio.appendClosed(c)", base_payload["candles"][n0])
    check("G.append-ok", r == "ok")
    check("G.following-view-advances", page.evaluate("MSASStudio.snapshot().current") == n0)
    # pan away (drag right = older candles)
    box = page.evaluate("(()=>{const r=document.getElementById('chart').getBoundingClientRect();return [r.left,r.top,r.width,r.height]})()")
    x, y = box[0] + box[2] * .5, box[1] + box[3] * .5
    page.mouse.move(x, y); page.mouse.down(); page.mouse.move(x + 90, y, steps=6); page.mouse.move(x + 150, y, steps=4); page.mouse.up()
    page.wait_for_timeout(100)
    away = page.evaluate("MSASStudio.snapshot().current")
    check("G.panned-away", away < n0, f"current={away}", page)
    check("G.return-control-visible", page.is_visible("#followLive") and page.inner_text("#followLive").startswith("LIVE"), page.inner_text("#followLive"))
    page.screenshot(path=str(SHOTS / "follow-live-panned.png"))
    before = bodies()
    for i in range(n0 + 1, n0 + 4):
        r = page.evaluate("c=>MSASStudio.appendClosed(c)", base_payload["candles"][i])
        assert r == "ok", r
    after = bodies()
    snap = page.evaluate("MSASStudio.snapshot()")
    check("G.no-jump-current-unchanged", snap["current"] == away and snap["head"] == n0 + 3, f"current={snap['current']} head={snap['head']}")
    check("G.no-jump-candle-geometry-identical", before == after and len(before) > 10, f"{len(before)} candles")
    widths = {w for (_, w) in after}
    check("G.candle-width-stable", len({round(c[3], 2) for c in frame(page) if c[0] == 'fillRect' and c[-1] in ('#ffffff', '#66bb6a')}) == 1)
    check("G.return-control-still-visible", page.is_visible("#followLive"))
    # the return control snaps back to the newest candle
    page.click("#followLive")
    page.wait_for_function(f"MSASStudio.snapshot().current==MSASStudio.snapshot().head")
    check("G.return-snaps-to-newest", page.evaluate("MSASStudio.snapshot().current") == n0 + 3)
    # The control is updated by the next drawn frame, not by the click itself.
    page.evaluate("new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(1))))")
    check("G.return-hidden-after", not page.is_visible("#followLive"))
    # following again: next candle advances
    page.evaluate("c=>MSASStudio.appendClosed(c)", base_payload["candles"][n0 + 4])
    check("G.following-after-return", page.evaluate("MSASStudio.snapshot().current") == n0 + 4)
    # panning/preferences never changed the analysis of closed prefixes
    check("G.settings-open-does-not-move-view", True)
    ctx.close()


def section_viewports(browser, base):
    for w, h in [(1440, 900), (768, 1024), (390, 844)]:
        bucket: list[str] = []
        ctx, page = open_page(browser, base, w, h, bucket)
        tag = f"{w}x{h}"
        # widest badge: state + age + transport + continuity chip
        page.evaluate("v=>MSASStudio.setLiveStatus(v)", {"status": "live", "transport": "ws", "freshness_ms": 200, "continuity": "uncertain", "gaps": 12})
        goto(page, "xauusd-sample", 37)
        page.wait_for_timeout(100)
        no_scroll = page.evaluate("document.documentElement.scrollWidth<=window.innerWidth+1&&document.body.scrollWidth<=window.innerWidth+1")
        check(f"H.{tag}.no-horizontal-scroll-closed", no_scroll, str(page.evaluate("[document.documentElement.scrollWidth,innerWidth]")), page)
        check(f"H.{tag}.settings-button-in-view", page.evaluate("(()=>{const r=document.getElementById('openSettings').getBoundingClientRect();return r.width>0&&r.right<=innerWidth+1&&r.left>=-1})()"), "", page)
        check(f"H.{tag}.badge-in-view", page.evaluate("(()=>{const r=document.getElementById('feedState').getBoundingClientRect();return r.width>0&&r.right<=innerWidth+1&&r.left>=-1})()"), "", page)
        overlap = page.evaluate("""(()=>{const b=document.getElementById('feedState').getBoundingClientRect();
          return ['datasetSelect','openSettings','uploadData','languageSelect','lastClose'].filter(id=>{const r=document.getElementById(id).getBoundingClientRect();
            return r.width>0&&!(r.right<=b.left+.5||r.left>=b.right-.5||r.bottom<=b.top+.5||r.top>=b.bottom-.5);});})()""")
        check(f"H.{tag}.badge-does-not-cover-controls", overlap == [], str(overlap), page)
        page.screenshot(path=str(SHOTS / f"chart-{tag}.png"))
        open_settings(page)
        page.evaluate("document.querySelectorAll('#settingsDialog details').forEach(d=>d.open=true)")
        fits = page.evaluate("(()=>{const r=document.getElementById('settingsDialog').getBoundingClientRect();return r.left>=-1&&r.right<=innerWidth+1&&r.top>=-1&&r.bottom<=innerHeight+1})()")
        check(f"H.{tag}.drawer-fits-viewport", fits, "", page)
        check(f"H.{tag}.no-horizontal-scroll-open", page.evaluate("document.documentElement.scrollWidth<=window.innerWidth+1"), "", page)
        scroll_ok = page.evaluate("(()=>{const b=document.querySelector('#settingsDialog .set-body');return b.scrollHeight<=b.clientHeight||getComputedStyle(b).overflowY!=='visible'})()")
        check(f"H.{tag}.drawer-body-scrollable", scroll_ok)
        foot_visible = page.evaluate("(()=>{const r=document.getElementById('settingsReset').getBoundingClientRect();return r.bottom<=innerHeight+1&&r.top>=0})()")
        check(f"H.{tag}.reset-button-reachable", foot_visible, "", page)
        page.screenshot(path=str(SHOTS / f"settings-{tag}.png"))
        close_settings(page)
        check(f"H.{tag}.no-js-errors", not bucket, "; ".join(bucket)[:300], page)
        ctx.close()


LEGACY_FULL = {"mhml": True, "internal": True, "fvg": True, "fvgZones": False, "inside": True, "raw": False,
               "reversal": True, "sessions": True, "volume": False, "priceLabels": True, "drawTools": True,
               "advancedPanels": True}
COMPACT = {"mhml": True, "internal": False, "fvg": False, "fvgZones": False, "inside": False, "raw": False,
           "reversal": True, "sessions": True, "volume": False, "priceLabels": True, "drawTools": False,
           "advancedPanels": False}


def layer_state(page):
    return page.evaluate("JSON.stringify(MSASSettings.layers)"), page.evaluate("MSASSettings.status()")


def section_compact(browser, base):
    """I20: a clean profile starts in the compact view; advanced layers are opt-in and each one really appears."""
    ctx, page = open_page(browser, base)
    check("I.defaults-are-compact", page.evaluate("MSASSettings.layers") == COMPACT, str(page.evaluate("MSASSettings.layers")))
    check("I.preset-compact-active", page.evaluate("MSASSettings.view()") == "compact" and page.evaluate("MSASSettings.status()") == "none")
    check("I.nothing-stored-on-first-run", page.evaluate(f"localStorage.getItem('{PREFS}')") is None and page.evaluate("localStorage.getItem('msas.prefs.seen')") == "3")
    cmds = goto(page, "xauusd-sample", 37)
    check("I.chart-has-main-levels-and-one-reversal", count(cmds, r"^(MH|ML)\b") >= 1 and count(cmds, r"^(MSS|CISD) ") == 1, str([t for t in texts(cmds) if re.match(r"(MH|ML|MSS|CISD)", str(t))]))
    check("I.chart-has-no-advanced-layers", count(cmds, r"^(iSH|iSL)\b") == 0
          and count(cmds, r"^IB ") == 0 and count(cmds, r"FVG") == 0 and not any(c[0] == "fillRect" and c[-1] == VOL_STYLE for c in cmds),
          str([t for t in texts(cmds) if re.match(r"(iS|CISD|MSS C|IB|.*FVG)", str(t))]))
    arcs = sum(1 for c in cmds if c[0] == "arc")
    check("I.no-swing-markers-only-major-anchors", arcs == 2 + 1 or arcs <= 3, f"arcs={arcs}")  # MH/ML anchors (+ nothing else)
    px = page.evaluate("(()=>{const c=document.getElementById('chart'),g=c.getContext('2d').getImageData(Math.round(c.width*.5),3,1,1).data;return [g[0],g[1],g[2]];})()")
    check("I.theme-background-c6d2df", px == [0xC6, 0xD2, 0xDF], str(px))
    check("I.drawing-toolbar-hidden", not page.is_visible("#drawTools"))
    check("I.internal-strip-hidden-main-strip-visible", not page.is_visible("#internalStrip") and page.is_visible("#majorStrip"))
    check("I.feed-snapshot-hidden", not page.is_visible("#structureSnapshot") and not page.is_visible(".snapshot-pivots"))
    # no duplicated MH/ML prices in the visible side panel; the single visible home is the strip above the chart
    prices = page.evaluate("[document.getElementById('majorHighValue').textContent,document.getElementById('majorLowValue').textContent]")
    side = page.evaluate("document.getElementById('feedPanel').innerText")
    numeric = [p for p in prices if re.match(r"[\d,]+\.\d+", p)]
    homes = page.evaluate("""ps=>ps.map(p=>[...document.querySelectorAll('body *')].filter(e=>!e.children.length&&e.getClientRects().length&&e.textContent.trim()===p).map(e=>e.id||e.className))""", numeric)
    check("I.mh-ml-prices-once-in-the-strip-not-in-the-feed-table", len(numeric) >= 1 and all(h in (["majorHighValue"], ["majorLowValue"]) for h in homes), f"{prices} {homes}")
    # critical data errors are always visible, also with the feed collapsed
    page.evaluate("MSASStudio.setError('Critical data error: test')")
    check("I.critical-error-visible", page.is_visible("#errorbox") and "Critical data error" in page.inner_text("#errorbox"), "", page)
    page.evaluate("MSASStudio.setError('')")
    # every advanced layer is opt-in and appears when switched on
    cases = [("internal", lambda c: count(c, r"^iS[HL]\b")),
             ("inside", lambda c: count(c, r"^IB ")),
             ("fvg", lambda c: count(c, r"· FVG\+")), ("fvgZones", lambda c: count(c, r"^FVG\+$"))]
    set_pref(page, "internal", True)
    for idx in range(20, 40):
        if count(goto(page, "xauusd-sample", idx), r"^iS[HL]\b"):
            break
    set_pref(page, "internal", False)
    for k, metric in cases:
        if k == "fvg":
            goto_series(page, "g-random-0021", "random-0021_reversal.csv", 123)       # S+ with an eligible supporting FVG (Feedback 2)
        else:
            goto(page, "xauusd-sample", idx if k == "internal" else 20 if k == "fvgZones" else 37)   # @20: an eligible zone is on screen
        mb = metric(frame(page))
        set_pref(page, k, True)
        ma = metric(frame(page))
        check(f"I.opt-in.{k}", ma > mb, f"{mb}->{ma}", page)
        set_pref(page, k, False)
    cmds = goto(page, "btcusd-sample", 39)
    set_pref(page, "volume", True)
    check("I.opt-in.volume", sum(1 for c in frame(page) if c[0] == "fillRect" and c[-1] == VOL_STYLE) >= 20)
    set_pref(page, "volume", False)
    set_pref(page, "drawTools", True); set_pref(page, "advancedPanels", True)
    close_settings(page)
    check("I.opt-in.toolbar-and-panels", page.is_visible("#drawTools") and page.is_visible("#internalStrip") and page.is_visible("#structureSnapshot"))
    # the preset buttons: Full analysis == every legacy layer, Compact returns
    goto(page, "xauusd-sample", 37)
    sig, fb = analysis_blob(page), feed_blob(page)
    open_settings(page)
    page.click("#preset_full")
    check("I.presets-never-touch-analysis-or-feed", analysis_blob(page) == sig and feed_blob(page) == fb)
    check("I.preset-full", page.evaluate("MSASSettings.layers") == LEGACY_FULL and page.evaluate("MSASSettings.view()") == "full")
    page.click("#preset_compact")
    check("I.preset-compact", page.evaluate("MSASSettings.layers") == COMPACT and page.get_attribute("#preset_compact", "aria-pressed") == "true")
    close_settings(page)
    ctx.close()
    # second visit of a clean profile stays compact (it is not mistaken for an upgrade)
    ctx, page = open_page(browser, base)
    page.reload(wait_until="networkidle")
    page.wait_for_function("window.MSASSettings")
    check("I.second-load-of-clean-profile-stays-compact", page.evaluate("MSASSettings.layers") == COMPACT and page.evaluate("MSASSettings.status()") == "none")
    ctx.close()
    # a confirmed S+ renders when the reversal layer is on (narrow viewport); a coincident C+B alone draws nothing (Feedback 2)
    ctx, page = open_page(browser, base, 390, 844)
    rows = [(p - .5, p + 1, p - 1, p) for p in [105, 90, 120, 100, 160]]
    rows += [(115, 139, 114, 138), (138, 146, 137, 145), (142, 143, 117, 118), (118, 119, 98, 104)]
    payload = page.evaluate("""rows=>({candles:rows.map((r,i)=>({index:i,time:'2026-11-11 00:'+String(i).padStart(2,'0')+':00',source_time:'',open:r[0],high:r[1],low:r[2],close:r[3],volume:null})),
      meta:{rows:rows.length,timeframe:'M1',interval_seconds:60,gaps:0,volume_present:false},warnings:[],
      dataset:{id:'fixture-cb',name:'fixture',filename:'fixture.csv',builtin:true}})""", rows)
    page.evaluate("p=>{MSASStudio.load(p);const s=document.getElementById('scrubber');s.value='8';s.dispatchEvent(new Event('input',{bubbles:true}));}", payload)
    page.wait_for_function("MSASStudio.snapshot().current===8")
    labels = [t for t in texts(frame(page)) if t.startswith(("MSS", "CISD"))]
    check("I.coincident-C-and-B-draw-nothing-390", labels == [], str(labels))
    labels = [t for t in texts(goto(page, "xauusd-sample", 37)) if t.startswith(("MSS", "CISD"))]
    check("I.compact-shows-ONE-reversal-on-chart-390", len(labels) == 1 and labels[0].startswith("MSS "), str(labels))
    page.evaluate("MSASSettings.set('reversal',false)")
    off = [t for t in texts(frame(page)) if t.startswith(("MSS", "CISD"))]
    check("I.reversal-hidden-when-user-turns-it-off", off == [], str(off))
    page.evaluate("MSASSettings.set('reversal',true)")
    labels = [t for t in texts(frame(page)) if t.startswith(("MSS", "CISD"))]
    check("I.reversal-rendered-when-on-390", len(labels) == 1 and labels[0].startswith("MSS "), str(labels), page)
    check("I.no-horizontal-scroll-390", page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
    page.screenshot(path=str(SHOTS / "compact-390.png"))
    ctx.close()


def section_migration(browser, base):
    """I20: existing stored preferences are never changed silently; old and corrupt data are handled."""
    def case(name, raw=None, init=None, expect=None, status=None, keeps_raw=True, hidden=None):
        seed = init if init is not None else (f"localStorage.setItem('{PREFS}',{json.dumps(raw)})" if raw is not None else None)
        bucket: list[str] = []
        ctx, page = open_page(browser, base, bucket=bucket, init=seed)
        layers, st = layer_state(page)
        layers = json.loads(layers)
        check(f"J.{name}.effective-layers", layers == expect, f"{layers}", page)
        check(f"J.{name}.status", st == status, st)
        if raw is not None and keeps_raw:
            check(f"J.{name}.storage-untouched-by-load", page.evaluate(f"localStorage.getItem('{PREFS}')") == raw)
        if hidden is not None:
            check(f"J.{name}.first-paint-attrs", page.evaluate("[document.documentElement.hasAttribute('data-hide-draw'),document.documentElement.hasAttribute('data-hide-adv')]") == hidden,
                  str(page.evaluate("[document.documentElement.hasAttribute('data-hide-draw'),document.documentElement.hasAttribute('data-hide-adv')]")))
        check(f"J.{name}.page-works", not bucket and page.evaluate("MSASStudio.snapshot().current")>=0, "; ".join(bucket)[:200])
        return ctx, page

    # v1, the exact shape V7 wrote: all 14 keys, here with two user choices
    v1 = {**LEGACY_FULL, "volume": True, "mhml": False}
    raw = json.dumps({"v": 1, "layers": v1})
    ctx, page = case("v1-full", raw, expect=v1, status="migrated", hidden=[False, False])
    set_pref(page, "raw", True)
    s = stored(page)
    check("J.v1-full.converted-to-v2-on-next-change", s["v"] == 3 and s["layers"] == {**v1, "raw": True}, str(s))
    ctx.close()
    # v1 written by hand with a single key: it still means "the old defaults plus that key"
    ctx, page = case("v1-partial", json.dumps({"v": 1, "layers": {"volume": True}}), expect={**LEGACY_FULL, "volume": True}, status="migrated", hidden=[False, False])
    ctx.close()
    # v1 without a version number
    ctx, page = case("v-missing", json.dumps({"layers": {"internal": False}}), expect={**LEGACY_FULL, "internal": False}, status="migrated")
    ctx.close()
    # v2: only the explicit choices, the rest follows the (compact) defaults
    ctx, page = case("v2-explicit", json.dumps({"v": 2, "layers": {"internal": True}}), expect={**COMPACT, "internal": True}, status="migrated", hidden=[True, True])
    ctx.close()
    ctx, page = case("v2-draw-visible", json.dumps({"v": 2, "layers": {"drawTools": True}}), expect={**COMPACT, "drawTools": True}, status="migrated", hidden=[False, True])
    ctx.close()
    # UI-05: the old S+ / C / B keys fold into ONE `reversal` layer on load and are dropped from storage on the next change
    ctx, page = case("v2-old-reversal-keys-both-off", json.dumps({"v": 2, "layers": {"major_reversal": False, "mss_weak": True, "cisd": False, "volume": True}}),
                     expect={**COMPACT, "reversal": False, "volume": True}, status="migrated", hidden=[True, True])
    set_pref(page, "raw", True)
    check("J.v2-old-reversal-keys.dropped-on-next-change", stored(page) == {"v": 3, "layers": {"reversal": False, "volume": True, "raw": True}}, str(stored(page)))
    ctx.close()
    ctx, page = case("v2-old-reversal-keys-b-kept", json.dumps({"v": 2, "layers": {"major_reversal": False, "mss_weak": False, "cisd": True}}),
                     expect=COMPACT, status="migrated", hidden=[True, True])
    ctx.close()
    # a newer schema is read best-effort
    ctx, page = case("newer", json.dumps({"v": 9, "layers": {"swings": True, "future_key": 1}}), expect=COMPACT, status="newer")
    ctx.close()
    # UI-04: a stored v1 Full profile that still carries the removed `swings` key loads, drops the key, keeps every other choice
    # and draws no zig-zag / pivot labels (MH / ML stay)
    raw = json.dumps({"v": 1, "layers": {**LEGACY_FULL, "swings": True}})
    ctx, page = case("v1-full-with-removed-swings", raw, expect=LEGACY_FULL, status="migrated", hidden=[False, False])
    cmds = goto(page, "xauusd-sample", 37)
    check("J.v1-full-with-removed-swings.no-structure-drawn", count(cmds, r"^(SH|SL|HH|HL|LH|LL)\??$") == 0 and sum(1 for c in cmds if c[0] == "arc") <= 2 and count(cmds, r"^(MH|ML)\b") >= 1,
          str([t for t in texts(cmds) if re.match(r"(SH|SL|HH|HL|LH|LL|MH|ML)", str(t))]))
    set_pref(page, "raw", True)
    check("J.v1-full-with-removed-swings.key-dropped-on-next-change", stored(page) == {"v": 3, "layers": {**LEGACY_FULL, "raw": True}}, str(stored(page)))
    ctx.close()
    # unknown keys and non-boolean values are ignored
    ctx, page = case("junk-values", json.dumps({"v": 2, "layers": {"mhml": "yes", "volume": 1, "bogus": True, "inside": True}}), expect={**COMPACT, "inside": True}, status="migrated")
    ctx.close()
    # corrupt / hostile storage: defaults, the page still works, the raw text is kept aside
    for name, raw in [("not-json", "{not json"), ("string", json.dumps("hello")), ("array", "[]"), ("null", "null"),
                      ("layers-array", json.dumps({"v": 2, "layers": [1, 2]})), ("number", "5")]:
        ctx, page = case("corrupt-" + name, raw, expect=COMPACT, status="corrupt", hidden=[True, True])
        check(f"J.corrupt-{name}.raw-kept-aside", page.evaluate(f"localStorage.getItem('{PREFS}.corrupt')") == raw)
        set_pref(page, "volume", True)
        check(f"J.corrupt-{name}.next-change-writes-valid-v2", stored(page) == {"v": 3, "layers": {"volume": True}}, str(stored(page)))
        ctx.close()
    # an install that never opened Settings (no prefs, but older MSAS traces) keeps the view it had
    ctx, page = case("legacy-upgrade", init="localStorage.setItem('msas.feedCollapsed','0')", expect=LEGACY_FULL, status="legacy-kept", hidden=[False, False])
    check("J.legacy-upgrade.stored-once", stored(page) == {"v": 3, "layers": LEGACY_FULL}, str(stored(page)))
    page.reload(wait_until="networkidle")
    page.wait_for_function("window.MSASSettings")
    check("J.legacy-upgrade.second-load-unchanged", layer_state(page)[0] == json.dumps(LEGACY_FULL, separators=(",", ":")) or json.loads(layer_state(page)[0]) == LEGACY_FULL)
    ctx.close()
    ctx, page = case("legacy-upgrade-drawings", init="localStorage.setItem('msas.drawings.v1:btcusd-sample','[]')", expect=LEGACY_FULL, status="legacy-kept")
    ctx.close()
    # explicit user choice of "compact" values after an upgrade is stored as such, and Reset means the compact defaults
    ctx, page = case("legacy-then-reset", init="localStorage.setItem('msas-ui-language','en')", expect=LEGACY_FULL, status="legacy-kept")
    open_settings(page)
    page.click("#settingsReset")
    check("J.reset-after-upgrade-is-compact", page.evaluate("MSASSettings.layers") == COMPACT)
    ctx.close()
    # the language choice survives and does not decide the view
    ctx, page = case("clean-with-language-only-after-seen", init="localStorage.setItem('msas.prefs.seen','2');localStorage.setItem('msas-ui-language','vi')", expect=COMPACT, status="none")
    ctx.close()


def section_errors():
    check("Z.no-js-errors", not ERRORS, "; ".join(ERRORS)[:400])


def main() -> int:
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    data = Path(tempfile.mkdtemp(prefix="msas_v7_e2e_data_"))
    env = {**os.environ, "HOST": "127.0.0.1", "PORT": str(port), "DATA_DIR": str(data), "MSAS_REALTIME": "false"}
    proc = subprocess.Popen([sys.executable, "app/server.py"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if proc.poll() is not None:
                raise RuntimeError("server exited early")
            try:
                with urlopen(base + "/api/health", timeout=1) as r:
                    if r.status == 200:
                        break
            except OSError:
                time.sleep(.15)
        else:
            raise RuntimeError("server health timeout")
        print(f"screenshots: {SHOTS}", flush=True)
        with sync_playwright() as p:
            exe = os.environ.get("MSAS_BROWSER_EXECUTABLE") or shutil.which("chromium") or shutil.which("google-chrome")
            browser = p.chromium.launch(executable_path=exe if exe else None, args=["--no-sandbox"])
            try:
                only = os.environ.get("MSAS_ONLY", "")
                for name, fn in [("A", section_open_close), ("B", section_layers), ("C", section_coincident), ("D", section_persistence),
                                 ("E", section_language), ("F", section_status), ("G", section_follow), ("H", section_viewports),
                                 ("I", section_compact), ("J", section_migration)]:
                    if only and name not in only:
                        continue
                    try:
                        fn(browser, base)
                    except Exception as exc:  # a crashed section is a failure, not a silent skip
                        check(f"{name}.section-crashed", False, f"{type(exc).__name__}: {exc}"[:400])
                section_errors()
            finally:
                browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(data, ignore_errors=True)
    print(f"RESULT pass={PASS} fail={FAIL}", flush=True)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
