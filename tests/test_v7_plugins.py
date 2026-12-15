"""Offline tests for the V7 plugin framework (plugins/)."""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from plugins import PermissionDenied, PluginError, PluginHost, Registry, validate_manifest  # noqa: E402
from plugins.registry import check_config  # noqa: E402
from plugins.runtime import Context, snapshot  # noqa: E402

GOOD = {'id': 'demo_plugin', 'version': '1.0.0', 'contract_version': 'msas.live/7.0', 'category': 'output_channel',
        'capabilities': [], 'permissions': {'network': {'hosts': []}, 'filesystem': {'scope': 'none'}, 'secrets': []},
        'budget': {'max_queue': 10, 'max_ms_per_call': 50, 'max_calls_per_sec': 1000}, 'license': 'MIT',
        'entrypoint': 'plugins.builtin.demo_plugin.plugin:create', 'tests': ['t'], 'rollback': 'remove from enabled'}


def manifest(**kw):
    m = copy.deepcopy(GOOD)
    m.update(kw)
    return m


class Fixture:
    """Plugin object built directly (bypasses discovery) so tests control behaviour."""

    def __init__(self, handler):
        self.handler = handler

    def handle(self, kind, payload):
        return self.handler(kind, payload)


def host_with(handler, tmp=None, budget=None, subscribes=None, **kw):
    reg = Registry().discover()
    m = manifest(**({'subscribes': subscribes} if subscribes else {}))
    if budget:
        m['budget'] = {**m['budget'], **budget}
    reg.manifests[m['id']] = m
    reg.load = lambda man: (lambda ctx: Fixture(handler))
    return PluginHost(reg, enabled=['demo_plugin@1.0.0'], data_dir=tmp, log=lambda s: None, **kw)


def ctx_for(m, tmp, env=None, fetch=None, logs=None):
    return Context(m, {}, tmp, env or {}, fetch, (logs.append if logs is not None else (lambda s: None)))


