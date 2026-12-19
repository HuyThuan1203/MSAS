"""Feedback 2: the standalone offline HTML opened from file:// (no server, network blocked) uses the same reversal/FVG projection
as the served app: xauusd-sample @37 -> S+ slot only; @20 -> exactly one eligible FVG+ zone (zone at=16, down)."""
import sys
import unittest
from pathlib import Path

try:
    from playwright.sync_api import sync_playwright
except ModuleNotFoundError as exc:
    if exc.name != 'playwright':
        raise
    sync_playwright = None

DIST = Path(__file__).resolve().parents[1] / "dist" / "MSAS_Standalone_Offline.html"


@unittest.skipIf(sync_playwright is None, 'Playwright not installed; executed by browser-e2e with QA dependencies')
class OfflineFile(unittest.TestCase):
    def test_file_url_projection(self):
        with sync_playwright() as p:
            b = p.chromium.launch()
            ctx = b.new_context(viewport={"width": 1280, "height": 800}, offline=True)
            page = ctx.new_page()
            errs = []
            page.on("pageerror", lambda e: errs.append(str(e)))
            requests = []
            page.on("request", lambda r: requests.append(r.url) if not r.url.startswith(("file:", "data:", "blob:")) else None)
            page.goto(DIST.as_uri() + "?diagnostics=1")
            page.wait_for_function("window.MSASStudio&&MSASStudio.datasetId&&MSASStudio.datasetId()")
            page.select_option("#datasetSelect", "xauusd-sample")
            page.wait_for_function("MSASStudio.datasetId()==='xauusd-sample'&&!document.getElementById('datasetSelect').disabled")
            for idx, want_fvg in ((37, 0), (20, 1)):
                page.evaluate("i=>{const s=document.getElementById('scrubber');s.value=String(i);s.dispatchEvent(new Event('input',{bubbles:true}));}", idx)
                page.wait_for_function("i=>MSASStudio.snapshot().current===i", arg=idx)
                f = page.evaluate("MSASStudio.fvg()")
                self.assertEqual(len(f["projection"]["visible"]), want_fvg, (idx, f["projection"]["counts"]))
            self.assertEqual(requests, [])
            self.assertEqual(errs, [])
            b.close()


if __name__ == "__main__":
    sys.exit(unittest.main())
