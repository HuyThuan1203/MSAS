"""G8 I32: the protected desktop payload and every HTTP route of the desktop handler never serve the raw core JS.

This is an exposure regression test, NOT a secrecy claim: QuickJS bytecode is reversible and the repository
source is public (docs/v7/SECURITY_AND_DATA_RIGHTS.md, docs/v7/DESKTOP_RUNTIME.md)."""
from __future__ import annotations

import http.client
import io
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'app'), str(ROOT / 'scripts')]
import build_desktop_windows as B  # noqa: E402
import desktop_service as D  # noqa: E402
import server  # noqa: E402

CORE_FILES = ('static/engine.js', 'static/advanced_engine.js', 'engine_worker/desktop_session.js', 'engine_worker/worker.js')
NAMES = ('engine.js', 'advanced_engine.js', 'desktop_session.js', 'worker.js')


def markers():
    """Distinctive long lines of the real core sources: any byte-for-byte copy in a response or file contains them."""
    out = []
    for f in CORE_FILES:
        lines = [x.strip() for x in (ROOT / f).read_text('utf-8').splitlines() if len(x.strip()) >= 70 and not x.strip().startswith(('//', '*', '/*'))]
        out += [x.encode('utf-8') for x in lines[:: max(1, len(lines) // 6)][:6]]
    return out


def tricks():
    out = []
    for n in NAMES:
        base = ['/' + n, '/static/' + n, '/engine_worker/' + n, '/' + n.upper(), '/' + n.capitalize(), '/' + n + '/', '/' + n + '.', '/' + n + '%20',
                '/' + n + '%00', '/' + n + '%00.html', '/' + n + '?x=1', '/' + n + '#a', '/' + n + '::$DATA', '/' + n + '.map', '/' + n + '~',
                '/./' + n, '//' + n, '/\\' + n, '/%5c' + n, '/..%2f' + n, '/static/../' + n, '/static/..%2f' + n, '/%2e%2e/' + n,
                '/%2e/' + n, '/%252e%252e/' + n, '/..\\static\\' + n, '/api/../' + n, '/' + n.replace('e', '%65', 1), '/' + n.replace('.', '%2e'),
                '/' + n.replace('.', '%252e'), '/static//' + n, '/static/./' + n, '/index.html/../' + n, '/....//' + n]
        out += base
    out += ['/api/desktop/../../static/engine.js', '/MSAS_Standalone_Offline.html', '/dist/MSAS_Standalone_Offline.html', '/../static/engine.js']
    return out


class DesktopRoutes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.bundle = Path(cls.tmp.name) / 'bundle'
        B.stage_payload(cls.bundle)
        cls.saved = (server.STATIC, server.SAMPLES, dict(server.BUILTIN), server.API_TOKEN)
        server.STATIC, server.SAMPLES = cls.bundle / 'static', cls.bundle / 'samples'
        server.API_TOKEN = ''
        cls.err = redirect_stderr(io.StringIO())
        cls.err.__enter__()
        cls.http = D.DesktopService._bind(server, 0)             # the REAL desktop handler class and route table
        cls.port = cls.http.server_address[1]
        threading.Thread(target=cls.http.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True).start()
        cls.markers = markers()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.http.server_close()
        cls.err.__exit__(None, None, None)
        server.STATIC, server.SAMPLES, builtin, server.API_TOKEN = cls.saved
        server.BUILTIN = builtin
        cls.tmp.cleanup()

    def call(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            c.putheader('Host', f'127.0.0.1:{self.port}')
            for k, v in (headers or {}).items():
                c.putheader(k, v)
            if body is not None:
                c.putheader('Content-Length', str(len(body)))
            c.endheaders(body)
            r = c.getresponse()
            return r.status, r.read()
        finally:
            c.close()

    def test_markers_are_real(self):
        self.assertGreaterEqual(len(self.markers), 12)

    def test_core_routes_and_path_tricks_never_serve_core_js(self):
        for path in D.CORE_ROUTES + tuple(tricks()):
            for method in ('GET', 'HEAD', 'POST', 'DELETE'):
                try:
                    st, body = self.call(method, path, b'{}' if method == 'POST' else None, {'Content-Type': 'application/json'})
                except (http.client.HTTPException, OSError):
                    continue
                self.assertNotEqual(st, 200, (method, path))
                for m in self.markers:
                    self.assertNotIn(m, body, (method, path))

    def test_the_page_and_every_staged_asset_are_free_of_core_code(self):
        for rel in ('/', '/studio.js', '/index.html', '/live_controller.js', '/settings.js', '/drawings.js', '/i18n.js', '/chart-theme.js', '/studio.css'):
            st, body = self.call('GET', rel)
            self.assertEqual(st, 200, rel)
            for m in self.markers:
                self.assertNotIn(m, body, rel)
        _, html = self.call('GET', '/')
        self.assertNotIn(b'engine.js', html)

    def test_staged_tree_has_no_core_file_or_copy(self):
        for f in self.bundle.rglob('*'):
            if f.is_file():
                self.assertNotIn(f.name, NAMES + ('MSAS_Standalone_Offline.html',), f)
                data = f.read_bytes()
                for m in self.markers:
                    self.assertNotIn(m, data, f)

    def test_api_routes_do_not_expose_sources(self):
        for path in ('/api/health', '/api/datasets', '/api/live/config', '/api/diagnostics/snapshot'):
            st, body = self.call('GET', path)
            for m in self.markers:
                self.assertNotIn(m, body, path)

    def test_packaging_command_adds_only_the_staged_static_folder(self):
        src = (ROOT / 'scripts' / 'build_desktop_windows.py').read_text('utf-8')
        self.assertIn('str(STAGE/"static")', src)
        self.assertNotIn('str(ROOT/"static")', src)
        self.assertNotIn('str(ROOT/"engine_worker")', src)


class WebServerIsPublicByDesign(unittest.TestCase):
    def test_web_and_docker_builds_serve_the_core_because_the_source_is_public(self):
        http_ = server.Server(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=http_.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True).start()
        try:
            c = http.client.HTTPConnection('127.0.0.1', http_.server_address[1], timeout=10)
            c.request('GET', '/engine.js')
            r = c.getresponse()
            r.read()
            self.assertEqual(r.status, 200)          # documented: only the desktop artifact withholds it
        finally:
            http_.shutdown()
            http_.server_close()


class LicenceManifest(unittest.TestCase):
    def test_manifest_covers_the_pinned_artifacts(self):
        doc = (ROOT / 'docs' / 'v7' / 'LICENSES.md').read_text('utf-8')
        wf = (ROOT / '.github' / 'workflows' / 'desktop-windows.yml').read_text('utf-8')
        for pin in ('pyinstaller==6.16.0', 'pywebview==6.1'):
            self.assertIn(pin, wf)                                   # the workflow still pins what the manifest lists
        for needle in ('PyInstaller', '6.16.0', 'pywebview', '6.1', 'QuickJS-NG', 'MIT', 'Inno Setup', 'WebView2', 'pythonnet', 'OWNER'):
            self.assertIn(needle, doc)
        build = (ROOT / 'scripts' / 'build_desktop_windows.py').read_text('utf-8')
        self.assertIn('QJS_SHA', build)                              # the QuickJS download stays checksum-pinned


class HonestDocs(unittest.TestCase):
    def test_docs_state_the_limits_plainly(self):
        sec = (ROOT / 'docs' / 'v7' / 'SECURITY_AND_DATA_RIGHTS.md').read_text('utf-8').lower()
        for phrase in ('reversible', 'public', 'no secrecy', 'not encryption'):
            self.assertIn(phrase, sec)
        desk = (ROOT / 'docs' / 'v7' / 'DESKTOP_RUNTIME.md').read_text('utf-8').lower()
        self.assertIn('reversible', desk)
        for bad in ('uncrackable', 'unbreakable', 'cannot be reverse', 'fully protected', 'encrypted engine'):
            self.assertNotIn(bad, sec + desk)


if __name__ == '__main__':
    unittest.main()
