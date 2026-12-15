"""G4 (I11, I12) gateway-level recovery: the real LiveManager + engine worker on the SQLite backend.

These tests need `LiveManager.DERIVED_REPLAY` (set by the manager wiring that the G4 lane could not edit:
see docs/v7/DATABASE_RECOVERY_WIRING.md). Until then they are SKIPPED with an explicit reason; run them
anyway with MSAS_G4_FORCE=1 to see the current (unwired) behaviour fail.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from market_gateway.db import sqlite_store as S  # noqa: E402
from market_gateway.manager import LiveManager  # noqa: E402
from test_live_gateway import M1, T0  # noqa: E402
from test_v7_engine_worker import SAMPLES, batch  # noqa: E402
from test_v7_no_lost_signals import ROWS, Gateway, signals  # noqa: E402

WIRED = bool(getattr(LiveManager, 'DERIVED_REPLAY', False)) or bool(os.environ.get('MSAS_G4_FORCE'))
WHY = 'WIRING_PENDING: LiveManager.DERIVED_REPLAY missing (docs/v7/DATABASE_RECOVERY_WIRING.md)'


@unittest.skipUnless(WIRED, WHY)
class GatewayRecovery(Gateway):
    def logged(self, mgr):
        return [(e['payload']['candle']['index'], e['type'], e['event_id'].rsplit('|', 1)[1])
                for e in mgr.event_log.read_after(0, limit=10000)]

    def first_run(self, n=7, engine=False):
        mgr, host = self.manager(engine=engine, backend='sqlite')
        for i in range(5):
            self.put(i)
        self.fake.now = T0 + 5 * M1
        s = mgr.subscribe('binance', 'BTCUSDT', 'M1')
        s.step()
        self.run_to(s, 5, n)
        return mgr, host, s

    def restart(self, engine=False):
        mgr2, host2 = self.manager(engine=engine, backend='sqlite')
        s2 = mgr2.subscribe('binance', 'BTCUSDT', 'M1')
        s2.step()
        return mgr2, host2, s2

    def test_every_event_write_failed_then_restart_logs_all_stored_candles(self):          # I12
        def full(point):                      # every event/ledger write fails (disk full); candle commits succeed
            if point in ('events.before_commit', 'derived.before_commit'):
                raise sqlite3.OperationalError('database or disk is full')
        S.set_fault_hook(full)
        try:
            mgr, _, _ = self.first_run(n=8)
        finally:
            S.set_fault_hook(None)
        stored = [r['open_ms'] for r in mgr.store_for('binance', 'BTCUSDT', 'M1').load()]
        self.assertGreaterEqual(len(stored), 8)
        self.assertEqual(mgr.event_log.read_after(0), [])
        mgr.stop()
        mgr.db.close()
        mgr2, _, _ = self.restart()
        got = {e['payload']['candle']['open_ms'] for e in mgr2.event_log.read_after(0, limit=10000)}
        self.assertTrue({T0 + i * M1 for i in range(5, 8)} <= got, sorted(got))
        n = len(mgr2.event_log.read_after(0, limit=10000))
        mgr2.stop()
        mgr2.db.close()
        mgr3, _, _ = self.restart()                                    # repeated restart: exact idempotency
        self.assertEqual(len(mgr3.event_log.read_after(0, limit=10000)), n)

    def test_superseded_revisions_stored_while_down_are_all_logged(self):                  # I12
        mgr, _, s = self.first_run(n=8)
        store = mgr.store_for('binance', 'BTCUSDT', 'M1')
        c = ROWS[6]
        for close in (c['close'] + 0.25, c['close'] + 0.5):             # two corrections committed, process died
            store.append([{'open_ms': T0 + 6 * M1, 'open': c['open'], 'high': max(c['high'], close + 1),
                           'low': c['low'], 'close': close, 'volume': 1.0}])
        self.fake.add(6, c['open'], max(c['high'], c['close'] + 1.5), c['low'], c['close'] + 0.5, 1.0)
        mgr.stop()
        mgr.db.close()
        mgr2, _, _ = self.restart()
        rows = [x for x in self.logged(mgr2) if x[0] == 6]
        self.assertEqual([x[2] for x in rows], ['r1', 'r2', 'r3'], rows)

    @unittest.skipUnless(shutil.which('node'), 'node not installed')
    def test_correction_committed_but_engine_never_saw_it_is_still_retracted(self):        # I11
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
        mgr.store_for('binance', 'BTCUSDT', 'M1').append([bad])           # durable correction; the process died here
        mgr.db.close()
        self.fake.add(k, c['open'], c['high'], c['low'], bad['close'], 1.0)
        mgr2, host2 = self.manager(backend='sqlite')
        mgr2.subscribe('binance', 'BTCUSDT', 'M1').step()
        self.assertTrue(host2.drain())
        back = [r for r in signals(mgr2) if r['status'] == 'retract']
        self.assertEqual([r['supersedes'] for r in back], [sent['id']])


if __name__ == '__main__':
    unittest.main()
