"""G3 engine worker parity: incremental worker == batch extract_signals.js.

The persistent worker (engine_worker/worker.js via engine_worker/host.py) must
produce byte-identical notification records to the V6 batch generator for the
same candles: history seeded (not emitted), every later closed candle appended
one at a time, a correction diffed exactly like ``--corrections``, and a killed
worker recovered without a lost or duplicated signal. Requires Node.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from engine_worker.host import EngineHost  # noqa: E402

NODE = shutil.which('node')
GEN = ROOT / 'scripts' / 'notify' / 'extract_signals.js'
SAMPLES = [ROOT / 'samples/normalized/XAUUSD_M15_12h_2025-06-18_UTC.json',
           ROOT / 'samples/normalized/BTCUSD_M15_12h_2025-06-18_UTC.json']


def candles_of(path):
    j = json.loads(path.read_text(encoding='utf-8'))
    out = []
    for c in j['candles']:
        ms = c.get('open_ms') or int(datetime.fromisoformat(str(c['time']).replace(' ', 'T').replace('Z', '+00:00')).timestamp() * 1000)
        out.append({'open_ms': ms, 'open': float(c['open']), 'high': float(c['high']), 'low': float(c['low']),
                    'close': float(c['close']), 'volume': c.get('volume'), 'revision': c.get('revision') or 1})
    return out


def batch(path, symbol, extra=()):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / 'o.jsonl'
        r = subprocess.run([NODE, str(GEN), str(path), '--out', str(out), '--provider', 'binance', '--symbol', symbol,
                            '--tf', 'M15', *extra], capture_output=True, text=True, cwd=ROOT)
        assert r.returncode == 0, r.stderr
        return [json.loads(x) for x in out.read_text(encoding='utf-8').splitlines() if x.strip()]


def meta(path, symbol):
    j = json.loads(path.read_text(encoding='utf-8'))      # the batch tool uses dataset_id, else the file name
    return {'provider': 'binance', 'symbol': symbol, 'tf': 'M15', 'lineage': j.get('dataset_id') or path.name}


@unittest.skipUnless(NODE, 'node not installed')
class TestEngineWorkerParity(unittest.TestCase):
    def run_host(self, history=None):
        got = []
        host = EngineHost(on_records=lambda key, recs, reply: got.extend(recs), history=history).start()
        self.addCleanup(host.stop)
        return host, got

    def test_incremental_equals_batch_and_no_bootstrap_spam(self):
        for path, symbol in zip(SAMPLES, ('XAUUSDT', 'BTCUSDT')):
            expected = batch(path, symbol)
            self.assertGreater(len(expected), 0, path.name)
            rows = candles_of(path)
            for seed in (0, 5, 20):
                host, got = self.run_host()
                host.submit_open('k', meta(path, symbol), rows[:seed])
                for c in rows[seed:]:
                    host.submit_append('k', c)
                self.assertTrue(host.drain())
                tail = [r for r in expected if r['candle']['index'] >= seed]
                self.assertEqual(got, tail, f'{path.name} seed={seed}')
                st = host.status()
                self.assertEqual(st['errors'], 0)
                self.assertEqual(st['appends'], len(rows) - seed)

    def test_correction_matches_batch_corrections(self):
        path, symbol = SAMPLES[0], 'XAUUSDT'
        rows = candles_of(path)
        base = batch(path, symbol)
        sp = next(r for r in base if r['kind'] == 'mss_reversal')
        idx = sp['candle']['index']
        c = dict(rows[idx])
        # Close pulled back to (not beyond) the broken Major level: equality is no breach (as test_notify_contract)
        fix = {'close': sp['signal']['level_broken']}
        with tempfile.TemporaryDirectory() as tmp:
            corr = Path(tmp) / 'corr.json'
            corr.write_text(json.dumps([{'index': idx, 'candle': fix}]), encoding='utf-8')
            full = batch(path, symbol, ('--corrections', str(corr)))
        expected = full[len(base):]
        self.assertTrue(expected, 'the correction must change something for this test to mean anything')
        host, got = self.run_host()
        host.submit_open('k', meta(path, symbol), rows)
        host.submit_correct('k', idx, {**c, **fix, 'revision': c['revision'] + 1})
        self.assertTrue(host.drain())
        self.assertEqual(got, expected)
        self.assertTrue({r['status'] for r in got} <= {'update', 'retract', 'new'})

    def test_worker_crash_recovers_without_lost_or_duplicate_signal(self):
        path, symbol = SAMPLES[0], 'XAUUSDT'
        rows = candles_of(path)
        expected = batch(path, symbol)
        state = {'n': 10}
        host, got = self.run_host(history=lambda key: (meta(path, symbol), rows[:state['n']]))
        host.submit_open('k', meta(path, symbol), rows[:10])
        self.assertTrue(host.drain())
        for i in range(10, len(rows)):
            state['n'] = i + 1
            if i == 25:
                host.proc.kill()                                  # crash with candle 25 unacknowledged
                host.proc.wait()
            host.submit_append('k', rows[i])
        self.assertTrue(host.drain(20))
        self.assertGreaterEqual(host.status()['restarts'], 1)
        tail = [r for r in expected if r['candle']['index'] >= 10]
        self.assertEqual([r['id'] for r in got], [r['id'] for r in tail])

    def test_duplicate_append_is_ignored(self):
        path, symbol = SAMPLES[1], 'BTCUSDT'
        rows = candles_of(path)
        host, got = self.run_host()
        host.submit_open('k', meta(path, symbol), rows[:30])
        host.submit_append('k', rows[29])                            # replay of an acked candle
        host.submit_append('k', rows[30])
        self.assertTrue(host.drain())
        self.assertEqual(host.status()['errors'], 0)
        self.assertEqual(host.status()['appends'], 1)


if __name__ == '__main__':
    unittest.main()


@unittest.skipUnless(NODE, 'node not installed')
class TestManagerFeedsEngine(unittest.TestCase):
    """history.reset -> open, candle.closed -> append, candle.corrected -> correct; signals reach listeners."""

    def test_gateway_events_drive_the_worker(self):
        sys.path.insert(0, str(ROOT / 'tests'))
        from market_gateway import config as C
        from market_gateway.adapters import PROVIDERS
        from market_gateway.manager import LiveManager
        from test_live_gateway import M1, T0, FakeExchange
        rows = candles_of(SAMPLES[0])
        fake = FakeExchange()
        for i, c in enumerate(rows[:40]):
            fake.add(i, c['open'], c['high'], c['low'], c['close'], 1.0)
        fake.now = T0 + 40 * M1
        with tempfile.TemporaryDirectory() as tmp:
            cfg = C.load(Path(tmp) / 'none.json', {'realtime': {'enabled': True, 'autostart': [], 'history_limit': 50,
                                                                'finality_settle_ms': {p: 0 for p in PROVIDERS}},
                                                   'storage': {'data_dir': tmp}}, env={})
            mgr = LiveManager(cfg, fetch=fake, start_threads=False)
            host = EngineHost(on_records=mgr._on_records, history=mgr._engine_history).start()
            self.addCleanup(host.stop)
            mgr.start_engine(host)
            seen = []
            mgr.signal_listeners.append(seen.append)
            s = mgr.subscribe('binance', 'BTCUSDT', 'M1')
            s.step()                                        # bootstrap: history.reset -> open (seeded, no spam)
            self.assertTrue(host.drain())
            self.assertEqual(seen, [])
            self.assertEqual(host.acked[s.id], 40)
            for i, c in enumerate(rows[40:], start=40):     # closes arrive one by one
                fake.add(i, c['open'], c['high'], c['low'], c['close'], 1.0)
                fake.now = T0 + (i + 1) * M1
                s.step()
            self.assertTrue(host.drain())
            st = host.status()
            self.assertEqual((st['errors'], st['appends']), (0, len(rows) - 40))
            self.assertEqual(host.acked[s.id], len(rows))
            self.assertTrue(all(e['key'] == s.id for e in seen))
            self.assertEqual(mgr.public_config()['engine']['series'], 1)
