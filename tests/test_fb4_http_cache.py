"""Feedback 4 D3: validators and compression of the local server; the security headers stay as they were."""
from __future__ import annotations

import gzip
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app')]
import server  # noqa: E402

GZ = {'Accept-Encoding': 'gzip, deflate, br'}


class HttpCache(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='msas_fb4_')).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        (self.root / 'app.js').write_text('const answer=42;\n' * 400, encoding='utf-8')
        (self.root / 'tiny.css').write_text('a{color:red}', encoding='utf-8')
        (self.root / 'pic.png').write_bytes(bytes(4096))
        self.addCleanup(setattr, server, 'STATIC', server.STATIC)
        server.STATIC = self.root
        self.httpd = server.Server(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=self.httpd.serve_forever, kwargs={'poll_interval': .05}, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def get(self, path, headers=None, method='GET', body=None):
        c = http.client.HTTPConnection('127.0.0.1', self.httpd.server_address[1], timeout=30)
        try:
            c.request(method, path, body=body, headers=headers or {})
            r = c.getresponse()
            return r.status, {'version': r.version, **{k.lower(): v for k, v in r.getheaders()}}, r.read()
        finally:
            c.close()

    def test_static_revalidates_with_304_and_a_changed_file_is_sent_again(self):
        raw = (self.root / 'app.js').read_bytes()
        status, h, body = self.get('/app.js')
        self.assertEqual((status, body), (200, raw))
        self.assertNotIn('content-encoding', h)
        self.assertEqual((h['version'], h['connection']), (11, 'close'))   # Chromium ignores the ETag of an HTTP/1.0 reply
        tag = h['etag']
        for seen in (tag, tag.removeprefix('W/'), '"x", ' + tag, '*'):
            status, h, body = self.get('/app.js', {'If-None-Match': seen, **GZ})
            self.assertEqual((status, body), (304, b''), seen)
            self.assertEqual((h['etag'], h['cache-control'], h['x-content-type-options'], h['referrer-policy']),
                             (tag, 'no-cache', 'nosniff', 'no-referrer'))
        self.assertEqual(self.get('/app.js', {'If-None-Match': '"other"'})[0], 200)
        # Same length, new content: the validator follows the content, never an old copy.
        (self.root / 'app.js').write_bytes(raw.replace(b'42', b'43'))
        os.utime(self.root / 'app.js', ns=(1, 10**18))
        status, h, body = self.get('/app.js', {'If-None-Match': tag})
        self.assertEqual((status, body), (200, raw.replace(b'42', b'43')))
        self.assertNotEqual(h['etag'], tag)
        # ... also when the copy keeps the old time and size (an unpacked archive, a restored backup).
        tag, st = h['etag'], os.stat(self.root / 'app.js')
        (self.root / 'app.js').write_bytes(raw.replace(b'42', b'44'))
        os.utime(self.root / 'app.js', ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertEqual(os.stat(self.root / 'app.js').st_mtime_ns, st.st_mtime_ns)
        status, h, body = self.get('/app.js', {'If-None-Match': tag, **GZ})
        self.assertEqual(status, 200)
        self.assertEqual(gzip.decompress(body), raw.replace(b'42', b'44'))
        self.assertNotEqual(h['etag'], tag)

    def test_static_gzip_only_when_accepted_and_useful(self):
        raw = (self.root / 'app.js').read_bytes()
        status, h, body = self.get('/app.js', GZ)
        self.assertEqual((status, h['content-encoding'], h['vary']), (200, 'gzip', 'Accept-Encoding'))
        self.assertEqual(int(h['content-length']), len(body))
        self.assertLess(len(body), len(raw) // 4)
        self.assertEqual(gzip.decompress(body), raw)
        self.assertEqual((h['content-type'], h['cache-control'], h['x-content-type-options'], h['referrer-policy']),
                         ('text/javascript; charset=utf-8', 'no-cache', 'nosniff', 'no-referrer'))
        for value in ('', 'identity', 'br', 'gzip;q=0', 'gzip;q=0, *', '*;q=0', 'gzip;q=bad'):
            status, h, body = self.get('/app.js', {'Accept-Encoding': value})
            self.assertEqual((status, h.get('content-encoding'), body), (200, None, raw), value)
        self.assertEqual(self.get('/app.js', {'Accept-Encoding': 'br, *;q=0.1'})[1]['content-encoding'], 'gzip')
        for path in ('/tiny.css', '/pic.png'):   # too small / already compressed type
            self.assertNotIn('content-encoding', self.get(path, GZ)[1], path)

    def test_real_page_is_much_smaller(self):
        server.STATIC = ROOT / 'static'
        plain = packed = 0
        for f in sorted(server.STATIC.glob('*')):
            plain += len(self.get('/' + f.name, {'Accept-Encoding': 'identity'})[2])
            _, h, body = self.get('/' + f.name, GZ)
            self.assertEqual(gzip.decompress(body) if h.get('content-encoding') else body, f.read_bytes(), f.name)
            packed += len(body)
        self.assertLess(packed, plain * .4)

    def test_large_api_json_is_compressed_and_never_stored(self):
        path = '/api/datasets/btcusd-sample'
        _, plain_headers, plain = self.get(path)
        self.assertNotIn('content-encoding', plain_headers)
        status, h, body = self.get(path, GZ)
        self.assertEqual((status, h['content-encoding'], h['cache-control'], h['vary']), (200, 'gzip', 'no-store', 'Accept-Encoding'))
        self.assertEqual((h['x-content-type-options'], h['x-frame-options'], h['referrer-policy']), ('nosniff', 'DENY', 'no-referrer'))
        self.assertNotIn('etag', h)
        self.assertEqual(gzip.decompress(body), plain)
        self.assertEqual(len(json.loads(plain)['candles']), 40)

    def test_other_api_replies_are_not_compressed(self):
        # Only candle data opts in: errors, health, configuration and status stay plain whatever the client accepts.
        for path in ('/api/health', '/api/datasets', '/api/live/config', '/api/none', '/api/datasets/none'):
            _, h, body = self.get(path, GZ)
            self.assertNotIn('content-encoding', h, path)
            json.loads(body)


if __name__ == '__main__':
    unittest.main()
