"""G4 (I15): single-user desktop settings, watchlists and gap ranges: real CRUD, persistence, upgrade."""
from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from market_gateway.db import LocalState  # noqa: E402
from market_gateway.db import sqlite_store as S  # noqa: E402

M1 = 60_000
T0 = 1_795_000_000_000 - 1_795_000_000_000 % 86_400_000
FROZEN = ('devices', 'alert_rules', 'subscriptions')       # mobile/device/notification tables: deferred


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)
        self.path = self.tmp / 'l.sqlite3'
        self.db = self.open()
        self.ls = LocalState(self.db)

    def open(self):
        db = S.open_db(self.path)
        self.addCleanup(db.close)
        return db


class Settings(Base):
    def test_crud_and_persistence_across_restart(self):
        self.assertIsNone(self.ls.get_setting('prefs.v1'))
        self.assertEqual(self.ls.get_setting('x', 'dflt'), 'dflt')
        self.ls.set_setting('prefs.v1', {'v': 1, 'layers': {'fvg': True, 'volume': False}})
        self.ls.set_setting('ui.language', 'vi')
        self.ls.set_setting('ui.language', 'en')                         # update in place, one row
        self.assertEqual(self.ls.settings(), {'prefs.v1': {'v': 1, 'layers': {'fvg': True, 'volume': False}}, 'ui.language': 'en'})
        self.assertTrue(self.ls.delete_setting('ui.language'))
        self.assertFalse(self.ls.delete_setting('ui.language'))
        self.db.close()
        again = LocalState(self.open())                                  # restart
        self.assertEqual(again.settings(), {'prefs.v1': {'v': 1, 'layers': {'fvg': True, 'volume': False}}})
        self.assertEqual(again.db.query('SELECT user_id FROM users'), [('local',)])

    def test_validation_and_no_secrets(self):
        for bad in ('Bad Key', '', '1x', 'x' * 65, 'telegram.bot_token', 'api_key', 'my.password', 'client_secret'):
            with self.subTest(key=bad), self.assertRaises(ValueError):
                self.ls.set_setting(bad, 1)
        with self.assertRaises(ValueError):
            self.ls.set_setting('big', 'x' * 70_000)
        with self.assertRaises(ValueError):
            self.ls.set_setting('nan', float('nan'))
        for i in range(200):
            self.ls.set_setting(f'k{i}', i)
        with self.assertRaises(ValueError):
            self.ls.set_setting('one.more', 1)
        self.ls.set_setting('k5', 'still updatable')

    def test_import_prefs_once_database_wins(self):
        blob = {'v': 1, 'layers': {'fvg': True, 'junk': 'yes', 'volume': False}}
        self.assertTrue(self.ls.import_prefs(blob))
        self.assertEqual(self.ls.get_setting('prefs.v1'), {'v': 1, 'layers': {'fvg': True, 'volume': False}})
        self.ls.set_setting('prefs.v1', {'v': 1, 'layers': {'fvg': False}})
        self.assertFalse(self.ls.import_prefs(blob))                      # a later import never overwrites
        self.assertEqual(self.ls.get_setting('prefs.v1'), {'v': 1, 'layers': {'fvg': False}})
        for bad in (None, {'v': 2, 'layers': {}}, {'v': 1}, []):
            with self.assertRaises(ValueError):
                self.ls.import_prefs(bad)

    def test_concurrent_writers_do_not_interleave(self):
        def work(n):
            for i in range(25):
                self.ls.set_setting(f'w{n}.k{i}', {'n': n, 'i': i})
        ts = [threading.Thread(target=work, args=(n,)) for n in range(4)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(len(self.ls.settings()), 100)
        self.assertEqual(self.db.integrity_check(), 'ok')


class Watchlists(Base):
    def test_crud_persistence_and_constraints(self):
        a = self.ls.create_watchlist('Majors', [{'provider': 'binance', 'symbol': 'BTCUSDT', 'timeframe': 'M15'},
                                                {'provider': 'bybit', 'symbol': 'ETHUSDT'}])
        b = self.ls.create_watchlist('Scratch')
        self.assertEqual([w['name'] for w in self.ls.watchlists()], ['Majors', 'Scratch'])
        with self.assertRaises(ValueError):
            self.ls.create_watchlist('Majors')                              # unique per user
        w = self.ls.update_watchlist(a, items=[{'provider': 'binance', 'symbol': 'SOLUSDT', 'timeframe': 'H1'}])
        self.assertEqual((w['name'], w['items']), ('Majors', [{'provider': 'binance', 'symbol': 'SOLUSDT', 'timeframe': 'H1'}]))
        self.assertEqual(self.ls.update_watchlist(b, name='Renamed')['name'], 'Renamed')
        with self.assertRaises(ValueError):
            self.ls.update_watchlist(b, name='Majors')
        with self.assertRaises(KeyError):
            self.ls.update_watchlist(9999, name='x')
        self.db.close()
        again = LocalState(self.open())
        self.assertEqual([(w['name'], len(w['items'])) for w in again.watchlists()], [('Majors', 1), ('Renamed', 0)])
        self.assertTrue(again.delete_watchlist(b))
        self.assertFalse(again.delete_watchlist(b))
        self.assertIsNone(again.watchlist(b))

    def test_item_validation_and_limits(self):
        for bad in ([{'provider': 'x'}], [{'provider': 'x', 'symbol': 'y', 'timeframe': 'M7'}], [{'provider': 'x', 'symbol': 'y', 'k': 1}],
                    [{'provider': 'x', 'symbol': 'y'}, {'provider': 'x', 'symbol': 'y'}], 'nope', ['s'] * 3):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.ls.create_watchlist('t', bad)
        for name in ('', '  ', 'x' * 65, None):
            with self.assertRaises(ValueError):
                self.ls.create_watchlist(name)
        for i in range(50):
            self.ls.create_watchlist(f'w{i}')
        with self.assertRaises(ValueError):
            self.ls.create_watchlist('overflow')


class Gaps(Base):
    KEY = S.storage_key('binance', 'BTCUSDT', 'M1')

    def setUp(self):
        super().setUp()
        S.SqliteSeriesStore(self.db, self.tmp / 'd', 'binance', 'BTCUSDT', 'M1').append(
            [dict(open_ms=T0, open=1., high=2., low=.5, close=1.5, volume=None)])

    def test_record_resolve_sync_and_persistence(self):
        self.ls.record_gap(self.KEY, T0 + 5 * M1, T0 + 6 * M1)
        self.ls.record_gap(self.KEY, T0 + 5 * M1, T0 + 8 * M1)             # same gap grows
        self.ls.record_gap(self.KEY, T0 + 20 * M1, T0 + 20 * M1)
        self.assertEqual([(g['first_missing_ms'] - T0, g['last_missing_ms'] - T0) for g in self.ls.gaps(self.KEY)],
                         [(5 * M1, 8 * M1), (20 * M1, 20 * M1)])
        self.assertTrue(self.ls.resolve_gap(self.KEY, T0 + 20 * M1))
        self.assertFalse(self.ls.resolve_gap(self.KEY, T0 + 20 * M1))
        self.assertEqual(len(self.ls.gaps(self.KEY)), 1)
        self.assertEqual(len(self.ls.gaps(self.KEY, open_only=False)), 2)
        out = self.ls.sync_gaps(self.KEY, [(T0 + 5 * M1, T0 + 9 * M1), (T0 + 30 * M1, T0 + 31 * M1)])
        self.assertEqual(out, {'opened': 1, 'resolved': 0, 'open': 2})
        out = self.ls.sync_gaps(self.KEY, [(T0 + 30 * M1, T0 + 31 * M1)])  # gap 5 was filled
        self.assertEqual(out, {'opened': 0, 'resolved': 1, 'open': 1})
        self.assertEqual(self.ls.sync_gaps(self.KEY, [(T0 + 30 * M1, T0 + 31 * M1)])['opened'], 0)    # idempotent
        self.db.close()
        again = LocalState(self.open())
        self.assertEqual([g['first_missing_ms'] - T0 for g in again.gaps(self.KEY)], [30 * M1])
        self.assertEqual(len(again.gaps(open_only=False)), 3)               # resolved history kept
        with self.assertRaises(ValueError):
            again.record_gap('nope|X|M1', 1, 2)
        with self.assertRaises(ValueError):
            again.record_gap(self.KEY, 5, 4)
        with self.assertRaises(ValueError):
            again.sync_gaps('nope|X|M1', [])


class Upgrade(Base):
    def test_upgrade_from_0001_keeps_other_users_and_never_touches_frozen_tables(self):
        old = self.tmp / 'old'
        old.mkdir()
        (old / '0001_init.sql').write_bytes((S.MIGRATIONS_DIR / '0001_init.sql').read_bytes())
        path = self.tmp / 'v1.sqlite3'
        db1 = S.open_db(path, migrations_dir=old)
        with db1.transaction() as c:                                       # a mobile-era row written by another lane
            c.execute("INSERT INTO users VALUES ('phone-user', 'P', 1)")
            c.execute("INSERT INTO user_settings VALUES ('phone-user', 'push.on', 'true', 1)")
            c.execute("INSERT INTO watchlists(user_id, name, items, created_ms) VALUES ('phone-user', 'Majors', '[]', 1)")
        db1.close()
        db2 = S.open_db(path)
        self.addCleanup(db2.close)
        ls = LocalState(db2)
        ls.set_setting('ui.language', 'vi')
        ls.create_watchlist('Majors', [{'provider': 'binance', 'symbol': 'BTCUSDT'}])   # same name, different user: fine
        self.assertEqual(ls.settings(), {'ui.language': 'vi'})                            # not the phone user's keys
        self.assertEqual(db2.query("SELECT value FROM user_settings WHERE user_id = 'phone-user'"), [('true',)])
        self.assertEqual(len(ls.watchlists()), 1)
        for t in FROZEN:
            self.assertEqual(db2.query(f'SELECT COUNT(*) FROM {t}')[0][0], 0, t)

    def test_full_local_use_leaves_frozen_tables_empty(self):
        self.ls.set_setting('a', 1)
        self.ls.create_watchlist('w', [])
        for t in FROZEN:
            self.assertEqual(self.db.query(f'SELECT COUNT(*) FROM {t}')[0][0], 0, t)


if __name__ == '__main__':
    unittest.main()
