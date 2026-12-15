"""I02: one product version (VERSION file); builders, workflows and /api/health must not carry their own."""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
sys.path.insert(0, str(ROOT))
import server  # noqa: E402

VERSION = (ROOT / 'VERSION').read_text(encoding='utf-8').strip()


class ProductVersionTests(unittest.TestCase):
    def test_version_is_semver_with_optional_prerelease(self):
        self.assertRegex(VERSION, r'^\d+\.\d+\.\d+(-[0-9A-Za-z.]+)?$')

    def test_health_source_is_version_file(self):
        self.assertEqual(server.APP_VERSION, VERSION)
        self.assertNotIn("'version':'5.5.0'", (ROOT / 'app' / 'server.py').read_text(encoding='utf-8'))

    def test_no_stale_literal_versions_in_build_files(self):
        stale = re.compile(r'(?<![\d.])(1\.0\.0|1\.1\.0|7\.0\.0)(?![\d.])')
        for rel in ('scripts/build_desktop_windows.py', 'scripts/build_desktop_macos.py',
                    'scripts/desktop_macos_entry.py', '.github/workflows/desktop-windows.yml',
                    '.github/workflows/desktop-macos.yml'):
            text = (ROOT / rel).read_text(encoding='utf-8')
            self.assertIsNone(stale.search(text), f'{rel} carries a literal product version')

    def test_installer_names_follow_version(self):
        win = (ROOT / 'scripts' / 'build_desktop_windows.py').read_text(encoding='utf-8')
        mac = (ROOT / 'scripts' / 'build_desktop_macos.py').read_text(encoding='utf-8')
        self.assertIn('MSAS_@VERSION@_Setup_x64', win)
        self.assertIn('MSAS_{VERSION}_macOS_{arch}.dmg', mac)


if __name__ == '__main__':
    unittest.main()
