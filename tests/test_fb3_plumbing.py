"""Feedback 3 plumbing: the MSS pullback policy (delta) through the desktop native session, the gateway worker, the server
configuration and the JSON contracts. Real Node processes (the same session / worker files the products run); no mocks of the engine.

  N1  a policy change opens a NEW session revision; a request under another policy is refused (STALE), never answered
  N2  a bad policy is a 422 / BAD_POLICY refusal and leaves every session alive
  N3  a crashed native engine is re-opened under the SAME policy (mirrored), result identical
  W1  the worker engine uses the policy of open / rebase; a rebase under another policy is rebuilt from candle 0
  W2  a restarted worker (EngineHost recovery) re-opens under the policy of the series
  W3  alert identity: the default policy keeps the v7.2 key, another policy is part of the key
  C1  realtime.mss_delta_min_pct / max_pct: defaults 20 / 40, strict validation
  U1  an old (v6.0) or other-policy checkpoint is refused; no gateway code restores a checkpoint silently
  S1  the schemas accept the new events / fields; the export carries the policy
Run: python -m unittest tests.test_fb3_plumbing
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'app'), str(ROOT / 'scripts')]
import build_desktop_windows as B  # noqa: E402
from engine_worker import native_session as N  # noqa: E402
from importer import normalize  # noqa: E402
from market_gateway import config as C  # noqa: E402

NODE = shutil.which('node')
OPEN = {'deltaMin': 0, 'deltaMax': 2}        # 0-200 %: every staircase pullback accepted (V7.1 Major selection)


def xau():
    f = ROOT / 'samples' / 'raw' / 'XAUUSD_M15_12h_2025-06-18_UTC.csv'
    return normalize(f.read_bytes(), f.name)['candles']


def ms(t: str) -> int:
    return int(datetime.fromisoformat(t.replace('Z', '+00:00')).timestamp() * 1000)


def last_state(rows, policy):
    """(trend, MH, ML) of the last candle, by the plain Node engine (the oracle for every other path)."""
    js = ("const E=require('./static/engine.js'),A=require('./static/advanced_engine.js');const c=JSON.parse(process.argv[1]);"
          "const b=E.analyzePrefix(c,c.length-1),a=A.analyzeAdvancedPrefix(c,c.length-1,b,JSON.parse(process.argv[2]));"
          "console.log(JSON.stringify([a.external.trend,a.external.majorHigh&&a.external.majorHigh.price,a.external.majorLow&&a.external.majorLow.price]))")
    out = subprocess.run([NODE, '-e', js, json.dumps(rows), json.dumps(policy)], cwd=ROOT, capture_output=True, text=True, encoding='utf-8', check=True)
    return json.loads(out.stdout)


def entry(payload: bytes) -> dict:
    return json.loads(payload)[0]['result']['advanced']


@unittest.skipUnless(NODE, 'node required')
class NativeSessionPolicy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = xau()
        cls.default = last_state(cls.rows, None)
        cls.open_ = last_state(cls.rows, OPEN)

    def setUp(self):
        self.eng = N.NativeEngine(N.node_command(), timeout=30).start()
        self.addCleanup(self.eng.stop)

    def call(self, **m):
        return self.eng.call(m)

    def req(self, **body):
        status, payload = N.handle_request(self.eng, {'session': 's1', 'request_id': 1, **body})
        return status, json.loads(payload)

    def test_oracle_differs_so_the_tests_mean_something(self):
        self.assertEqual(self.default, ['up', 3396.648, 3378.745])
        self.assertEqual(self.open_, ['down', 3396.648, 3373.545])

    def test_n1_policy_change_is_a_new_session_revision_and_old_policy_results_are_refused(self):
        n = len(self.rows)
        s, r = self.req(revision=1, sync={'op': 'open', 'candles': self.rows}, analyze={'index': n - 1})
        self.assertEqual(s, 200)
        self.assertEqual(r['policy'], N.DEFAULT_POLICY)
        a = r['entries'][0]['result']['advanced']
        self.assertEqual((a['external']['trend'], a['external']['majorLow']['price']), ('up', 3378.745))
        self.assertEqual(a['policy']['deltaMin'], 0.2)
        # Same session, same revision, a DIFFERENT policy and no re-open: refused, nothing computed under the old one is returned.
        s, r = self.req(revision=1, policy=OPEN, analyze={'index': n - 1})
        self.assertEqual((s, r['ok'], r['code']), (409, False, 'STALE'))
        # The page re-opens under the new policy at a higher revision.
        s, r = self.req(revision=2, policy=OPEN, sync={'op': 'open', 'candles': self.rows}, analyze={'index': n - 1})
        self.assertEqual(s, 200)
        self.assertEqual(r['revision'], 2)
        a = r['entries'][0]['result']['advanced']
        self.assertEqual((a['external']['trend'], a['external']['majorHigh']['price'], a['external']['majorLow']['price']),
                         ('down', 3396.648, 3373.545))
        self.assertEqual((a['policy']['deltaMin'], a['policy']['deltaMax']), (0, 2))
        # Back to the default: again a new revision, again the exact default result.
        s, r = self.req(revision=3, sync={'op': 'open', 'candles': self.rows}, analyze={'index': n - 1})
        self.assertEqual(r['entries'][0]['result']['advanced']['external']['majorLow']['price'], 3378.745)
        # The session must also stay on its policy through append / rebase.
        s, r = self.req(revision=4, policy=OPEN, sync={'op': 'open', 'candles': self.rows[:40]}, analyze={'index': 39})
        s, r = self.req(revision=5, policy=OPEN, sync={'op': 'append', 'base': 40, 'candles': self.rows[40:]}, analyze={'index': n - 1})
        self.assertEqual(r['entries'][0]['result']['advanced']['external']['trend'], 'down')

    def test_n1b_prefix_results_follow_the_policy_at_every_index(self):
        for policy, key in ((None, self.default), (OPEN, self.open_)):
            hdr, _ = self.call(op='open', session='p', revision=1, candles=self.rows, policy=policy)
            self.assertTrue(hdr['ok'])
            hdr, payload = self.call(op='analyze', session='p', revision=1, index=len(self.rows) - 1, policy=policy)
            self.assertEqual(entry(payload)['external']['trend'], key[0])
        hdr, payload = self.call(op='cold', candles=self.rows, end=len(self.rows) - 1, policy=OPEN)
        self.assertEqual(json.loads(payload)['advanced']['external']['trend'], 'down')

    def test_n2_bad_policy_is_refused_not_a_crash(self):
        bad = [{'deltaMin': 0.5, 'deltaMax': 0.4}, {'deltaMin': -0.1, 'deltaMax': 0.4}, {'deltaMin': 0.2, 'deltaMax': 2.01},
               {'deltaMin': 0.2, 'deltaMax': 0.2}, {'deltaMin': '0.2', 'deltaMax': 0.4}, {'deltaMin': True, 'deltaMax': 0.4},
               {'deltaMin': None, 'deltaMax': 0.4}, {'deltaMin': 0.2, 'deltaMax': float('inf')}, {'deltaMinn': 0.1}, [0.2, 0.4], 'default']
        for policy in bad:
            with self.assertRaises(ValueError, msg=repr(policy)):
                N.normalize_policy(policy)
        status, payload = N.handle_request(self.eng, {'session': 's', 'revision': 1, 'policy': {'deltaMin': 0.9, 'deltaMax': 0.1},
                                                      'sync': {'op': 'open', 'candles': self.rows[:5]}})
        self.assertEqual((status, json.loads(payload)['code']), (422, 'BAD_POLICY'))
        # Past the HTTP layer the engine refuses too (its own validation), and an existing session survives the refusal.
        self.call(op='open', session='ok', revision=1, candles=self.rows[:10])
        for policy in ({'deltaMin': 0.9, 'deltaMax': 0.1}, {'deltaMin': 'x', 'deltaMax': 1}, 7):
            hdr, _ = self.call(op='open', session='ok', revision=2, candles=self.rows[:10], policy=policy)
            self.assertEqual((hdr['ok'], hdr['code']), (False, 'BAD_POLICY'), policy)
        hdr, payload = self.call(op='analyze', session='ok', revision=1, index=9)
        self.assertTrue(hdr['ok'])                       # the refused open did not destroy the session
        self.assertIsNotNone(self.eng.pid())
        self.assertEqual(self.eng.errors, 0)

    def test_n3_engine_crash_reopens_under_the_same_policy(self):
        n = len(self.rows)
        self.call(op='open', session='c', revision=1, candles=self.rows[:40], policy=OPEN)
        self.call(op='append', session='c', revision=2, base=40, candles=self.rows[40:])
        _, before = self.call(op='analyze', session='c', revision=2, index=n - 1, view='full', policy=OPEN)
        self.assertEqual(self.eng.sessions['c']['policy'], OPEN)
        pid = self.eng.pid()
        self.eng.proc.kill()
        self.eng.proc.wait()
        hdr, after = self.call(op='analyze', session='c', revision=2, index=n - 1, view='full', policy=OPEN)
        self.assertTrue(hdr['ok'], hdr)
        self.assertNotEqual(self.eng.pid(), pid)
        self.assertEqual(json.loads(after), json.loads(before))
        self.assertEqual(json.loads(after)[0]['result']['advanced']['external']['trend'], 'down')


class StagedBridge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dest = Path(cls.tmp.name) / 'stage'
        B.stage_payload(cls.dest)
        cls.js = (cls.dest / 'static' / 'studio.js').read_text('utf-8')

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_bridge_sends_the_policy_and_reopens_on_change(self):
        js = self.js
        self.assertIn('policy:structPolicy()', js)                     # every request carries it
        self.assertIn('if(S.pol!==polKey()){S.acked=null', js)         # a changed policy => a full `open` at a higher revision
        self.assertIn('sent.pol!==polKey()', js)                       # a reply computed under an old policy is dropped
        self.assertIn('const structPolicy=', js)                       # defined in the page, outside the replaced region
        for name in ('createStream', 'ADV.', 'analyzeAdvancedPrefix'):
            self.assertNotIn(name, js)

    def test_macos_build_shares_the_same_payload_and_session(self):
        mac = (ROOT / 'scripts' / 'build_desktop_macos.py').read_text('utf-8')
        self.assertIn('stage_payload(stage)', mac)
        self.assertIn('native_source()', mac)
        self.assertIn('desktop_session.js', ' '.join(B.CORE))

    @unittest.skipUnless(NODE, 'node required')
    def test_staged_studio_parses(self):
        res = subprocess.run([NODE, '--check', str(self.dest / 'static' / 'studio.js')], capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(res.returncode, 0, res.stderr)


@unittest.skipUnless(NODE, 'node required')
class WorkerPolicy(unittest.TestCase):
    META = {'provider': 'binance', 'symbol': 'XAUUSDT', 'tf': 'M15', 'lineage': 'L1', 'lineage_override': 'L1'}

    @classmethod
    def setUpClass(cls):
        cls.cs = [{'open_ms': ms(r['time']), 'open': r['open'], 'high': r['high'], 'low': r['low'], 'close': r['close'],
                   'volume': None, 'revision': 1} for r in xau()]

    def start(self):
        p = subprocess.Popen([NODE, str(ROOT / 'engine_worker' / 'worker.js')], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             text=True, encoding='utf-8')
        self.addCleanup(lambda: (p.stdin.close(), p.wait(5)))
        self.assertEqual(json.loads(p.stdout.readline())['op'], 'ready')

        def call(m):
            p.stdin.write(json.dumps(m) + '\n')
            p.stdin.flush()
            return json.loads(p.stdout.readline())
        return call

    def test_w1_open_and_rebase_follow_the_policy_and_a_policy_change_rebuilds(self):
        call = self.start()
        r = call({'op': 'open', 'key': 'k', **self.META, 'candles': self.cs[:40]})
        self.assertEqual((r['op'], r['state']['main'], r['policy']['deltaMin']), ('opened', 'up', 0.2))
        r = call({'op': 'rebase', 'key': 'k', **self.META, 'seq': 1, 'candles': self.cs})
        self.assertEqual((r['state']['main'], r['state']['ML']), ('up', 3378.745))
        self.assertFalse(r['records'])
        # Same candles, other policy: not appended onto the old stream. Rebuilt from candle 0 under the new one.
        r = call({'op': 'rebase', 'key': 'k', **self.META, 'policy': OPEN, 'seq': 2, 'candles': self.cs})
        self.assertEqual((r['op'], r['state']['main'], r['state']['ML']), ('rebased', 'down', 3373.545))
        self.assertTrue(r['records'], 'old-policy alerts are retracted / new ones emitted, not silently kept')
        # A direct open under the policy agrees with the rebuilt one.
        r = call({'op': 'open', 'key': 'k2', **self.META, 'policy': OPEN, 'candles': self.cs})
        self.assertEqual((r['state']['main'], r['state']['ML']), ('down', 3373.545))
        # Append continues under the series' policy.
        call({'op': 'open', 'key': 'k3', **self.META, 'policy': OPEN, 'candles': self.cs[:47]})
        r = call({'op': 'append', 'key': 'k3', 'seq': 3, 'candle': self.cs[47]})
        self.assertEqual((r['op'], r['state']['main']), ('appended', 'down'))

    def test_w1b_bad_policy_is_an_error_reply_and_the_worker_lives(self):
        call = self.start()
        r = call({'op': 'open', 'key': 'k', **self.META, 'policy': {'deltaMin': 0.9, 'deltaMax': 0.1}, 'candles': self.cs[:10]})
        self.assertEqual((r['op'], r['code']), ('error', 'BAD_POLICY'))
        self.assertEqual(call({'op': 'ping'})['op'], 'pong')

    def test_w2_restarted_worker_reopens_under_the_series_policy(self):
        from engine_worker.host import EngineHost
        acks = {}
        host = EngineHost(on_ack=lambda key, msg, reply: acks.__setitem__(msg['_seq'], reply)).start()
        self.addCleanup(host.stop)
        meta = {**self.META, 'policy': C.structure_policy({'mss_delta_min_pct': 0, 'mss_delta_max_pct': 200})}
        host.submit_open('k', meta, [dict(c, index=i) for i, c in enumerate(self.cs[:47])])
        host.submit_append('k', self.cs[46 + 1], seq=1)
        self.assertTrue(host.drain(20))
        self.assertEqual(acks[1]['state']['main'], 'down')
        self.assertEqual(host.meta['k']['policy'], OPEN)
        host.proc.kill()
        host.proc.wait()
        host.submit_correct('k', 47, dict(self.cs[47], revision=2, close=self.cs[47]['close']), seq=2)   # forces a worker round trip
        self.assertTrue(host.drain(30))
        self.assertGreaterEqual(host.restarts, 1)
        self.assertEqual(acks[2]['state']['main'], 'down', 'the recovered worker computed under the same policy')
        self.assertEqual(acks[2]['state']['ML'], 3373.545)

    def test_w3_alert_identity_includes_a_non_default_policy_only(self):
        X = ROOT / 'scripts' / 'notify' / 'extract_signals.js'
        js = (f"const X=require({json.dumps(str(X))});console.log(JSON.stringify([X.policyTag(),X.policyTag({{deltaMin:.2,deltaMax:.4}}),"
              "X.policyTag({deltaMin:0,deltaMax:2}),X.policyTag({deltaMin:.125,deltaMax:.4})]))")
        tags = json.loads(subprocess.run([NODE, '-e', js], capture_output=True, text=True, encoding='utf-8', check=True).stdout)
        self.assertEqual(tags, ['', '', '+d0-200', '+d12.5-40'])

        call = self.start()
        keys = {}
        for name, pol in (('default', None), ('open', OPEN)):
            call({'op': 'open', 'key': name, **self.META, **({'policy': pol} if pol else {}), 'candles': self.cs[:30]})
            r = call({'op': 'rebase', 'key': name, **self.META, **({'policy': pol} if pol else {}), 'seq': 1, 'candles': self.cs})
            r2 = call({'op': 'open', 'key': name + '2', **self.META, **({'policy': pol} if pol else {}), 'candles': self.cs[:30]})
            keys[name] = r['records']
        self.assertTrue(all(k['dedupe_key'].endswith('|v7.2+d0-200') for k in keys['open']))
        self.assertTrue(all(k['dedupe_key'].endswith('|v7.2') for k in keys['default']))


class ServerConfig(unittest.TestCase):
    def test_c1_defaults_and_validation(self):
        self.assertEqual((C.DEFAULTS['realtime']['mss_delta_min_pct'], C.DEFAULTS['realtime']['mss_delta_max_pct']), (20, 40))
        self.assertEqual(C.structure_policy(C.DEFAULTS['realtime']), N.DEFAULT_POLICY)
        self.assertEqual(C.structure_policy({'mss_delta_min_pct': 12.5, 'mss_delta_max_pct': 80}), {'deltaMin': 0.125, 'deltaMax': 0.8})
        self.assertEqual(C.structure_policy({'mss_delta_min_pct': 0, 'mss_delta_max_pct': 200}), OPEN)
        for lo, hi in ((40, 20), (20, 20), (-1, 40), (0, 201), ('20', 40), (True, 40), (None, 40), (20, float('nan')), (float('inf'), 300)):
            with self.assertRaises(ValueError, msg=repr((lo, hi))):
                C.structure_policy({'mss_delta_min_pct': lo, 'mss_delta_max_pct': hi})
        for lo, hi in ((40, 20), (0, 201)):                                   # config.load rejects it at startup, loudly
            with tempfile.TemporaryDirectory() as d:
                f = Path(d) / 'c.json'
                f.write_text(json.dumps({'realtime': {'mss_delta_min_pct': lo, 'mss_delta_max_pct': hi}}))
                with self.assertRaises(ValueError):
                    C.load(f, env={})
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / 'c.json'
            f.write_text(json.dumps({'realtime': {'mss_delta_min_pct': 10, 'mss_delta_max_pct': 60}}))
            cfg = C.load(f, env={})
            self.assertEqual(C.structure_policy(cfg['realtime']), {'deltaMin': 0.1, 'deltaMax': 0.6})
        ex = json.loads((ROOT / 'msas.config.example.json').read_text('utf-8'))
        self.assertEqual((ex['realtime']['mss_delta_min_pct'], ex['realtime']['mss_delta_max_pct']), (20, 40))

    def test_c2_series_engine_meta_carries_the_policy(self):
        text = (ROOT / 'market_gateway' / 'manager.py').read_text('utf-8')
        self.assertIn("'policy': C.structure_policy(self.mgr.rt)", text)
        for call in re.findall(r'submit_(?:open|rebase)\(self\.id, (self\.engine_meta\(\)|[^,)]+)', text):
            self.assertEqual(call, 'self.engine_meta()')                      # every open / rebase goes through engine_meta


@unittest.skipUnless(NODE, 'node required')
class CheckpointsAndContracts(unittest.TestCase):
    def test_u1_old_version_and_other_policy_checkpoints_are_refused(self):
        js = r"""
