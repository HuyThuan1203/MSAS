"""G8 I26: plugin isolation. Slow / crashed / queue-full / infinite-loop / raising / many plugins, critical vs
replaceable delivery, durable replay from the event log, and the process isolation mode (real kill timeout,
bounded IPC, no environment, deterrent audit hook). Offline; children are real `python -I` processes.

Nothing here claims a sandbox: `sandboxed` stays False and in-process plugins are only contained, not stopped."""
from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT)]
from plugins import PluginError, PluginHost, Registry, validate_manifest  # noqa: E402
from plugins.runtime import CRITICAL, REPLACEABLE  # noqa: E402

FX = ROOT / 'tests'
BASE = {'id': 'demo_plugin', 'version': '1.0.0', 'contract_version': 'msas.live/7.0', 'category': 'storage_export',
        'capabilities': [], 'permissions': {'network': {'hosts': []}, 'filesystem': {'scope': 'plugin_data'}, 'secrets': []},
        'budget': {'max_queue': 10, 'max_ms_per_call': 100, 'max_calls_per_sec': 10000}, 'license': 'MIT',
        'entrypoint': 'v71fx.multi:create', 'tests': ['t'], 'rollback': 'remove from enabled', 'isolation': 'process',
        'subscribes': ['signal', 'candle.closed', 'candle.corrected', 'candle.partial', 'feed.status']}


def man(pid='demo_plugin', **kw):
    m = copy.deepcopy(BASE)
    m.update(id=pid, **kw)
    return m


def proc_host(manifests, tmp, **kw):
    reg = Registry().discover()
    for m in manifests:
        reg.manifests[m['id']] = m
    return PluginHost(reg, enabled=[f"{m['id']}@{m['version']}" for m in manifests], data_dir=tmp, log=lambda s: None,
                      child_sys_path=[str(FX)], entry_prefixes=('v71fx.',), **kw)


class InprocFx:
    def __init__(self, fn):
        self.fn = fn

    def handle(self, kind, payload):
        return self.fn(kind, payload)


def inproc_host(handlers, budget=None, **kw):
    reg = Registry().discover()
    ids = []
    for pid, fn in handlers.items():
        m = man(pid, isolation='inprocess', entrypoint=f'plugins.builtin.{pid}.plugin:create')
        m['permissions']['filesystem']['scope'] = 'none'
        m['budget'] = {**m['budget'], **(budget or {})}
        reg.manifests[pid] = m
        ids.append(pid + '@1.0.0')
    reg.load = lambda man_: (lambda ctx: InprocFx(handlers[man_['id']]))
    return PluginHost(reg, enabled=ids, log=lambda s: None, **kw)


