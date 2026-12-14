"""The staged desktop payload must not reference the JS engines it strips."""
import sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import build_desktop_windows as B  # noqa: E402


class StageTest(unittest.TestCase):
    def test_staged_studio_has_native_live_head(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'stage'
            B.stage_payload(dest)          # asserts every engine reference is removed
            js = (dest / 'static' / 'studio.js').read_text('utf-8')
            html = (dest / 'static' / 'index.html').read_text('utf-8')
        self.assertIn("/api/desktop/analyze", js)
        self.assertIn("headAnalysis=null;", js)
        self.assertNotIn('createStream', js)
        self.assertNotIn('advanced_engine.js', html)
        self.assertNotIn('/engine.js', html)


if __name__ == '__main__':
    unittest.main()
