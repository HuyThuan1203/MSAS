"""G4 wiring of the durable derived replay into market_gateway/manager.py (I11, I12), on top of the G3 manager.

* csv backend: no database, no derived ledger (unchanged behaviour);
* sqlite / shadow backends: the series is attached, offsets move with the events (engine off) or with the engine
  acknowledgement (engine on), never earlier;
* a correction committed just before a crash and never seen by the engine is retracted exactly once, and three
  further restarts add nothing (idempotent replay);
* a failed derived-signal write keeps the offset where it was.
"""
from __future__ import annotations

import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]

from market_gateway.manager import LiveManager  # noqa: E402
from test_live_gateway import M1, T0  # noqa: E402
from test_v7_engine_worker import SAMPLES, batch  # noqa: E402
from test_v7_no_lost_signals import ROWS, Gateway, signals  # noqa: E402


class Wiring(Gateway):
    def start(self, backend, engine=False, n=7):
        mgr, host = self.manager(engine=engine, backend=backend)
        for i in range(5):
            self.put(i)
        self.fake.now = T0 + 5 * M1
        s = mgr.subscribe('binance', 'BTCUSDT', 'M1')
        s.step()
        self.run_to(s, 5, n)
        if host is not None:
            self.assertTrue(host.drain())
        return mgr, host, s

    def restart(self, backend, engine=False):
        mgr, host = self.manager(engine=engine, backend=backend)
        s = mgr.subscribe('binance', 'BTCUSDT', 'M1')
        s.step()
        if host is not None:
            self.assertTrue(host.drain())
        return mgr, host, s

    @staticmethod
    def close(mgr):
        mgr.stop()
        mgr.db.close()


class TestFlagAndCsv(Wiring):
    def test_flag_is_set(self):
        self.assertTrue(LiveManager.DERIVED_REPLAY)

    def test_csv_backend_opens_no_database_and_has_no_ledger(self):
        mgr, _, s = self.start('csv', engine=False)
        self.assertIsNone(mgr.db)
        self.assertIsNone(mgr.event_log)
        self.assertIsNone(mgr.derived)
        self.assertIsNone(s.skey)
        self.assertIsNone(s.head_seq())
        self.assertEqual(list(self.tmp.rglob('*.sqlite3')), [])

    def test_config_defaults_for_g3_flags(self):
        mgr, _ = self.manager(engine=False)
        self.assertIs(mgr.rt['hold_uncertain_signals'], True)
        self.assertIs(mgr.rt['strict_native_final'], False)


