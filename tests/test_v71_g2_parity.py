"""V7.1 G2 gate hook: runs the Node parity and S+/C/B oracle suites inside unittest discovery.

tests/test_v71_parity.js          cold-full == cold-slice == stream == isolated script == engine_worker,
                                  every prefix of the four approved datasets and of revised histories.
tests/test_v71_signal_semantics.js independent strict-Close S+ / C / B oracle at every prefix.
The rendered-canvas parity runs separately (needs Chromium): python scripts/qa/v71_render_parity.py
"""
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which('node')


@unittest.skipUnless(NODE, 'Node.js not installed')
class G2Parity(unittest.TestCase):
    def run_node(self, name):
        r = subprocess.run([NODE, str(ROOT / 'tests' / name)], cwd=ROOT, capture_output=True,
                           text=True, encoding='utf-8', timeout=120)
        self.assertEqual(r.returncode, 0, (r.stdout + r.stderr)[-2000:])
        self.assertIn('PASS', r.stdout)

    def test_cold_stream_isolated_worker_parity(self):
        self.run_node('test_v71_parity.js')

    def test_signal_semantics_oracle(self):
        self.run_node('test_v71_signal_semantics.js')


if __name__ == '__main__':
    unittest.main()