const E=require('./static/engine.js'),A=require('./static/advanced_engine.js');
const c=JSON.parse(process.argv[1]).slice(0,30);
const s=A.createStream({deltaMin:0,deltaMax:2});for(const x of c)s.append(structuredClone(x));
const snap=JSON.parse(JSON.stringify(s.snapshot()));
const t=(f)=>{try{f();return 'ok'}catch(e){return e.message}};
console.log(JSON.stringify({
 same:t(()=>A.restoreStream(JSON.parse(JSON.stringify(snap)),c,{deltaMin:0,deltaMax:2})),
 other:t(()=>A.restoreStream(JSON.parse(JSON.stringify(snap)),c,{deltaMin:.2,deltaMax:.4})),
 old:t(()=>A.restoreStream({...JSON.parse(JSON.stringify(snap)),engineVersion:'v6.0'},c,undefined)),
 version:A.ENGINE_VERSION}));"""
        out = json.loads(subprocess.run([NODE, '-e', js, json.dumps(xau())], cwd=ROOT, capture_output=True, text=True, encoding='utf-8', check=True).stdout)
        self.assertEqual(out['same'], 'ok')
        self.assertIn('structure policy changed', out['other'])
        self.assertIn('engine version v6.0', out['old'])
        # Nothing in the gateway restores a stored engine checkpoint (it is rebuilt from the stored candles at every start).
        for f in list((ROOT / 'market_gateway').rglob('*.py')) + list((ROOT / 'engine_worker').glob('*.*')) + list((ROOT / 'app').glob('*.py')):
            if f.suffix in ('.py', '.js') and 'sqlite_store' not in f.name:
                self.assertNotIn('restoreStream', f.read_text('utf-8'), f.name)
                self.assertNotIn('Checkpoints(', f.read_text('utf-8'), f.name)

    def test_s1_events_and_state_fit_the_schemas_and_the_export_carries_the_policy(self):
        ev_schema = json.loads((ROOT / 'schemas' / 'advanced_event.schema.json').read_text('utf-8'))
        st_schema = json.loads((ROOT / 'schemas' / 'advanced_state.schema.json').read_text('utf-8'))
        js = (f"const E=require('./static/engine.js'),A=require('./static/advanced_engine.js');const c=JSON.parse(process.argv[1]);"
              "const out=[];for(const p of [undefined,{deltaMin:0,deltaMax:2},{deltaMin:.05,deltaMax:.1}]){const b=E.analyzePrefix(c,c.length-1),a=A.analyzeAdvancedPrefix(c,c.length-1,b,p);"
              "const {_state,...r}=a;out.push(JSON.parse(JSON.stringify(r)));}console.log(JSON.stringify(out))")
        states = json.loads(subprocess.run([NODE, '-e', js, json.dumps(xau())], cwd=ROOT, capture_output=True, text=True, encoding='utf-8', check=True).stdout)
        kinds = set(ev_schema['properties']['kind']['enum'])
        props = set(ev_schema['properties'])
        for st in states:
            for k in st_schema['required']:
                self.assertIn(k, st)
            for ev in st['events']:
                self.assertLessEqual(set(ev), props, ev['kind'])
                self.assertIn(ev['kind'], kinds)
                self.assertRegex(ev['source'], ev_schema['properties']['source']['pattern'])
                self.assertTrue(set(ev_schema['required']) <= set(ev))
            pb = st['external']['pullback']
            if pb:
                self.assertTrue(set(st_schema['properties']['external']['properties']['pullback']['required']) <= set(pb))
                self.assertIn(pb['verdict'], st_schema['properties']['external']['properties']['pullback']['properties']['verdict']['enum'])
            if st['mss'].get('pending'):
                self.assertTrue(set(st_schema['properties']['mss']['properties']['pending']['required']) <= set(st['mss']['pending']))
        self.assertTrue(any(s['external']['pullback'] for s in states))
        # the export script: policy arguments, defaults, refusal of a bad pair
        norm = ROOT / 'samples' / 'normalized' / 'XAUUSD_M15_12h_2025-06-18_UTC.json'
        with tempfile.TemporaryDirectory() as d:
            for args, want in (([], (0.2, 0.4)), (['0', '200'], (0, 2)), (['12.5', '80'], (0.125, 0.8))):
                out = Path(d) / 'o.json'
                subprocess.run([NODE, 'scripts/export_structure.js', str(norm), str(out), *args], cwd=ROOT, check=True, capture_output=True)
                doc = json.loads(out.read_text('utf-8'))
                self.assertEqual((doc['structure_policy']['deltaMin'], doc['structure_policy']['deltaMax']), want)
                self.assertIn('pullback', doc)
                self.assertIn('pending', doc['mss'])
            bad = subprocess.run([NODE, 'scripts/export_structure.js', str(norm), str(Path(d) / 'b.json'), '60', '20'], cwd=ROOT, capture_output=True)
            self.assertNotEqual(bad.returncode, 0)


if __name__ == '__main__':
    unittest.main()