class TestOffsets(Wiring):
    def test_engine_off_offset_follows_the_logged_events(self):
        mgr, _, s = self.start('sqlite', engine=False, n=8)
        d, key = mgr.derived, s.skey
        self.assertTrue(d.attached(key))
        self.assertEqual(d.processed_seq(key), d.head_seq(key))
        self.assertEqual(d.pending(key), [])

    def test_shadow_backend_is_attached_through_the_sqlite_side(self):
        mgr, _, s = self.start('shadow', engine=False, n=8)
        self.assertTrue(s.skey)
        self.assertTrue(mgr.derived.attached(s.skey))
        self.assertEqual(mgr.derived.processed_seq(s.skey), mgr.derived.head_seq(s.skey))
        self.close(mgr)
        mgr2, _, s2 = self.restart('shadow')        # restart on shadow: nothing pending, nothing duplicated
        n = len(mgr2.event_log.read_after(0, limit=10000))
        self.assertEqual(mgr2.derived.pending(s2.skey), [])
        self.close(mgr2)
        mgr3, _, _ = self.restart('shadow')
        self.assertEqual(len(mgr3.event_log.read_after(0, limit=10000)), n)

    @unittest.skipUnless(shutil.which('node'), 'node not installed')
    def test_engine_on_offset_moves_on_acknowledgement_only(self):
        n = len(ROWS) - 1
        mgr, host, s = self.start('sqlite', engine=True, n=n)
        d, key = mgr.derived, s.skey
        self.assertEqual(d.processed_seq(key), d.head_seq(key))      # every request acknowledged
        self.assertTrue(mgr.recent_signals())
        types = {e['type'] for e in mgr.event_log.read_after(0, limit=10000)}
        self.assertIn('derived.signal', types)                       # engine records are durable events
        # a hold (signal write failed) keeps later acknowledgements from moving the offset
        mgr._ack_hold.add(s.id)
        self.put(n)
        self.fake.now = T0 + (n + 1) * M1
        s._repair_due = 0
        s.step()
        self.assertTrue(host.drain())
        self.assertEqual(len(d.pending(key)), 1)
        self.assertGreater(d.head_seq(key), d.processed_seq(key))

    @unittest.skipUnless(shutil.which('node'), 'node not installed')
    def test_held_offset_is_replayed_after_restart(self):
        mgr, host, s = self.start('sqlite', engine=True, n=8)
        mgr._ack_hold.add(s.id)
        self.put(8)
        self.fake.now = T0 + 9 * M1
        s._repair_due = 0
        s.step()
        self.assertTrue(host.drain())
        key = s.skey
        self.assertEqual(len(mgr.derived.pending(key)), 1)
        self.close(mgr)
        mgr2, _, s2 = self.restart('sqlite', engine=True)
        self.assertEqual(mgr2.derived.pending(s2.skey), [])
        ids = [e['event_id'] for e in mgr2.event_log.read_after(0, limit=10000)]
        self.assertEqual(len(ids), len(set(ids)))


@unittest.skipUnless(shutil.which('node'), 'node not installed')
class TestRetractionOnce(Wiring):
    def test_correction_stored_before_crash_is_retracted_once_over_three_restarts(self):
        base = batch(SAMPLES[0], 'XAUUSDT')
        sp = next(r for r in base if r['kind'] == 'mss_reversal')
        k, n = sp['candle']['index'], len(ROWS)
        mgr, host = self.manager(backend='sqlite')
        for i in range(5):
            self.put(i)
        self.fake.now = T0 + 5 * M1
        s = mgr.subscribe('binance', 'BTCUSDT', 'M1')
        s.step()
        self.run_to(s, 5, n)
        self.assertTrue(host.drain())
        sent = next(r for r in signals(mgr) if r['candle']['index'] == k)
        c = ROWS[k]
        bad = {'open_ms': T0 + k * M1, 'open': c['open'], 'high': c['high'], 'low': c['low'],
               'close': sp['signal']['level_broken'], 'volume': 1.0}
        mgr.stop()
        mgr.store_for('binance', 'BTCUSDT', 'M1').append([bad])    # durable correction; the process died here
        mgr.db.close()
        self.fake.add(k, c['open'], c['high'], c['low'], bad['close'], 1.0)

        counts = []
        for round_ in range(4):                                     # 1 recovery + 3 repeated restarts
            m, h = self.manager(backend='sqlite')
            m.subscribe('binance', 'BTCUSDT', 'M1').step()
            self.assertTrue(h.drain())
            back = [r for r in signals(m) if r['status'] == 'retract']
            if round_ == 0:
                self.assertEqual([r['supersedes'] for r in back], [sent['id']])
            else:
                self.assertEqual(back, [], f'restart {round_} re-emitted a retraction')
            log = m.event_log.read_after(0, limit=100000)
            counts.append((sum(1 for e in log if e['type'] == 'derived.signal'
                               and e['payload']['record']['status'] == 'retract'), len(log)))
            self.assertEqual(m.derived.pending(m.series[f'binance:BTCUSDT:M1'].skey), [])
            m.stop()
            m.db.close()
        # the correction cascades into more than one retraction (the S+ and the level that depended on it): the set
        # is durable once, and the three later restarts add no event at all
        self.assertGreaterEqual(counts[0][0], 1)
        self.assertEqual(len({c for c in counts}), 1, counts)


if __name__ == '__main__':
    unittest.main()
