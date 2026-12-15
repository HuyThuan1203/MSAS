"""V7 integration: gateway closed candle -> server engine worker -> notifier outbox -> fake Telegram.

Offline (FakeExchange REST, fake transport). Proves the wiring the private
service uses: history is seeded without alerts, a later S+ on an appended
closed candle is sent once with the default rules (S+ only), a replay does not
send again, and nothing is sent for forming data. Requires Node.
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
from market_gateway.adapters import PROVIDERS  # noqa: E402
from market_gateway.db import open_db  # noqa: E402
from market_gateway.manager import LiveManager  # noqa: E402
from notifications import attach  # noqa: E402
from notifications.telegram import FakeTransport  # noqa: E402
from test_live_gateway import M1, T0, FakeExchange  # noqa: E402
from test_v7_engine_worker import SAMPLES, candles_of  # noqa: E402


@unittest.skipUnless(shutil.which('node'), 'node not installed')
class TestAlertPipeline(unittest.TestCase):
    def test_closed_candle_to_fake_telegram(self):
        rows = candles_of(SAMPLES[0])           # XAU48: contains a confirmed S+
        seed = 30
        fake = FakeExchange()
        for i, c in enumerate(rows[:seed]):
            fake.add(i, c['open'], c['high'], c['low'], c['close'], 1.0)
        fake.now = T0 + seed * M1
        with tempfile.TemporaryDirectory() as tmp:
            cfg = C.load(Path(tmp) / 'none.json', {
                'realtime': {'enabled': True, 'autostart': [], 'history_limit': 50,
                             'finality_settle_ms': {p: 0 for p in PROVIDERS}},
                'storage': {'data_dir': tmp},
                'notifications': {'enabled': True, 'max_age_timeframes': 10**9,
                                  'rules': [{'kinds': ['mss_reversal'], 'language': 'en'}]}}, env={})
            mgr = LiveManager(cfg, fetch=fake, start_threads=False)
            host = EngineHost(on_records=mgr._on_records, history=mgr._engine_history).start()
            self.addCleanup(host.stop)
            mgr.start_engine(host)
            db = open_db(Path(tmp) / 'notify.sqlite3')
            tx = FakeTransport()
            notifier = attach(mgr, cfg, db, transport=tx, start_worker=False)
            self.assertIsNotNone(notifier)
            notifier.destinations.upsert('42')
            s = mgr.subscribe('binance', 'BTCUSDT', 'M1')
            s.step()                                       # bootstrap: seeded, no alert
            self.assertTrue(host.drain())
            notifier.run_once()
            self.assertEqual(tx.calls, [], 'no bootstrap spam')
            for i in range(seed, len(rows)):
                c = rows[i]
                fake.add(i, c['open'], c['high'], c['low'], c['close'], 1.0)
                fake.now = T0 + (i + 1) * M1
                s.step()
            self.assertTrue(host.drain())
            kinds = [e['record']['kind'] for e in mgr.recent_signals(s.id)]
            self.assertIn('mss_reversal', kinds, kinds)
            import time as _t
            base = int(_t.time() * 1000)
            for k in range(5):                             # per-chat rate limit: 1 msg/s
                notifier.run_once(now=base + k * 2000)
            sent = [c for c in tx.calls if c['chat_id'] == '42']
            sp = [e for e in mgr.recent_signals(s.id) if e['record']['kind'] == 'mss_reversal']
            self.assertEqual(len(sent), len(sp), [c['text'][:60] for c in sent])
            self.assertTrue(all('S+' in c['text'] or 'MSS' in c['text'] or 'BINANCE' in c['text'] for c in sent))
            # replay of the same records: no second send
            for e in mgr.recent_signals(s.id):
                notifier.on_signal(e)
            for k in range(3):
                notifier.run_once(now=base + 20000 + k * 2000)
            self.assertEqual(len([c for c in tx.calls if c['chat_id'] == '42']), len(sp))
            notifier.stop()
            db.close()


if __name__ == '__main__':
    unittest.main()
