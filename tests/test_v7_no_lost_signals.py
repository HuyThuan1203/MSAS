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
import time
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from engine_worker.host import EngineHost  # noqa: E402
from market_gateway import config as C  # noqa: E402
from market_gateway.adapters import PROVIDERS, Bar  # noqa: E402
from market_gateway.db import open_db  # noqa: E402
from market_gateway.manager import REPLAY_CANDLES, LiveManager  # noqa: E402
from notifications import attach  # noqa: E402
from notifications.telegram import FakeTransport  # noqa: E402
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

    def test_long_outage_does_not_flood_listeners(self):
        # S+ closed long ago while the gateway was down: no alert, and no flood for plugins or the signal list
        first, after, mgr, *_ = self.restart_run(self.k - 4, len(ROWS))
        self.assertEqual([r['candle']['index'] for r in first + after if r['candle']['index'] == self.k], [])
        self.assertTrue(all(e['record']['candle']['index'] >= len(ROWS) - 3 for e in mgr.recent_signals(limit=1000)))

    def test_older_history_is_context_not_news(self):
        for i in range(self.k + 1):
            self.put(i)
        self.fake.now = T0 + (self.k + 1) * M1
        mgr, host = self.manager()
        mgr.rt['history_limit'] = 12                      # below the config minimum: the sample has 48 candles
        s = mgr.subscribe('binance', 'BTCUSDT', 'M1')
        s.step()
        self.assertTrue(host.drain())
        mgr.stop()
        n = len(s.candles)
        mgr2, host2 = self.manager()
        s2 = mgr2.subscribe('binance', 'BTCUSDT', 'M1')
        s2.step()
        self.assertTrue(host2.drain())
        self.assertGreater(len(s2.candles), n)
        recent = len(s2.candles) - REPLAY_CANDLES
        self.assertEqual([e for e in mgr2.recent_signals(limit=1000) if e['record']['candle']['index'] < recent
                          or e['record']['status'] != 'new'], [])

    def test_updated_alert_is_still_retracted_after_a_restart(self):
        m = meta(SAMPLES[0], 'XAUUSDT')
        tx, db = FakeTransport(), open_db(self.tmp / 'n.sqlite3')
        self.addCleanup(db.close)
        mgr = types.SimpleNamespace(signal_listeners=[])
        notifier = attach(mgr, {'notifications': {'enabled': True, 'max_age_timeframes': 10**9}}, db, transport=tx,
                          start_worker=False)
        self.addCleanup(notifier.stop)
        notifier.destinations.upsert('42')
        sent = []

        def start(rows, seed):
            def on_records(key, recs, reply):
                sent.extend(recs)
                for r in recs:
                    notifier.on_signal({'key': key, 'record': r})
            host = EngineHost(on_records=on_records, history=lambda key: None).start()
            self.addCleanup(host.stop)
            host.submit_open('k', m, rows[:seed])
            for c in rows[seed:]:
                host.submit_append('k', c)
            return host

        key = self.sp['dedupe_key']
        rows = [dict(r) for r in ROWS[:self.k + 1]]
        host = start(rows, self.k)
        up = self.sp['signal']['direction'] == 'up'
        rows[self.k] = {**rows[self.k], 'close': rows[self.k]['high' if up else 'low'], 'revision': 2}
        host.submit_correct('k', self.k, rows[self.k])
        self.assertTrue(host.drain())
        self.assertEqual([r['status'] for r in sent if r['dedupe_key'] == key], ['new', 'update'])
        host.stop()
        host = start(rows, self.k)                        # restart: the S+ candle is replayed as `new`
        self.assertTrue(host.drain())
        base = int(time.time() * 1000)
        for j in range(6):
            notifier.run_once(now=base + j * 2000)
        self.assertEqual(len(tx.calls), 2, 'alert and update once each; the replay is recognised')
        rows[self.k] = {**rows[self.k], 'close': self.sp['signal']['level_broken'], 'revision': 3}
        host.submit_correct('k', self.k, rows[self.k])
        self.assertTrue(host.drain())
        for j in range(6, 12):
            notifier.run_once(now=base + j * 2000)
        back = [c for c in tx.calls if 'RETRACTED' in c['text']]
        self.assertEqual(len(back), 1)
        self.assertIsNotNone(back[0]['reply_to'])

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

    def test_lost_middle_and_corrected_events_are_repaired(self):
        mgr, s = self.first_run('sqlite', n=9)
        c = ROWS[7]
        self.fake.add(7, c['open'], c['high'], c['low'], c['close'], 2.0)
        s.step()
        before = set(self.logged(mgr))
        self.assertIn((7, 'candle.corrected', 'r2'), before)
        with mgr.db.transaction('test') as t:
            t.execute('DELETE FROM event_log WHERE event_id LIKE ? OR event_id LIKE ?',
                      (f'%|{T0 + 6 * M1}|r1', f'%|{T0 + 7 * M1}|r2'))
        mgr.stop()
        mgr.db.close()
        mgr2, _ = self.manager(engine=False, backend='sqlite')
        mgr2.subscribe('binance', 'BTCUSDT', 'M1').step()
        rows = self.logged(mgr2)
        self.assertEqual((set(rows), len(rows)), (before, len(before)))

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