def wait_for(cond, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


class Tmp(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)

    def results(self, pid='demo_plugin'):
        f = self.tmp / pid / 'res.jsonl'
        return [json.loads(x) for x in f.read_text('utf-8').splitlines()] if f.exists() else []


class TestManifestIsolation(unittest.TestCase):
    def test_process_mode_rejects_secrets_and_network(self):
        ok = man(entrypoint='plugins.builtin.demo_plugin.plugin:create')
        self.assertEqual(validate_manifest(ok), [])
        bad = man(entrypoint=ok['entrypoint'])
        bad['permissions']['secrets'] = ['WEBHOOK_TOKEN']
        self.assertTrue(any('secrets' in e for e in validate_manifest(bad)))
        bad = man(entrypoint=ok['entrypoint'])
        bad['permissions']['network']['hosts'] = ['hooks.example.invalid']
        self.assertTrue(any('network' in e for e in validate_manifest(bad)))
        self.assertTrue(any('isolation' in e for e in validate_manifest(man(isolation='thread', entrypoint=ok['entrypoint']))))

    def test_bundled_plugins_are_inprocess_and_disabled(self):
        reg = Registry().discover()
        for m in reg.manifests.values():
            self.assertEqual(m.get('isolation', 'inprocess'), 'inprocess', m['id'])
        self.assertTrue(all(not x['enabled'] for x in reg.listing()))

    def test_untrusted_entrypoint_refused_in_process_mode(self):
        h = None
        try:
            reg = Registry().discover()
            m = man(entrypoint='evil.module:create')
            reg.manifests[m['id']] = m
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
                h = PluginHost(reg, enabled=['demo_plugin@1.0.0'], data_dir=t, log=lambda s: None)
                self.assertIn('demo_plugin', h.refused)
                self.assertEqual(h.slots, {})
        finally:
            if h:
                h.stop()

    def test_critical_and_replaceable_are_disjoint(self):
        self.assertFalse(CRITICAL & REPLACEABLE)
        self.assertEqual(CRITICAL, {'signal', 'candle.closed', 'candle.corrected'})


class TestInProcessFaults(unittest.TestCase):
    def test_infinite_loop_inprocess_cannot_be_killed_but_never_blocks_the_producer(self):
        stop = threading.Event()

        def loop(kind, payload):
            while not stop.is_set():       # an in-process plugin cannot be pre-empted: documented limit
                time.sleep(0.001)
        h = inproc_host({'looper': loop}, budget={'max_queue': 5, 'max_ms_per_call': 20})
        try:
            t0 = time.perf_counter()
            for i in range(200):
                h.dispatch('candle.closed', {'i': i, 'cursor': i + 1})
            self.assertLess(time.perf_counter() - t0, 1.0)          # the producer never waited for the plugin
            hl = h.health()[0]
            self.assertGreater(hl['dropped_critical'], 100)
            self.assertEqual((hl['delivery'], hl['sandboxed'], hl['isolation']), ('lossy', False, 'inprocess'))
            self.assertIsNotNone(hl['critical_gap']['replay_from_cursor'])
            h.slots['looper'].max_s = 0.001                          # a stall is reported (threshold >= 1 s)
            h.slots['looper'].call_started = time.perf_counter() - 2
            self.assertEqual(h.health()[0]['state'], 'stalled')
        finally:
            stop.set()
            h.stop()

    def test_raise_on_every_event_opens_breaker_and_isolates_siblings(self):
        got = []

        def bad(kind, payload):
            raise RuntimeError('boom')
        h = inproc_host({'raiser': bad, 'good': lambda k, p: got.append(p['i'])}, budget={'max_queue': 100}, breaker_failures=3)
        try:
            for i in range(30):
                h.dispatch('signal', {'i': i})
            h.flush()
            by = {x['id']: x for x in h.health()}
            self.assertEqual(by['good']['processed'], 30)
            self.assertEqual(by['good']['state'], 'ok')
            self.assertGreaterEqual(by['raiser']['breaker_opens'], 1)
            self.assertEqual(by['raiser']['delivery'], 'lossy')
            self.assertEqual(sorted(got), list(range(30)))
        finally:
            h.stop()

    def test_many_plugins_one_stuck_others_complete(self):
        gate = threading.Event()
        counts = {f'p{i:02d}': [] for i in range(1, 13)}
        handlers = {k: (lambda kk: (lambda kind, payload: counts[kk].append(payload['i'])))(k) for k in counts}
        handlers['stuck'] = lambda kind, payload: gate.wait(5)
        h = inproc_host(handlers, budget={'max_queue': 50, 'max_ms_per_call': 3000})
        try:
            t0 = time.perf_counter()
            for i in range(40):
                h.dispatch('candle.closed', {'i': i, 'cursor': i + 1})
            self.assertLess(time.perf_counter() - t0, 0.5)
            self.assertTrue(wait_for(lambda: all(len(v) == 40 for v in counts.values())))
            self.assertEqual({x['id']: x['state'] for x in h.health()}['stuck'], 'ok')
        finally:
            gate.set()
            h.stop()

    def test_replaceable_drop_is_not_degraded_but_critical_drop_is_labelled_lossy(self):
        gate = threading.Event()
        h = inproc_host({'slow': lambda k, p: gate.wait(3)}, budget={'max_queue': 2})
        try:
            h.dispatch('candle.closed', {'n': 0, 'cursor': 1})
            time.sleep(0.1)
            for i in range(6):
                h.dispatch('candle.partial', {'i': i})
            hl = h.health()[0]
            self.assertEqual((hl['state'], hl['delivery'], hl['critical_gap']), ('ok', 'best_effort', None))
            for i in range(2, 8):
                h.dispatch('candle.closed', {'n': i, 'cursor': i + 1})
            h.dispatch('signal', {'key': 'k'})
            hl = h.health()[0]
            self.assertEqual((hl['state'], hl['delivery']), ('degraded', 'lossy'))
            self.assertGreaterEqual(hl['critical_gap']['unreplayable'], 1)       # a dropped signal cannot be replayed here
            self.assertGreaterEqual(hl['critical_gap']['replay_from_cursor'], 1)
        finally:
            gate.set()
            h.stop()


class FakeLog:
    def __init__(self, rows):
        self.rows = rows

    def read_after(self, cursor, series_key=None, limit=1000):
        return [r for r in self.rows if r['cursor'] > cursor][:limit]


class TestReplay(unittest.TestCase):
    def test_replay_from_durable_log_closes_the_gap(self):
        got, gate = [], threading.Event()

        def fn(kind, payload):
            gate.wait(3)
            got.append(payload['event_id'])
        h = inproc_host({'exp': fn}, budget={'max_queue': 3})
        try:
            rows = [{'cursor': i, 'event_id': f'e{i}', 'series_key': 's', 'type': 'candle.closed',
                     'payload': {'event_id': f'e{i}', 'cursor': i, 'type': 'candle.closed'}, 'created_ms': 0} for i in range(1, 9)]
            for r in rows:
                h.dispatch('candle.closed', r['payload'])
            hl = h.health()[0]
            self.assertEqual(hl['state'], 'degraded')
            gap = hl['critical_gap']['replay_from_cursor']
            self.assertGreaterEqual(gap, 1)
            self.assertEqual(h.replay_missed('exp', FakeLog(rows))['complete'], False)     # still stuck: queue full, gap kept
            self.assertEqual(h.health()[0]['state'], 'degraded')
            gate.set()
            self.assertTrue(h.flush())
            for _ in range(20):                                                            # bounded: one queue-full at a time
                rep = h.replay_missed('exp', FakeLog(rows))
                h.flush()
                if rep['complete']:
                    break
            self.assertTrue(rep['complete'], rep)
            self.assertEqual(h.health()[0]['state'], 'ok')
            self.assertEqual(set(got), {f'e{i}' for i in range(1, 9)})                     # nothing missing (at-least-once)
        finally:
            gate.set()
            h.stop()

    def test_replay_uses_the_real_event_log(self):
        from market_gateway.db import open_db
        from market_gateway.db.sqlite_store import EventLog
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
            db = open_db(Path(t) / 'e.sqlite3')
            try:
                log = EventLog(db)
                evs = [{'event_id': f'x{i}', 'series_key': 's', 'type': 'candle.closed',
                        'payload': {'event_id': f'x{i}', 'type': 'candle.closed', 'n': i}} for i in range(5)]
                cursors = log.append(evs)
                got = []
                h = inproc_host({'exp': lambda k, p: got.append((p['event_id'], p['cursor']))})
                try:
                    h.slots['exp'].gap_from_cursor = cursors[0] - 1
                    h.slots['exp'].degraded = True
                    rep = h.replay_missed('exp', log)
                    self.assertTrue(rep['complete'], rep)
                    h.flush()
                    self.assertEqual([g[0] for g in got], [f'x{i}' for i in range(5)])
                    self.assertEqual([g[1] for g in got], cursors)
                finally:
                    h.stop()
            finally:
                db.close()


@unittest.skipIf(getattr(sys, 'frozen', False), 'process isolation is not available in a frozen build')
class TestProcessMode(Tmp):
    def host(self, **kw):
        h = proc_host([man(**kw.pop('m', {}))], self.tmp, **kw)
        self.addCleanup(h.stop)
        return h

    def hl(self, h):
        return h.health()[0]

    def test_ok_roundtrip_and_health_labels(self):
        h = self.host(m={'budget': {'max_queue': 10, 'max_ms_per_call': 3000, 'max_calls_per_sec': 1000}})
        for i in range(5):
            h.dispatch('candle.closed', {'n': i})
        self.assertTrue(h.flush(30))
        self.assertEqual([r['n'] for r in self.results()], list(range(5)))
        hl = self.hl(h)
        self.assertEqual((hl['isolation'], hl['sandboxed'], hl['processed'], hl['failures']), ('process', False, 5, 0))
        self.assertEqual(hl['process']['starts'], 1)
        self.assertTrue(hl['process']['limits'] or hl['process']['limit_error'])        # honest: limits listed or error shown

    def test_infinite_loop_is_killed_at_the_call_timeout_and_the_next_call_works(self):
        h = self.host()
        h.dispatch('signal', {'n': 0})
        self.assertTrue(h.flush(30))                                    # warm: child started
        t0 = time.perf_counter()
        h.dispatch('signal', {'mode': 'hang'})
        self.assertTrue(h.flush(30))
        took = time.perf_counter() - t0
        self.assertLess(took, 3.0, took)                                # 0.1 s budget + 0.25 s slack, not forever
        hl = self.hl(h)
        self.assertEqual((hl['failures'], hl['last_error']), (1, 'TimeoutError'))
        self.assertGreaterEqual(hl['process']['kills'], 1)
        h.dispatch('signal', {'n': 1})                                  # a fresh child serves the next event
        self.assertTrue(h.flush(30))
        self.assertEqual([r['n'] for r in self.results()], [0, 1])
        self.assertEqual(self.hl(h)['process']['starts'], 2)

    def test_slow_plugin_times_out_and_does_not_block_the_producer(self):
        h = self.host(m={'budget': {'max_queue': 5, 'max_ms_per_call': 100, 'max_calls_per_sec': 1000}})
        h.dispatch('signal', {'n': 0})
        h.flush(30)
        t0 = time.perf_counter()
        for i in range(100):
            h.dispatch('signal', {'mode': 'sleep', 's': 5})
        self.assertLess(time.perf_counter() - t0, 0.5)
        self.assertTrue(h.flush(60))
        hl = self.hl(h)
        self.assertGreaterEqual(hl['failures'], 1)
        self.assertGreater(hl['dropped_critical'], 0)                   # queue bound and breaker: explicit, labelled loss
        self.assertEqual(hl['delivery'], 'lossy')

    def test_crash_is_isolated_and_restarted(self):
        h = self.host(breaker_failures=50)
        h.dispatch('signal', {'n': 0})
        h.dispatch('signal', {'mode': 'crash'})
        h.dispatch('signal', {'n': 1})
        self.assertTrue(h.flush(60))
        self.assertEqual([r['n'] for r in self.results()], [0, 1])
        hl = self.hl(h)
        self.assertEqual(hl['failures'], 1)
        self.assertEqual(hl['process']['starts'], 2)

    def test_raise_on_every_event_opens_breaker(self):
        h = self.host(breaker_failures=3)
        for _ in range(10):
            h.dispatch('signal', {'mode': 'raise'})
        self.assertTrue(h.flush(60))
        hl = self.hl(h)
        self.assertGreaterEqual(hl['breaker_opens'], 1)
        self.assertEqual(hl['process']['starts'], 1, hl)                # a plugin exception does not restart the child

    def test_child_has_no_inherited_environment_or_secrets(self):
        os.environ['MSAS_G8_FAKE_SECRET'] = 'not-a-real-secret'
        self.addCleanup(os.environ.pop, 'MSAS_G8_FAKE_SECRET', None)
        h = self.host(m={'budget': {'max_queue': 10, 'max_ms_per_call': 3000, 'max_calls_per_sec': 1000}})
        h.dispatch('signal', {'mode': 'env'})
        h.dispatch('signal', {'mode': 'secret'})
        self.assertTrue(h.flush(30))
        rec = self.results()[0]
        self.assertNotIn('MSAS_G8_FAKE_SECRET', ' '.join(rec['env']).upper().replace('MSAS_G8_FAKE_SECRET', 'MSAS_G8_FAKE_SECRET'))
        self.assertFalse([k for k in rec['env'] if 'TOKEN' in k.upper() or 'SECRET' in k.upper() or 'KEY' in k.upper()])
        self.assertEqual(Path(rec['cwd']).resolve(), (self.tmp / 'demo_plugin').resolve())
        self.assertEqual(self.hl(h)['failures'], 1)                     # ctx.secret raised PermissionDenied in the child

    def test_writes_outside_the_data_dir_are_denied_deterrent(self):
        outside = self.tmp / 'outside.txt'
        h = self.host(m={'budget': {'max_queue': 10, 'max_ms_per_call': 3000, 'max_calls_per_sec': 1000}})
        h.dispatch('signal', {'mode': 'write_outside', 'path': str(outside)})
        h.dispatch('signal', {'mode': 'ctx_escape'})
        h.dispatch('signal', {'n': 7})
        self.assertTrue(h.flush(30))
        self.assertFalse(outside.exists())
        self.assertEqual(self.hl(h)['failures'], 2, self.hl(h))
        self.assertEqual([r['n'] for r in self.results()], [7])          # inside the data dir still works

    def test_network_and_new_processes_denied_deterrent(self):
        h = self.host(m={'budget': {'max_queue': 10, 'max_ms_per_call': 3000, 'max_calls_per_sec': 1000}}, breaker_failures=50)
        h.dispatch('signal', {'mode': 'connect'})
        h.dispatch('signal', {'mode': 'spawn'})
        h.dispatch('signal', {'n': 1})
        self.assertTrue(h.flush(30))
        self.assertEqual(self.hl(h)['failures'], 2)
        self.assertEqual([r['n'] for r in self.results()], [1])

    def test_stdout_noise_cannot_corrupt_the_protocol(self):
        h = self.host(m={'budget': {'max_queue': 10, 'max_ms_per_call': 3000, 'max_calls_per_sec': 1000}})
        h.dispatch('signal', {'mode': 'print'})
        h.dispatch('signal', {'n': 2})
        self.assertTrue(h.flush(30))
        self.assertEqual(self.hl(h)['failures'], 0, self.hl(h))

    def test_oversized_payload_is_refused_without_touching_the_child(self):
        h = self.host(m={'budget': {'max_queue': 10, 'max_ms_per_call': 3000, 'max_calls_per_sec': 1000}})
        h.dispatch('signal', {'mode': 'ok', 'n': 'x' * (1 << 21)})
        h.dispatch('signal', {'n': 3})
        self.assertTrue(h.flush(30))
        self.assertEqual(self.hl(h)['failures'], 1, self.hl(h))
        self.assertEqual([r['n'] for r in self.results()], [3])

    @unittest.skipUnless(os.name == 'nt', 'Windows Job Object memory limit; POSIX rlimit path is NOT_RUN here')
    def test_memory_limit_kills_runaway_allocation(self):
        h = self.host(m={'budget': {'max_queue': 10, 'max_ms_per_call': 3000, 'max_calls_per_sec': 1000}})
        h.dispatch('signal', {'n': 0})
        h.dispatch('signal', {'mode': 'alloc', 'mb': 900})
        h.dispatch('signal', {'n': 1})
        self.assertTrue(h.flush(60))
        self.assertTrue(any(x.startswith('job:memory=') for x in self.hl(h)['process']['limits']), self.hl(h))
        self.assertEqual(self.hl(h)['failures'], 1)
        self.assertEqual([r.get('n') for r in self.results() if 'n' in r], [0, 1])
        self.assertFalse([r for r in self.results() if 'alloc' in r])

    def test_many_process_plugins_and_stop_leaves_no_child(self):
        ms = [man(f'proc_{i}') for i in range(4)]
        for m in ms:
            m['budget'] = {'max_queue': 10, 'max_ms_per_call': 3000, 'max_calls_per_sec': 1000}
        h = proc_host(ms, self.tmp)
        try:
            for i in range(3):
                h.dispatch('candle.closed', {'n': i})
            self.assertTrue(h.flush(60))
            pids = [s.plugin.last_pid for s in h.slots.values()]
            self.assertEqual(len(set(pids)), 4)
            for m in ms:
                self.assertEqual([r['n'] for r in self.results(m['id'])], [0, 1, 2])
        finally:
            h.stop()
        self.assertTrue(wait_for(lambda: not any(_alive(p) for p in pids), 10), 'child process survived stop()')

    def test_not_available_without_a_data_dir(self):
        reg = Registry().discover()
        reg.manifests['demo_plugin'] = man()
        h = PluginHost(reg, enabled=['demo_plugin@1.0.0'], log=lambda s: None, entry_prefixes=('v71fx.',))
        try:
            self.assertIn('demo_plugin', h.refused)
        finally:
            h.stop()


def _alive(pid: int) -> bool:
    if os.name == 'nt':
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not h:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return code.value == 259
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


class TestDefaultsOff(unittest.TestCase):
    def test_gateway_and_desktop_defaults_enable_no_plugin_and_no_webhook(self):
        from market_gateway import config as C
        self.assertEqual(C.load(Path('none.json'), {}, env={})['plugins']['enabled'], [])
        sys.path.insert(0, str(ROOT / 'app'))
        import desktop_service as D
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
            self.assertEqual(D.desktop_config(Path(t), 'gui')['plugins']['enabled'], [])

    def test_example_webhook_cannot_send_even_if_enabled_by_the_server_wiring(self):
        """server.start_services builds PluginHost without a `fetch` transport: ctx.fetch refuses, nothing is sent."""
        calls = []
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
            h = PluginHost(enabled=['example_webhook@1.0.0'], data_dir=t, log=lambda s: None,
                           env={'WEBHOOK_TOKEN': 'x'}, fetch=None)
            try:
                h.dispatch('signal', {'key': 'k', 'record': {}})
                h.flush()
                hl = h.health()[0]
                self.assertEqual((hl['processed'], hl['failures'], hl['last_error']), (0, 1, 'PermissionDenied'))
                self.assertEqual(calls, [])
            finally:
                h.stop()
        src = (ROOT / 'app' / 'server.py').read_text('utf-8')
        self.assertNotIn('fetch=', src.split('PluginHost(')[1].split('\n')[0])

    def test_plugin_registry_has_no_remote_loader(self):
        src = (ROOT / 'plugins' / 'registry.py').read_text('utf-8') + (ROOT / 'plugins' / 'runtime.py').read_text('utf-8')
        for bad in ('urlopen', 'urllib.request', 'requests', 'http.client', 'pip ', 'git clone'):
            self.assertNotIn(bad, src)

    def test_unknown_plugin_cannot_be_enabled(self):
        with self.assertRaises(PluginError):
            PluginHost(enabled=['evil@1.0.0'], log=lambda s: None)
        with self.assertRaises(PluginError):
            PluginHost(enabled=['jsonl_export'], log=lambda s: None)


if __name__ == '__main__':
    unittest.main()
