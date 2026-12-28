"""The page the desktop installers really ship (Feedback 6, 1.2.0): scripts/build_desktop_windows.py stages a changed studio.js, with an asynchronous bridge
to the native engine in place of the JavaScript one. In the first 1.2.0 build a helper was cut out with the old engine code: the web page worked, the
installed app showed an empty live chart. Here the staged page runs in real Chromium against the desktop service; the engine session runs under Node and the
feed is the offline simulator."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / p) for p in ('tests', 'scripts', 'app', '.')]
import build_desktop_windows as B  # noqa: E402
import desktop_service as D  # noqa: E402
import fb_u1_support as U  # noqa: E402
import v71_ui_harness as H  # noqa: E402
from engine_worker.native_session import node_command  # noqa: E402

LIVE = 'live:simulated:BTCUSDT:M1'
SHOWN = f"window.MSASStudio?.isLive()&&MSASStudio.datasetId()==='{LIVE}'&&document.querySelector('#lastClose').textContent!=='--'&&MSASNativeBridge.stats().ok>0"


@unittest.skipUnless(shutil.which('node'), 'node required (qa_gate --require-node fails without it)')
class StagedPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pw, cls.browser = H.require_browser()
        cls.addClassCleanup(pw.stop)
        cls.addClassCleanup(cls.browser.close)
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(cls.tmp.cleanup)
        B.stage_payload(Path(cls.tmp.name) / 'bundle')
        svc = D.DesktopService(Path(cls.tmp.name) / 'bundle', Path(cls.tmp.name) / 'home', node_command(), mode='simulated', port=0)
        cls.url = svc.start()
        cls.addClassCleanup(svc.stop)

    def setUp(self):
        self.errors = []
        self.page = self.browser.new_page(viewport={'width': 1440, 'height': 900})
        self.addCleanup(self.page.close)
        self.page.on('pageerror', lambda e: self.errors.append(str(e)))
        self.page.goto(self.url + '/?diagnostics=1')
        self.page.wait_for_function(SHOWN, timeout=30000)

    def tearDown(self):
        self.assertEqual(self.errors, [])
        self.assertEqual(self.page.evaluate("[document.querySelector('#errorbox').textContent,MSASNativeBridge.stats().errors]"), ['', 0])

    def test_live_chart_moves_and_closes_candles(self):
        page = self.page
        rows, close = page.evaluate("[MSASStudio.viewport().rows,document.querySelector('#lastClose').textContent]")
        page.wait_for_function("n=>MSASStudio.viewport().rows>n", arg=rows, timeout=20000)
        page.wait_for_function("c=>document.querySelector('#lastClose').textContent!==c", arg=close, timeout=20000)
        v = page.evaluate('MSASStudio.viewport()')
        self.assertLess(v['w'] - v['left'] - v['innerW'], 100, 'the plot ends where the axis begins')

    def test_replay_steps_show_the_structure(self):
        page = self.page
        page.select_option('#datasetSelect', 'btcusd-sample')
        page.wait_for_function("!MSASStudio.isLive()&&MSASStudio.datasetId()==='btcusd-sample'")
        U.goto_index(page, 30)
        page.wait_for_function("MSASStudio.badges().placed.filter(b=>['MH','ML'].some(n=>b.text.startsWith(n))).length===2", timeout=10000)
        self.assertEqual(page.inner_text('#majorDirection').strip(), 'UP')


if __name__ == '__main__':
    unittest.main()
