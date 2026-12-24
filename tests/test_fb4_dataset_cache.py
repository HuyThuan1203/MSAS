"""Feedback 4, D3: a dataset is normalised once per content, never served stale, and gone after delete."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests'), str(ROOT / 'app'), str(ROOT)]
import server  # noqa: E402

ROWS = 'Timestamp,Open,High,Low,Close,Volume\n' + ''.join(f'2026-01-02 {h:02d}:00:00,10,15,9,1{h % 5},7\n' for h in range(24))


class DatasetCache(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(server, 'DATA', Path(self.tmp.name))
        p.start()
        self.addCleanup(p.stop)
        server._DATASET_CACHE.clear()
        self.http = server.Server(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.base = f'http://127.0.0.1:{self.http.server_port}'
        self.ident = self.call('/api/import?filename=a.csv', ROWS.encode())['dataset']['id']

    def call(self, path, data=None, method=None, raw=False, headers=()):
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=dict(headers))
        with urllib.request.urlopen(req, timeout=20) as r:
            body = r.read()
            return (body, r.headers) if raw else json.loads(body)

    def test_reopening_reads_the_file_again_only_when_its_content_changed(self):
        path = '/api/datasets/' + self.ident
        with mock.patch.object(server, 'normalize', wraps=server.normalize) as work:
            first = self.call(path)
            self.assertEqual(self.call(path), first)
            self.assertEqual(work.call_count, 1)
            # same length and same modification time, other bytes: must not be served from memory
            file = next(Path(self.tmp.name).glob('*.csv'))
            before = file.stat()
            file.write_bytes(file.read_bytes().replace(b',9,10,7', b',8,10,7'))
            os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns))
            self.assertEqual(file.stat().st_size, before.st_size)
            self.assertEqual(self.call(path)['candles'][0]['low'], 8)
            self.assertEqual(work.call_count, 2)

    def test_plain_and_gzip_carry_the_same_answer_and_the_memory_is_bounded(self):
        import gzip
        path = '/api/datasets/' + self.ident
        plain, h1 = self.call(path, raw=True)
        packed, h2 = self.call(path, raw=True, headers={'Accept-Encoding': 'gzip'})
        self.assertEqual((h1.get('Content-Encoding'), h2.get('Content-Encoding')), (None, 'gzip'))
        self.assertEqual(gzip.decompress(packed), plain)
        for k in range(server.DATASET_CACHE_MAX + 3):
            ident = self.call(f'/api/import?filename=b{k}.csv', ROWS.encode())['dataset']['id']
            self.assertEqual(self.call('/api/datasets/' + ident)['dataset']['id'], ident)   # equal content, own identity
        self.assertEqual(len(server._DATASET_CACHE), server.DATASET_CACHE_MAX)

    def test_deleted_data_is_gone(self):
        path = '/api/datasets/' + self.ident
        self.call(path)
        self.call(path, method='DELETE')
        self.assertEqual(len(server._DATASET_CACHE), 0)
        with self.assertRaises(urllib.error.HTTPError) as err:
            self.call(path)
        self.assertEqual(err.exception.code, 404)
        err.exception.close()

    def test_a_dataset_deleted_while_it_is_being_read_is_not_kept(self):
        path, real = '/api/datasets/' + self.ident, server.normalize

        def slow(*args, **kw):
            self.call(path, method='DELETE')            # another tab deletes it during the first read
            return real(*args, **kw)
        with mock.patch.object(server, 'normalize', slow):
            self.assertEqual(self.call(path)['dataset']['id'], self.ident)
        self.assertEqual(len(server._DATASET_CACHE), 0, 'deleted data came back into memory')


if __name__ == '__main__':
    unittest.main()