class TestManifest(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(validate_manifest(GOOD), [])

    def test_negative(self):
        for bad in ({'id': 'X'}, {'version': '1'}, {'category': 'nope'}, {'entrypoint': 'os:system'},
                    {'permissions': {'network': {'hosts': ['*.x.com']}, 'filesystem': {'scope': 'none'}, 'secrets': []}},
                    {'permissions': {'network': {'hosts': []}, 'filesystem': {'scope': '/'}, 'secrets': []}},
                    {'permissions': {'network': {'hosts': []}, 'filesystem': {'scope': 'none'}, 'secrets': ['lower']}},
                    {'budget': {'max_queue': 0, 'max_ms_per_call': 1, 'max_calls_per_sec': 1}},
                    {'extra': 1}, {'tests': []}):
            self.assertTrue(validate_manifest(manifest(**bad)), bad)
        m = manifest()
        del m['rollback']
        self.assertTrue(validate_manifest(m))
        self.assertTrue(validate_manifest([]))

    def test_unknown_contract_refused(self):
        for c in ('msas.live/8.0', 'msas.live/7.1', 'msas.live/6.0', 'other/7.0'):
            self.assertTrue(validate_manifest(manifest(contract_version=c)), c)

    def test_bundled_manifests_valid_and_schema_loads(self):
        reg = Registry().discover()
        self.assertEqual(reg.invalid, {})
        self.assertEqual(set(reg.manifests), {'jsonl_export', 'example_webhook', 'sma_overlay', 'provider_template'})
        schema = json.loads((ROOT / 'plugins' / 'manifest.schema.json').read_text(encoding='utf-8'))
        self.assertEqual(set(schema['required']) - set(schema['properties']), set())

    def test_config_check(self):
        m = {'id': 'x', 'config_schema': {'n': {'type': 'integer', 'default': 3}}}
        self.assertEqual(check_config(m, {}), {'n': 3})
        with self.assertRaises(PluginError):
            check_config(m, {'n': 'a'})
        with self.assertRaises(PluginError):
            check_config(m, {'zzz': 1})


class TestEnable(unittest.TestCase):
    def test_disabled_by_default_and_exact_id_version(self):
        reg = Registry().discover()
        self.assertFalse(any(x['enabled'] for x in reg.listing()))
        self.assertEqual(PluginHost(reg, log=lambda s: None).slots, {})
        for bad in (['sma_overlay'], ['sma_overlay@9.9.9'], ['nope@1.0.0']):
            with self.assertRaises(PluginError):
                PluginHost(reg, enabled=bad, log=lambda s: None)
        h = PluginHost(reg, enabled=['sma_overlay@1.0.0'], log=lambda s: None)
        try:
            self.assertEqual(list(h.slots), ['sma_overlay'])
            self.assertEqual(h.dispatch('signal', {}), 0)   # not subscribed
        finally:
            h.stop()

    def test_provider_adapter_never_dispatched(self):
        h = PluginHost(Registry().discover(), enabled=['provider_template@1.0.0'], log=lambda s: None)
        self.assertIn('provider_template', h.refused)
        self.assertEqual(h.slots, {})

    def test_discovery_ignores_foreign_dirs(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t) / 'evil'
            d.mkdir()
            (d / 'plugin.json').write_text(json.dumps(manifest(id='evil', entrypoint='os:system')), encoding='utf-8')
            reg = Registry(Path(t)).discover()
            self.assertEqual(reg.manifests, {})
            self.assertIn('evil', reg.invalid)


class TestPermissions(unittest.TestCase):
    def test_undeclared_secret_refused(self):
        m = manifest(permissions={'network': {'hosts': []}, 'filesystem': {'scope': 'none'}, 'secrets': ['OK_TOKEN']})
        c = ctx_for(m, None, env={'OK_TOKEN': 'abc123secret', 'OTHER_TOKEN': 'x'})
        self.assertEqual(c.secret('OK_TOKEN'), 'abc123secret')
        with self.assertRaises(PermissionDenied):
            c.secret('OTHER_TOKEN')

    def test_logs_redacted(self):
        logs = []
        m = manifest(permissions={'network': {'hosts': []}, 'filesystem': {'scope': 'none'}, 'secrets': ['OK_TOKEN']})
        c = ctx_for(m, None, env={'OK_TOKEN': 'abc123secret'}, logs=logs)
        c.secret('OK_TOKEN')
        c.log('sent with abc123secret to https://h.invalid/x?token=zzz&a=b')
        self.assertNotIn('abc123secret', logs[0])
        self.assertNotIn('zzz', logs[0])

    def test_filesystem_scope_and_traversal(self):
        m = manifest(permissions={'network': {'hosts': []}, 'filesystem': {'scope': 'plugin_data'}, 'secrets': []})
        with tempfile.TemporaryDirectory() as t:
            c = ctx_for(m, t)
            ok = c.path('a/b.jsonl')
            self.assertTrue(str(ok).startswith(str((Path(t) / 'demo_plugin').resolve())))
            for bad in ('../x', 'a/../../x', str(Path(t).resolve() / 'abs'), '..'):
                with self.assertRaises(PermissionDenied, msg=bad):
                    c.path(bad)
            with self.assertRaises(PermissionDenied):
                ctx_for(manifest(), t).path('a')    # scope none

    def test_network_allowlist(self):
        m = manifest(permissions={'network': {'hosts': ['ok.example.invalid']}, 'filesystem': {'scope': 'none'}, 'secrets': []})
        calls = []
        c = ctx_for(m, None, fetch=lambda u, t, **kw: calls.append(u))
        c.fetch('https://ok.example.invalid/x')
        for bad in ('https://evil.example.invalid/', 'http://ok.example.invalid/', 'https://ok.example.invalid.evil.com/'):
            with self.assertRaises(PermissionDenied):
                c.fetch(bad)
        self.assertEqual(len(calls), 1)


class TestIsolation(unittest.TestCase):
    def test_exception_isolated_breaker_opens_and_recovers(self):
        now = [1000.0]
        state = {'fail': True}

        def handler(kind, payload):
            if state['fail']:
                raise RuntimeError('boom')

        h = host_with(handler, clock=lambda: now[0], breaker_failures=3, breaker_cooldown_s=10)
        try:
            for i in range(3):
                self.assertEqual(h.dispatch('signal', {'i': i}), 1)    # never raises
            h.flush()
            hl = h.health()[0]
            self.assertEqual(hl['state'], 'open')
            self.assertEqual(hl['failures'], 3)
            h.dispatch('signal', {'i': 9})                              # skipped while open: explicit drop
            h.flush()
            hl = h.health()[0]
            self.assertEqual(hl['dropped_critical'], 1)
            self.assertEqual(hl['state'], 'open')
            state['fail'] = False
            now[0] += 11
            h.dispatch('signal', {'i': 10})
            h.flush()
            hl = h.health()[0]
            self.assertEqual(hl['processed'], 1)
            self.assertEqual(hl['state'], 'degraded')                   # recovered but the drop stays visible
            h.reset('demo_plugin')
            self.assertEqual(h.health()[0]['state'], 'ok')
        finally:
            h.stop()

    def test_overrun_counts_as_failure(self):
        h = host_with(lambda k, p: time.sleep(0.02), budget={'max_ms_per_call': 5}, breaker_failures=2)
        try:
            h.dispatch('signal', {})
            h.dispatch('signal', {})
            h.flush()
            hl = h.health()[0]
            self.assertEqual((hl['overruns'], hl['breaker_opens']), (2, 1))
        finally:
            h.stop()

    def test_slow_plugin_does_not_block_producer(self):
        gate = threading.Event()
        h = host_with(lambda k, p: gate.wait(2), budget={'max_queue': 50})
        try:
            times = []
            for i in range(300):
                t0 = time.perf_counter()
                h.dispatch('candle.closed', {'candle': {'i': i}})
                times.append((time.perf_counter() - t0) * 1000)
            times.sort()
            p99 = times[int(0.99 * len(times))]
            self.assertLess(p99, 5.0, p99)
        finally:
            gate.set()
            h.stop()

    def test_queue_full_replaceable_vs_critical(self):
        gate = threading.Event()
        h = host_with(lambda k, p: gate.wait(2), budget={'max_queue': 3}, subscribes=['candle.partial', 'candle.closed'])
        try:
            h.dispatch('candle.closed', {'n': 0})
            time.sleep(0.1)                                   # worker now blocked inside handle
            for i in range(10):
                h.dispatch('candle.partial', {'i': i})
            hl = h.health()[0]
            self.assertEqual(hl['dropped_replaceable'], 7)
            self.assertEqual(hl['dropped_critical'], 0)
            self.assertEqual(hl['state'], 'ok')
            h.dispatch('candle.closed', {'n': 1})              # evicts one replaceable, still queued
            hl = h.health()[0]
            self.assertEqual((hl['dropped_replaceable'], hl['dropped_critical']), (8, 0))
            h.dispatch('candle.closed', {'n': 2})
            h.dispatch('candle.closed', {'n': 3})              # queue now only closed items -> explicit critical drop
            h.dispatch('candle.closed', {'n': 4})
            hl = h.health()[0]
            self.assertGreaterEqual(hl['dropped_critical'], 1)
            self.assertEqual(hl['state'], 'degraded')
            self.assertEqual(hl['degraded_reason'], 'queue full')
        finally:
            gate.set()
            h.stop()

    def test_rate_limit_counts_throttle(self):
        h = host_with(lambda k, p: None, budget={'max_calls_per_sec': 2}, clock=lambda: 5.0)
        try:
            for i in range(5):
                h.dispatch('signal', {})
            h.flush()
            hl = h.health()[0]
            self.assertEqual((hl['processed'], hl['throttled'], hl['dropped_critical']), (2, 3, 3))
        finally:
            h.stop()

    def test_inputs_are_read_only_copies(self):
        seen = []

        def handler(kind, payload):
            payload['candle']['close'] = -1
            seen.append(payload)

        h = host_with(handler)
        try:
            ev = {'candle': {'close': 5.0, 'open_ms': 1}, 'list': [1, 2]}
            h.dispatch('candle.closed', ev)
            ev['candle']['close'] = 7.0                        # caller mutation after dispatch must not leak in either
            h.flush()
            self.assertEqual(ev['candle']['close'], 7.0)
            self.assertEqual(seen[0]['candle']['close'], -1)
            ev2 = {'candle': {'close': 1.0}}
            h.dispatch('candle.closed', ev2)
            h.flush()
            self.assertEqual(ev2['candle']['close'], 1.0)      # plugin mutation did not touch the caller's object
        finally:
            h.stop()

    def test_factory_crash_isolated(self):
        reg = Registry().discover()
        reg.manifests['demo_plugin'] = manifest()

        def boom(ctx):
            raise RuntimeError('x')
        reg.load = lambda m: boom
        h = PluginHost(reg, enabled=['demo_plugin@1.0.0'], log=lambda s: None)
        self.assertIn('demo_plugin', h.refused)
        self.assertEqual(h.health()[0]['state'], 'refused')


class TestBuiltins(unittest.TestCase):
    def candle(self, i, close, key='s1'):
        return {'type': 'candle.closed', 'series_key': key, 'candle': {'open_ms': 60000 * i, 'close': close, 'index': i}}

    def test_jsonl_export_fixture(self):
        with tempfile.TemporaryDirectory() as t:
            h = PluginHost(Registry().discover(), enabled=['jsonl_export@1.0.0'], data_dir=t, log=lambda s: None)
            try:
                h.dispatch('candle.closed', self.candle(0, 1.0))
                h.dispatch('signal', {'key': 's1', 'record': {'kind': 'mss'}})
                h.dispatch('candle.partial', self.candle(1, 2.0))     # not subscribed
                h.flush()
                f = Path(t) / 'jsonl_export' / 'export' / 'events.jsonl'
                rows = [json.loads(x) for x in f.read_text(encoding='utf-8').splitlines()]
                self.assertEqual([r['kind'] for r in rows], ['candle.closed', 'signal'])
            finally:
                h.stop()

    def test_jsonl_export_path_escape_refused_at_start(self):
        with tempfile.TemporaryDirectory() as t:
            h = PluginHost(Registry().discover(), enabled=['jsonl_export@1.0.0'], data_dir=t,
                           config={'jsonl_export': {'dir': '../../out'}}, log=lambda s: None)
            self.assertIn('jsonl_export', h.refused)
            self.assertFalse((Path(t).parent / 'out').exists())

    def test_webhook_uses_injected_fetch_and_allowlist(self):
        calls = []
        h = PluginHost(Registry().discover(), enabled=['example_webhook@1.0.0'], env={'WEBHOOK_TOKEN': 'tok'},
                       fetch=lambda u, t, **kw: calls.append((u, kw)), log=lambda s: None)
        try:
            h.dispatch('signal', {'key': 's1', 'record': {'k': 1}})
            h.flush()
            self.assertEqual(h.health()[0]['processed'], 1)
            self.assertTrue(calls[0][0].startswith('https://hooks.example.invalid/'))
            self.assertEqual(calls[0][1]['headers']['Authorization'], 'Bearer tok')
        finally:
            h.stop()
        calls.clear()
        h = PluginHost(Registry().discover(), enabled=['example_webhook@1.0.0'],
                       config={'example_webhook': {'endpoint': 'https://evil.example.invalid/x'}},
                       fetch=lambda u, t, **kw: calls.append(u), log=lambda s: None)
        try:
            h.dispatch('signal', {'key': 's1', 'record': {}})
            h.flush()
            self.assertEqual((calls, h.health()[0]['failures']), ([], 1))
        finally:
            h.stop()

    def test_sma_overlay_display_only(self):
        h = PluginHost(Registry().discover(), enabled=['sma_overlay@1.0.0'], config={'sma_overlay': {'period': 3}},
                       log=lambda s: None)
        try:
            for i, c in enumerate((1, 2, 3, 4, 5)):
                h.dispatch('candle.closed', self.candle(i, float(c)))
            h.dispatch('candle.corrected', {**self.candle(4, 8.0), 'type': 'candle.corrected'})
            h.flush()
            out = h.output('sma_overlay')
            self.assertTrue(out['presentation_only'])
            self.assertEqual([p['sma'] for p in out['series']['s1']], [2.0, 3.0, 5.0])
            out['series']['s1'].clear()                           # mutating the returned copy changes nothing
            self.assertEqual(len(h.output('sma_overlay')['series']['s1']), 3)
        finally:
            h.stop()

    def test_provider_template_maps_to_provider(self):
        from market_gateway.adapters import Provider
        from plugins.builtin.provider_template.plugin import TemplateProvider, create
        self.assertTrue(issubclass(TemplateProvider, Provider))
        reg = Registry().discover()
        m = reg.manifests['provider_template']
        base = 1_700_000_000_000 // 60000 * 60000

        def fetch(url, timeout, **kw):
            if '/time' in url:
                return {'serverTime': base + 10 * 60000}
            return [[base + i * 60000, '1', '2', '0.5', '1.5', '3'] for i in range(3)]
        p = create(Context(m, {}, None, {}, fetch, lambda s: None))
        bars = p.klines('BTCUSDT', 'M1', 3)
        self.assertEqual(len(bars), 3)
        self.assertTrue(all(b.closed for b in bars))
        from market_gateway.adapters import PROVIDERS
        self.assertNotIn('template_rest', PROVIDERS)


class TestOverhead(unittest.TestCase):
    def test_dispatch_overhead_report(self):
        ev = {'type': 'candle.closed', 'series_key': 'a|b|c', 'candle': {'open_ms': 1, 'open': 1.0, 'high': 2.0, 'low': .5,
              'close': 1.5, 'volume': 3.0, 'index': 7}, 'source': {'provider': 'x', 'symbol': 'y'}, 'trace': {'a': 1, 'b': 2}}
        res = {}
        for n in (0, 1, 4):
            reg = Registry().discover()
            reg.manifests = {}
            ids = []
            for i in range(n):
                m = manifest(id=f'demo_{i}x', budget={'max_queue': 100000, 'max_ms_per_call': 1000, 'max_calls_per_sec': 1000000})
                reg.manifests[m['id']] = m
                ids.append(f'{m["id"]}@1.0.0')
            reg.load = lambda man: (lambda ctx: Fixture(lambda k, p: None))
            h = PluginHost(reg, enabled=ids, log=lambda s: None)
            try:
                N = 3000
                t0 = time.perf_counter()
                for _ in range(N):
                    h.dispatch('candle.closed', ev)
                res[n] = (time.perf_counter() - t0) / N * 1e6
            finally:
                h.stop()
        print('\ndispatch overhead us/event (producer side): ' + ', '.join(f'{n} plugins={v:.2f}' for n, v in res.items()))
        self.assertLess(res[4], 3000)

    def test_snapshot_handles_odd_types(self):
        self.assertEqual(snapshot({'a': (1, 2), 'b': {1}}), {'a': [1, 2], 'b': '{1}'})


if __name__ == '__main__':
    unittest.main()
