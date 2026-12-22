"""G5 I16: persistent desktop engine session (engine_worker/desktop_session.js + native_session.py) and the
asynchronous page bridge staged by scripts/build_desktop_windows.py.

The QuickJS-NG build of the same session file is checked by the builder (parity()) with
tests/test_v71_desktop_parity.js --engine msas_engine.exe; here the session runs under Node."""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'app'), str(ROOT / 'scripts')]
import build_desktop_windows as B  # noqa: E402
from engine_worker import native_session as N  # noqa: E402

NODE = shutil.which('node')


def rows(n=40, seed=3):
    import random
    rng, out, p = random.Random(seed), [], 100.0
    for j in range(n):
        o, c = p, round(p + rng.uniform(-4, 4), 2)
        out.append({'index': j, 'time': '2026-11-25T%02d:%02d:00Z' % (j // 4, (j % 4) * 15), 'open': o, 'close': c,
                    'high': round(max(o, c) + rng.random() * 2, 2), 'low': round(min(o, c) - rng.random() * 2, 2),
                    'volume': None})
        p = c
    return out


@unittest.skipUnless(NODE, 'node required (qa_gate --require-node fails without it)')
class ParityTest(unittest.TestCase):
    def test_session_equals_cold_at_every_prefix(self):
        res = subprocess.run([NODE, str(ROOT / 'tests' / 'test_v71_desktop_parity.js'), '--quick'], cwd=ROOT,
                             capture_output=True, text=True, encoding='utf-8', timeout=300)
        self.assertEqual(res.returncode, 0, res.stdout[-2000:] + res.stderr[-2000:])
        report = json.loads(res.stdout.split('desktop session parity ', 1)[1])
        self.assertGreaterEqual(report['datasets'], 4)
        self.assertGreater(report['corrected'], 0)
        self.assertGreater(report['live'], 0)


@unittest.skipUnless(NODE, 'node required')
class SupervisorTest(unittest.TestCase):
    def setUp(self):
        self.eng = N.NativeEngine(N.node_command(), timeout=20).start()

    def tearDown(self):
        self.eng.stop()

    def call(self, **msg):
        return self.eng.call(msg)

    def test_crash_restart_replays_acknowledged_candles(self):
        r = rows()
        self.assertTrue(self.call(op='open', session='a', revision=1, candles=r[:30])[0]['ok'])
        self.assertTrue(self.call(op='append', session='a', revision=2, base=30, candles=r[30:])[0]['ok'])
        before = json.loads(self.call(op='analyze', session='a', revision=2, index=39, view='full')[1])
        pid = self.eng.pid()
        self.eng.proc.kill()
        self.eng.proc.wait()
        hdr, payload = self.call(op='analyze', session='a', revision=2, index=39, view='full')
        self.assertTrue(hdr['ok'], hdr)
        self.assertEqual(json.loads(payload), before)          # same candles, same revision after the restart
        self.assertNotEqual(self.eng.pid(), pid)
        self.assertEqual(self.eng.restarts, 1)
        self.assertEqual(self.eng.sessions['a']['revision'], 2)
        self.assertEqual(len(self.eng.sessions['a']['candles']), 40)

    def test_refusals_are_explicit(self):
        r = rows(10)
        self.call(op='open', session='b', revision=5, candles=r)
        self.assertEqual(self.call(op='analyze', session='b', revision=4, index=0)[0]['code'], 'STALE')
        self.assertEqual(self.call(op='append', session='b', revision=6, base=3, candles=r[:1])[0]['code'], 'NOT_NEXT')
        self.assertEqual(self.call(op='append', session='b', revision=5, base=10, candles=r[:1])[0]['code'], 'STALE')
        self.assertEqual(self.call(op='analyze', session='zz', revision=1, index=0)[0]['code'], 'NOT_OPEN')
        bad = dict(r[0], high=None)
        self.assertEqual(self.call(op='append', session='b', revision=6, base=10, candles=[bad])[0]['code'], 'BAD_CANDLE')
        self.assertEqual(self.eng.sessions['b']['revision'], 5)   # refused mutations are not mirrored

    def test_presentation_requests_coalesce_mutations_never(self):
        r = rows(200)
        self.call(op='open', session='c', revision=1, candles=r)
        gate, running = threading.Event(), threading.Event()
        real = self.eng._exchange

        def slow(msg):                      # hold the dispatcher on the first job so the queue fills
            running.set()
            gate.wait(30)
            return real(msg)
        self.eng._exchange = slow
        out = {}
        jobs = [('a1', dict(op='analyze', session='c', revision=1, index=150)),
                ('m1', dict(op='append', session='c', revision=2, base=200, candles=r[:1])),
                ('a2', dict(op='analyze', session='c', revision=2, index=10)),
                ('a3', dict(op='analyze', session='c', revision=2, index=20))]
        threads = []
        for (name, msg), depth in zip(jobs, (1, 2, 3, 3)):   # a3 replaces the queued a2: the depth stays 3
            t = threading.Thread(target=lambda n=name, m=msg: out.__setitem__(n, self.eng.call(m)[0]))
            t.start()
            threads.append(t)
            if name == 'a1':                 # queued is not enough: a1 must be RUNNING, else a2 may rightly supersede it
                self.assertTrue(running.wait(10))
            for _ in range(2000):            # deterministic order: wait until this job is queued
                if len(self.eng.queue) == depth and (name != 'a3' or self.eng.superseded == 1):
                    break
                threading.Event().wait(0.002)
        gate.set()
        for t in threads:
            t.join(20)
        self.eng._exchange = real
        self.assertTrue(out['a1']['ok'])                     # running when the others arrived: never coalesced
        self.assertTrue(out['m1']['ok'])                     # a mutation is never dropped
        self.assertEqual(out['a2']['code'], 'SUPERSEDED')    # replaced by the newer presentation request
        self.assertTrue(out['a3']['ok'])
        self.assertEqual(self.eng.superseded, 1)
        self.assertEqual(len(self.eng.sessions['c']['candles']), 201)

    def test_bounded_queue_answers_busy(self):
        self.eng.max_queue = 0
        self.assertEqual(self.call(op='ping')[0]['code'], 'BUSY')
        self.assertEqual(self.eng.busy, 1)

    def test_http_body_validation(self):
        status, _ = N.handle_request(self.eng, {'session': 's', 'revision': 1,
                                                'sync': {'op': 'open', 'candles': [{'open': 1, 'high': float('nan'), 'low': 0, 'close': 1}]}})
        self.assertEqual(status, 422)
        status, _ = N.handle_request(self.eng, {'session': '', 'revision': 1})
        self.assertEqual(status, 422)
        status, body = N.handle_request(self.eng, {'session': 's', 'revision': 1, 'request_id': 7,
                                                   'sync': {'op': 'open', 'candles': rows(5)}, 'analyze': {'index': 4}})
        reply = json.loads(body)
        self.assertEqual((status, reply['ok'], reply['request_id'], reply['entries'][0]['index']), (200, True, 7, 4))
        self.assertNotIn('_state', reply['entries'][0]['result']['advanced'])   # ui view
        self.assertNotIn('candles', reply['entries'][0]['result'])              # the page re-attaches its own


class StagedBridgeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dest = Path(cls.tmp.name) / 'stage'
        B.stage_payload(cls.dest)
        cls.js = (cls.dest / 'static' / 'studio.js').read_text('utf-8')

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_page_makes_no_blocking_request_and_never_sees_core_js(self):
        self.assertNotIn('XMLHttpRequest', self.js)
        self.assertIn("fetch('/api/desktop/analyze'", self.js)
        for name in ('createStream', 'analyzePrefix', 'ADV.', 'MarketStructureEngine'):
            self.assertNotIn(name, self.js)
        self.assertFalse(any(p.name in ('engine.js', 'advanced_engine.js', 'desktop_session.js', 'worker.js')
                             for p in self.dest.rglob('*')))
        self.assertEqual((self.dest / 'VERSION').read_text('utf-8').strip(), (ROOT / 'VERSION').read_text('utf-8').strip())

    def test_bridge_uses_only_existing_studio_identifiers(self):
        studio = (ROOT / 'static' / 'studio.js').read_text('utf-8')
        for name in ('candles', 'cache', 'current', 'analysis', 'liveMode', 'playing', 'datasetId', 'datasetDetails',
                     'transition'):
            self.assertRegex(studio, r'\blet\b[^;\n]*\b' + name + r'\b', name)
        for fn in ('updateTop', 'updateFeed', 'schedule', 'setError', 'stop'):
            self.assertIn('function ' + fn + '(', studio)

    @unittest.skipUnless(NODE, 'node required')
    def test_staged_studio_parses(self):
        res = subprocess.run([NODE, '--check', str(self.dest / 'static' / 'studio.js')], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_native_build_is_the_session_and_ships_no_raw_core(self):
        src = B.native_source()
        for f in B.CORE:
            self.assertIn((ROOT / f).read_text('utf-8'), src)
        self.assertIn('MSASNativeSession.processLine', B.SESSION_TAIL)
        self.assertIn("import * as std from 'qjs:std'", B.SESSION_TAIL)
        text = (ROOT / 'scripts' / 'build_desktop_windows.py').read_text('utf-8')
        for needle in ('market_gateway"/"db"/"migrations', '"VERSION"', 'STAGE/"static"', '"--collect-submodules","engine_worker"',
                       '"desktop_session.js","worker.js"', '"self-test","live-test"'):
            self.assertIn(needle, text)
        self.assertIsNone(re.search(r'--add-data[^\n]*engine_worker', text))   # session JS is compiled, never shipped


if __name__ == '__main__':
    unittest.main()
