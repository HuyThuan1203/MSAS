"""V7: no alert, retraction or durable event is lost (independent QA findings, 2026-12-15). Offline, real worker.

* a candle that closed while the gateway was down is logged and analysed after the restart;
* a late gap fill in the same poll as a new candle does not swallow the new candle's signal;
* a correction queued when the worker dies still produces the retraction;
* a stream final of the previous provider never enters the new provider's series.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from engine_worker.host import EngineHost  # noqa: E402
from market_gateway import config as C  # noqa: E402
from market_gateway.adapters import PROVIDERS, Bar  # noqa: E402
from market_gateway.manager import REPLAY_CANDLES, LiveManager  # noqa: E402
from test_live_gateway import M1, T0, FakeExchange  # noqa: E402
from test_v7_engine_worker import SAMPLES, batch, candles_of, meta  # noqa: E402

ROWS = candles_of(SAMPLES[0])      # XAU48, contains a confirmed S+


class Gateway(unittest.TestCase):
    backend = 'csv'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.fake = FakeExchange()

    def put(self, i):
        c = ROWS[i]
        self.fake.add(i, c['open'], c['high'], c['low'], c['close'], 1.0)

    def manager(self, engine=True, backend='csv'):
        cfg = C.load(self.tmp / 'none.json', {
            'realtime': {'enabled': True, 'autostart': [], 'history_limit': 100,
                         'finality_settle_ms': {p: 0 for p in PROVIDERS}},
            'storage': {'data_dir': str(self.tmp), 'backend': backend}}, env={})
        mgr = LiveManager(cfg, fetch=self.fake, start_threads=False)
        host = None
        if engine:
            host = EngineHost(on_records=mgr._on_records, history=mgr._engine_history).start()
            mgr.start_engine(host)
        self.addCleanup(lambda: mgr.db and mgr.db.close())
        self.addCleanup(mgr.stop)
        return mgr, host

    def run_to(self, s, start, end, skip=()):
        for i in range(start, end):
            if i not in skip:
                self.put(i)
            self.fake.now = T0 + (i + 1) * M1
            s._repair_due = 0
            s.step()


def signals(mgr, kind='mss_reversal'):
    return [e['record'] for e in mgr.recent_signals(limit=1000) if e['record']['kind'] == kind]


@unittest.skipUnless(shutil.which('node'), 'node not installed')
class TestNoLostSignals(Gateway):
    @classmethod
    def setUpClass(cls):
        cls.base = batch(SAMPLES[0], 'XAUUSDT')
        cls.sp = next(r for r in cls.base if r['kind'] == 'mss_reversal')
        cls.k = cls.sp['candle']['index']

    def test_late_gap_fill_with_the_signal_candle(self):
        mgr, host = self.manager()
        k = self.k
        for i in range(k - 3):
            self.put(i)
        self.fake.now = T0 + (k - 3) * M1
        s = mgr.subscribe('binance', 'BTCUSDT', 'M1')
        s.step()
        self.run_to(s, k - 3, k, skip=(k - 2,))
        self.assertEqual(s.gaps, 1)
        self.put(k - 2)                                   # the omitted bar arrives together with the S+ candle
        self.run_to(s, k, k + 1)
        self.assertTrue(host.drain())
        self.assertEqual((s.gaps, len(s.candles)), (0, k + 1))
        got = signals(mgr)
        self.assertEqual([r['candle']['index'] for r in got], [k])
        self.run_to(s, k + 1, len(ROWS))                  # later appends and indexes stay consistent
        self.assertTrue(host.drain())
        self.assertEqual(host.status()['errors'], 0)
        self.assertEqual(host.acked[s.id], len(ROWS))

    def restart_run(self, before, after):
        """Run to `before` candles, stop, let the venue go on to `after`, start again. New manager + signals."""
        mgr, host = self.manager()
        for i in range(5):
            self.put(i)
        self.fake.now = T0 + 5 * M1
        s = mgr.subscribe('binance', 'BTCUSDT', 'M1')
        s.step()
        self.run_to(s, 5, before)
        self.assertTrue(host.drain())
        first = signals(mgr)
        mgr.stop()
        for i in range(before, after):
            self.put(i)
        self.fake.now = T0 + after * M1
        mgr2, host2 = self.manager()
        s2 = mgr2.subscribe('binance', 'BTCUSDT', 'M1')
        s2.step()
        self.assertTrue(host2.drain())
        self.assertEqual(host2.status()['errors'], 0)
        return first, signals(mgr2), mgr2, host2, s2

    def test_signal_candle_closed_while_down(self):
        first, after, *_ = self.restart_run(self.k - 4, self.k + 1)
        self.assertEqual(first, [])
        self.assertEqual([r['candle']['index'] for r in after], [self.k])

    def test_replay_after_restart_keeps_the_same_signal_id(self):
        first, after, *_ = self.restart_run(self.k + 1, self.k + 1)     # died right after the S+ commit
        self.assertEqual(len(first), 1)
        self.assertEqual([r['id'] for r in after], [r['id'] for r in first], 'the outbox must see a duplicate')

    def test_old_signals_stay_silent_after_restart(self):
        n = self.k + 1 + REPLAY_CANDLES
        first, after, *_ = self.restart_run(n, n)
        self.assertEqual(len(first), 1)
        self.assertNotIn(first[0]['id'], [r['id'] for r in after])

    def test_signal_candle_revised_while_down_is_retracted(self):
        mgr, host = self.manager()
        n = len(ROWS)
        for i in range(5):
            self.put(i)
        self.fake.now = T0 + 5 * M1
        s = mgr.subscribe('binance', 'BTCUSDT', 'M1')
        s.step()
        self.run_to(s, 5, n)
        self.assertTrue(host.drain())
        sent = next(r for r in signals(mgr) if r['candle']['index'] == self.k)
        mgr.stop()
        c = ROWS[self.k]
        self.fake.add(self.k, c['open'], c['high'], c['low'], self.sp['signal']['level_broken'], 1.0)
        mgr2, host2 = self.manager()
        mgr2.subscribe('binance', 'BTCUSDT', 'M1').step()
        self.assertTrue(host2.drain())
        back = [r for r in signals(mgr2) if r['status'] == 'retract']
        self.assertEqual([r['supersedes'] for r in back], [sent['id']])

    def correction(self, crash):
        rows, got = [dict(r) for r in ROWS], []
        m = meta(SAMPLES[0], 'XAUUSDT')
        host = EngineHost(on_records=lambda key, recs, reply: got.extend(recs), history=lambda key: (m, rows)).start()
        self.addCleanup(host.stop)
        host.submit_open('k', m, ROWS)
        self.assertTrue(host.drain())
        fix = {**ROWS[self.k], 'close': self.sp['signal']['level_broken'], 'revision': 2}
        rows[self.k] = fix                                # the gateway list changes before the request is queued
        if crash:
            host.proc.kill()
            host.proc.wait()
        host.submit_correct('k', self.k, fix)
        self.assertTrue(host.drain(20))
        self.assertEqual(host.restarts, int(crash))
        return got

    def test_retraction_survives_a_worker_crash(self):
        normal = self.correction(False)
        self.assertIn(('retract', self.sp['id']), [(r['status'], r['supersedes']) for r in normal])
        self.assertEqual(self.correction(True), normal)

    def test_crash_after_a_correction_reopens_the_corrected_state(self):
        got = []
        m = meta(SAMPLES[0], 'XAUUSDT')
        host = EngineHost(on_records=lambda key, recs, reply: got.extend(recs), history=lambda key: None).start()
        self.addCleanup(host.stop)
        fix = {**ROWS[self.k], 'close': self.sp['signal']['level_broken'], 'revision': 2}
        host.submit_open('k', m, ROWS[:-1])
        host.submit_correct('k', self.k, fix)
        self.assertTrue(host.drain())
        host.proc.kill()
        host.proc.wait()
        n = len(got)
        host.submit_correct('k', self.k, fix)             # replayed: already applied, nothing to say again
        host.submit_append('k', ROWS[-1])
        self.assertTrue(host.drain(20))
        self.assertEqual([r for r in got[n:] if r['candle']['index'] == self.k], [])
        self.assertEqual(host.acked['k'], len(ROWS))


class TestDurableEvents(Gateway):
    def logged(self, mgr):
        return [(e['payload']['candle']['index'], e['type'], e['event_id'].rsplit('|', 1)[1])
                for e in mgr.event_log.read_after(0)]

    def first_run(self, backend, n=7):
        mgr, _ = self.manager(engine=False, backend=backend)
        for i in range(5):
            self.put(i)
        self.fake.now = T0 + 5 * M1
        s = mgr.subscribe('binance', 'BTCUSDT', 'M1')
        s.step()
        self.run_to(s, 5, n)
        return mgr, s

    def test_finals_closed_while_down_are_logged_once(self):
        for backend in ('sqlite', 'shadow'):
            with self.subTest(backend=backend):
                self.setUp()
                mgr, _ = self.first_run(backend)
                self.assertEqual([x[0] for x in self.logged(mgr)], [5, 6])
                mgr.stop()
                mgr.db.close()
                for i in (7, 8):
                    self.put(i)
                c = ROWS[6]
                self.fake.add(6, c['open'], c['high'], c['low'], c['close'], 2.0)      # revised while down
                self.fake.now = T0 + 9 * M1
                mgr2, _ = self.manager(engine=False, backend=backend)
                s = mgr2.subscribe('binance', 'BTCUSDT', 'M1')
                s.step()
                self.run_to(s, 9, 10)
                self.assertEqual(self.logged(mgr2), [
                    (5, 'candle.closed', 'r1'), (6, 'candle.closed', 'r1'), (6, 'candle.corrected', 'r2'),
                    (7, 'candle.closed', 'r1'), (8, 'candle.closed', 'r1'), (9, 'candle.closed', 'r1')])
                self.assertNotIn(7, [e['candle']['index'] for e in s.ring if e['type'] == 'candle.closed'])
                mgr2.db.close()

    def test_stored_but_unlogged_final_is_logged_after_restart(self):
        mgr, _ = self.first_run('sqlite')
        last = mgr.event_log.read_after(0)[-1]
        with mgr.db.transaction('test') as c:             # died between the candle commit and the event insert
            c.execute('DELETE FROM event_log WHERE cursor = ?', (last['cursor'],))
        mgr.stop()
        mgr.db.close()
        mgr2, _ = self.manager(engine=False, backend='sqlite')
        mgr2.subscribe('binance', 'BTCUSDT', 'M1').step()
        self.assertEqual([x[0] for x in self.logged(mgr2)], [5, 6])

    def test_gap_fill_logs_the_filled_and_the_new_candle(self):
        mgr, s = self.first_run('sqlite')
        self.run_to(s, 7, 9, skip=(7,))
        self.put(7)
        self.run_to(s, 9, 10)
        self.assertEqual(sorted(e['payload']['candle']['open_ms'] for e in mgr.event_log.read_after(0)),
                         [T0 + i * M1 for i in range(5, 10)])


class TestProviderSwitch(Gateway):
    def test_queued_and_late_finals_of_the_old_provider_are_dropped(self):
        mgr, _ = self.manager(engine=False)
        for i in range(5):
            self.put(i)
        self.fake.now = T0 + 5 * M1
        s = mgr.subscribe('binance', 'BTCUSDT', 'M1')
        s.step()
        old = s.lineage_id
        bar = Bar(open_ms=T0 + 5 * M1, open=100., high=999.5, low=99., close=999.5, volume=1., closed=True)
        s.on_stream('x', 'kline', (bar, T0 + 6 * M1), 1)                  # queued, not applied yet
        with s.lock:
            s._use_provider('binance', 'test switch')
        s.step()
        s.on_stream('x', 'kline', (bar, T0 + 6 * M1), 1, old)             # still in flight in the hub thread
        s.on_stream_state(False, 'old stream', old)
        self.assertEqual(len(s._inbox), 0)
        s.pump()
        self.assertEqual(len(s.candles), 5)
        s.on_stream('x', 'kline', (bar, T0 + 6 * M1), 1, s.lineage_id)    # control: the current lineage is accepted
        s.pump()
        self.assertEqual(len(s.candles), 6)


if __name__ == '__main__':
    unittest.main()
