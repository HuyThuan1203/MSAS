"""I02: /api/health reports build info when the packaged app ships BUILD_INFO.json, and omits it otherwise."""
import json
import sys
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
sys.path.insert(0, str(ROOT))
import server  # noqa: E402


def health():
    http = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{http.server_port}/api/health', timeout=5) as r:
            return json.load(r)
    finally:
        http.shutdown()
        http.server_close()


class BuildInfoTests(unittest.TestCase):
    def tearDown(self):
        server.BUILD_INFO = {}

    def test_absent_in_a_plain_checkout(self):
        server.BUILD_INFO = {}
        self.assertNotIn('build', health())

    def test_present_when_the_bundle_provides_it(self):
        info = {'commit': 'a' * 40, 'dirty': False, 'arch': 'x64', 'built_utc': '2026-12-16T00:00:00Z'}
        server.BUILD_INFO = info
        h = health()
        self.assertEqual(h['build'], info)
        self.assertEqual(h['version'], server.APP_VERSION)


if __name__ == '__main__':
    unittest.main()
