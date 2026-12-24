"""Feedback 4 D4: scripts/qa_gate.py --jobs N runs the same steps with the same verdicts, and time-limited suites run alone."""
from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'scripts')]
import qa_gate as G  # noqa: E402

# Each fake suite writes the moment it starts and ends, and exits with the code in its name.
SUITE = """import sys,time,pathlib
me=pathlib.Path(__file__);a=time.time();time.sleep(.4);me.with_suffix('.span').write_text(f'{a} {time.time()}')
print('out of '+me.stem);sys.exit(int(me.stem[-1]))
"""


class GateJobs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def gate(self, names, exclusive, jobs):
        for n in names:
            (self.dir / n).write_text(SUITE, encoding='utf-8')
        with mock.patch.object(G, 'EXCLUSIVE', exclusive), mock.patch.object(G, 'LOG_DIR', self.dir / 'logs'), \
                mock.patch.object(G, 'ROOT', self.dir), contextlib.redirect_stdout(io.StringIO()) as out:
            res = G.run_all([(n, [sys.executable, str(self.dir / n)], 60) for n in names], jobs)
        spans = {n: tuple(map(float, (self.dir / n).with_suffix('.span').read_text().split())) for n in names}
        return res, spans, out.getvalue()

    def test_same_entries_and_verdicts_with_a_serial_tail(self):
        names = ['a0.py', 'slow0.py', 'b1.py', 'c0.py', 'alone1.py', 'd0.py']
        one, _, _ = self.gate(names, {'slow0.py', 'alone1.py'}, 1)
        many, spans, out = self.gate(names, {'slow0.py', 'alone1.py'}, 4)
        view = lambda rs: [(r['name'], r['status'], r['exit_code'], r.get('tail')) for r in rs]
        self.assertEqual(view(many), view(one))
        self.assertEqual([r['name'] for r in many], names)                       # report order does not depend on timing
        self.assertEqual([r['status'] for r in many], ['PASS', 'PASS', 'FAIL', 'PASS', 'FAIL', 'PASS'])
        for r in many:
            self.assertIn('out of ' + r['name'][:-3], (self.dir / r['log']).read_text('utf-8'))   # a full log per step
        self.assertEqual(len({r['log'] for r in many}), len(names))
        for n in ('slow0.py', 'alone1.py'):                                      # nothing overlaps an exclusive suite
            for m in names:
                if m != n:
                    self.assertTrue(spans[m][1] <= spans[n][0] or spans[n][1] <= spans[m][0], (n, m, spans))
        self.assertTrue(any(spans[a][0] < spans[b][1] and spans[b][0] < spans[a][1]
                            for a in ('a0.py', 'b1.py') for b in ('c0.py', 'd0.py')), 'nothing ran in parallel')
        for n in names:                                                          # the output of a step is one block
            self.assertRegex(out, rf"out of {n[:-3]}\n(failing checks:.*\n)?\[(PASS|FAIL)\] {n}")

    def unittest_step(self, body, required):
        (self.dir / 'test_x.py').write_text('import sys,unittest\nsys.path.insert(0,%r)\n' % str(ROOT / 'tests') + body, encoding='utf-8')
        with mock.patch.object(G, 'LOG_DIR', self.dir / 'logs'), mock.patch.object(G, 'ROOT', self.dir), \
                mock.patch.object(G, 'REQUIRE_BROWSER', required), contextlib.redirect_stdout(io.StringIO()):
            return G.run('x', [sys.executable, '-m', 'unittest', 'discover', '-s', str(self.dir), '-v', '-p', 'test_x.py'], 60)

    def test_a_module_that_ran_nothing_is_not_a_pass(self):
        # The real message of the harness every browser module uses, raised where they raise it.
        no_browser = ("from unittest import mock\nimport v71_ui_harness as H\ndef setUpModule():\n"
                      "    with mock.patch.dict(sys.modules, {'playwright': None, 'playwright.sync_api': None}):\n        H.require_browser()\n")
        test = "class T(unittest.TestCase):\n    def test_a(self): pass\n"
        self.assertEqual(self.unittest_step(test, True)['status'], 'PASS')
        self.assertEqual(self.unittest_step(no_browser + test, False)['status'], 'SKIP')
        required = self.unittest_step(no_browser + test, True)
        self.assertEqual(required['status'], 'FAIL')
        self.assertIn('playwright not installed', ' '.join(required['failed']))
        self.assertEqual(self.unittest_step("@unittest.skip('later')\n" + test, True)['status'], 'SKIP')        # every test skipped, not for a browser
        some = "@unittest.skip('Playwright not installed; run elsewhere')\nclass S(unittest.TestCase):\n    def test_b(self): pass\n" + test
        self.assertEqual(self.unittest_step(some, False)['status'], 'PASS')
        self.assertEqual(self.unittest_step(some, True)['status'], 'FAIL')

    def test_every_browser_module_skips_with_a_reason_the_gate_knows(self):
        for file in sorted((ROOT / 'tests').glob('test*.py')):
            text = file.read_text('utf-8')
            if 'sync_playwright' in text and 'require_browser' not in text:
                self.assertRegex(text, G.NO_BROWSER, file.name)

    def test_the_lists_name_existing_suites(self):
        for n in G.EXCLUSIVE | set(G.LONGEST):
            self.assertTrue((ROOT / 'tests' / n).is_file(), n)
        for n in G.NODE_SUITES:
            self.assertTrue((ROOT / n).is_file(), n)


if __name__ == '__main__':
    unittest.main()
