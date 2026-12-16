"""Installer payload hygiene (G10 finding): no compiled plugin caches, no build-host paths."""
import py_compile
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import build_desktop_windows as B  # noqa: E402


class BuildHygiene(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_staged_plugins_have_no_pycache_even_if_the_source_tree_does(self):
        probe = B.ROOT / 'plugins' / 'builtin' / 'sma_overlay' / 'plugin.py'
        py_compile.compile(str(probe), cfile=str(probe.parent / '__pycache__' / 'plugin.fbtest.pyc'), doraise=True)
        self.addCleanup(lambda: (probe.parent / '__pycache__' / 'plugin.fbtest.pyc').unlink(missing_ok=True))
        out = B.stage_plugins(self.tmp)
        self.assertTrue((out / 'sma_overlay' / 'plugin.py').is_file(), 'plugin sources are bundled')
        self.assertEqual([p.name for p in out.rglob('*') if p.suffix in ('.pyc', '.pyo') or p.name == '__pycache__'], [])

    def test_payload_scan_rejects_the_build_host_path_and_accepts_a_clean_payload(self):
        (self.tmp / 'clean.txt').write_text('nothing here', encoding='utf-8')
        B.assert_no_build_paths(self.tmp)
        (self.tmp / 'leak.pyc').write_bytes(b'\x00' + str(B.ROOT).encode('utf-8') + b'\\plugins\\x.py')
        with self.assertRaises(SystemExit) as ctx:
            B.assert_no_build_paths(self.tmp)
        self.assertIn('leak.pyc', str(ctx.exception))


if __name__ == '__main__':
    unittest.main()
