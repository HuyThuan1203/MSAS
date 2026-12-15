"""V7 notifications: fully offline (fake transport, temp SQLite). No network, no token."""
import hashlib
import json
import logging
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from market_gateway.db.sqlite_store import Outbox, open_db  # noqa: E402
from notifications import attach, build_transport  # noqa: E402
from notifications.apns import DeviceRegistry, FakeAPNs  # noqa: E402
from notifications.bot_commands import BotCommands, poll_loop  # noqa: E402
from notifications.outbox import Notifier  # noqa: E402
from notifications.pairing import Destinations, Pairing  # noqa: E402
from notifications.rules import Rules  # noqa: E402
from notifications.telegram import FakeTransport, TelegramTransport, TransportError, escape_mdv2, redact  # noqa: E402

T0 = int(datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc).timestamp() * 1000)
FAKE_TOKEN = '123456789:AAFakeFakeFakeFakeFakeFakeFake_x1'  # synthetic, never valid


def iso(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


_n = [0]


def rec(kind='mss_reversal', status='new', supersedes=None, close_ms=T0, priority=None, symbol='BTCUSDT',
        provider='binance', tf='M15', rid=None):
    _n[0] += 1
    rid = rid or 'n_%020x' % _n[0]
    return {'schema_version': 1, 'id': rid, 'dedupe_key': f'{provider}|{symbol}|{tf}|{kind}|{rid}', 'supersedes': supersedes,
            'kind': kind, 'priority': priority or {'mss_reversal': 'high', 'cisd_delivery': 'low'}.get(kind, 'medium'),
            'status': status, 'venue': {'id': provider, 'name': provider, 'feed': 'rest', 'badge': '[B]'},
            'symbol': {'id': symbol, 'base': 'BTC', 'quote': 'USDT', 'display': 'BTC/USDT'},
            'timeframe': {'id': tf, 'label': '15m', 'minutes': 15},
            'candle': {'index': 1, 'open_utc': iso(close_ms - 900000), 'close_utc': iso(close_ms)},
            'text': {'en': {'short': f'S {rid}', 'long': f'EN long {rid} (a_b)'}, 'vi': {'short': 'v', 'long': f'VI dai {rid}'}}}


def entry(r):
    return {'key': 'binance|BTCUSDT|M15', 'received_ms': T0, 'record': r}


class Clock:
    def __init__(self, t=T0 + 1000):
        self.t = t

    def __call__(self):
        return self.t


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = open_db(Path(self.tmp.name) / 'n.db')
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.db.close)
        self.clock = Clock()
        self.tx = FakeTransport(clock=self.clock)
        self.rng = mock.Mock(random=lambda: 0.5)  # jitter factor 1.0

    def make(self, rules=None, chats=('1',), transport=None, **kw):
        self.dest = Destinations(self.db, self.clock, rules or {})
        for c in chats:
            self.dest.upsert(c, 'u1', rules)
        kw.setdefault('rate_per_chat_per_sec', 0)
        self.n = Notifier(self.db, transport or self.tx, self.dest, clock=self.clock, rng=self.rng, **kw)
        return self.n

    def rows(self, state=None):
        q = 'SELECT id, state, attempts, message_ref, last_error, next_attempt_ms FROM notification_outbox'
        return self.db.query(q + (' WHERE state = ?' if state else ''), (state,) if state else ())


class RulesTests(Base):
    def test_default_only_splus(self):
        n = self.make()
        for k in ('mss_reversal', 'main_trend_flip', 'cisd_wick', 'cisd_delivery', 'major_levels', 'feed_status'):
            n.on_signal(entry(rec(k)))
        n.run_once()
        self.assertEqual(len(self.tx.calls), 1)

    def test_opt_in_kinds(self):
        n = self.make({'kinds': ['mss_reversal', 'cisd_wick', 'major_levels']})
        for k in ('mss_reversal', 'main_trend_flip', 'cisd_wick', 'cisd_delivery', 'major_levels'):
            n.on_signal(entry(rec(k)))
        n.run_once()
        self.assertEqual(len(self.tx.calls), 3)

    def test_watchlist(self):
        n = self.make({'watchlist': [{'provider': 'binance', 'symbol': 'ETHUSDT', 'timeframe': '*'}]})
        n.on_signal(entry(rec()))
        n.on_signal(entry(rec(symbol='ETHUSDT')))
        n.run_once()
        self.assertEqual(len(self.tx.calls), 1)

    def test_language_vi(self):
        n = self.make({'language': 'vi'})
        r = rec()
        n.on_signal(entry(r))
        n.run_once()
        self.assertIn('VI dai', self.tx.calls[0]['text'])

    def test_quiet_hours_queue_and_drop_low(self):
        q = {'utc_offset_minutes': 0, 'start': '11:00', 'end': '14:00', 'low': 'drop'}
        n = self.make({'kinds': ['mss_reversal', 'cisd_delivery'], 'quiet_hours': q})
        n.on_signal(entry(rec()))
        n.on_signal(entry(rec('cisd_delivery')))
        self.assertEqual(len(self.rows()), 1)  # low dropped, high queued
        n.run_once()
        self.assertEqual(self.tx.calls, [])
        self.clock.t = T0 + 2 * 3600_000 + 60_000  # 14:01 UTC
        n.run_once()
        self.assertEqual(len(self.tx.calls), 1)

    def test_quiet_window_wraps_midnight_with_offset(self):
        r = Rules(quiet_hours={'utc_offset_minutes': 420, 'start': '22:00', 'end': '07:00'})
        at_1500_utc = int(datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc).timestamp() * 1000)  # 22:00 local
        self.assertEqual(r.quiet_until(at_1500_utc), int(datetime(2026, 12, 1, 0 + 0, 0, tzinfo=timezone.utc).timestamp() * 1000) + 24 * 3600_000)
        self.assertIsNone(r.quiet_until(T0))  # 19:00 local

    def test_stale_refused(self):
        n = self.make()
        n.on_signal(entry(rec(close_ms=T0 - 3 * 15 * 60_000)))      # 3 timeframes old
        self.assertEqual(self.rows(), [])
        n.on_signal(entry(rec(close_ms=T0 - 60_000)))
        self.assertEqual(len(self.rows()), 1)

    def test_pause_stops_sends(self):
        n = self.make()
        bot = BotCommands(self.dest, Pairing(self.db, self.dest, self.clock), self.tx)
        bot.handle_update({'update_id': 1, 'message': {'chat': {'id': 1}, 'text': '/pause'}})
        n.on_signal(entry(rec()))
        n.run_once()
        self.assertEqual([c for c in self.tx.calls if 'EN long' in c['text']], [])
        bot.handle_update({'update_id': 2, 'message': {'chat': {'id': 1}, 'text': '/resume'}})
        n.on_signal(entry(rec()))
        n.run_once()
        self.assertEqual(len([c for c in self.tx.calls if 'EN long' in c['text']]), 1)

    def test_markdownv2_escape(self):
        self.assertEqual(escape_mdv2('a_b (1.5)'), 'a\\_b \\(1\\.5\\)')
        n = self.make({'parse_mode': 'MarkdownV2'})
        n.on_signal(entry(rec()))
        n.run_once()
        self.assertEqual(self.tx.calls[0]['parse_mode'], 'MarkdownV2')
        self.assertIn('\\_', self.tx.calls[0]['text'])


class DeliveryTests(Base):
    def test_replay_dedupe(self):
        n = self.make()
        r = rec()
        n.on_signal(entry(r))
        n.on_signal(entry(r))
        n.run_once()
        n.on_signal(entry(r))
        n.run_once()
        self.assertEqual(len(self.tx.calls), 1)
        self.assertEqual(len(self.rows()), 1)

    def test_correction_replies_and_bypasses_filters(self):
        n = self.make()
        orig = rec()
        n.on_signal(entry(orig))
        n.run_once()
        ref = self.tx.calls[0]['message_id']
        # kind would now be filtered, quiet hours active, still delivered as a reply
        self.dest.upsert(1, 'u1', {'kinds': ['major_levels'], 'quiet_hours': {'utc_offset_minutes': 0, 'start': '00:00', 'end': '23:59'}}, overwrite=True)
        upd = rec('cisd_wick', 'update', supersedes=orig['id'])
        n.on_signal(entry(upd))
        ret = rec('mss_reversal', 'retract', supersedes=upd['id'])
        n.on_signal(entry(ret))
        self.clock.t += 5000
        n.run_once()
        self.clock.t += 5000
        n.run_once()
        self.assertEqual(len(self.tx.calls), 3)
        self.assertEqual(self.tx.calls[1]['reply_to'], ref)
        self.assertEqual(self.tx.calls[2]['reply_to'], self.tx.calls[1]['message_id'])
        self.assertEqual(Outbox(self.db).get(self.rows('sent')[0][0])['message_ref'], ref)

    def test_retract_reaches_the_user_when_the_update_before_it_died(self):
        n = self.make()
        new, upd, back = rec(), rec(status='update', supersedes=None), rec(status='retract', supersedes=None)
        upd.update(supersedes=new['id'], dedupe_key=new['dedupe_key'])
        back.update(supersedes=upd['id'], dedupe_key=new['dedupe_key'])
        n.on_signal(entry(new))
        n.run_once()
        n.on_signal(entry(upd))
        Outbox(self.db).mark_dead(self.rows('pending')[0][0], 'all attempts failed')
        n.on_signal(entry(back))
        self.clock.t += 5000
        n.run_once()
        self.assertEqual(len(self.tx.calls), 2)
        self.assertEqual(self.tx.calls[1]['reply_to'], self.tx.calls[0]['message_id'])

    def test_signal_that_comes_back_after_its_retraction(self):
        n = self.make()
        new = rec()
        back = rec(status='retract')
        back.update(supersedes=new['id'], dedupe_key=new['dedupe_key'])
        sent = []
        for r in (new, new, back, back, new, new, back, back):      # every record is also replayed once
            n.on_signal(entry(r))
            n.run_once()
            sent.append(len(self.tx.calls))
        self.assertEqual(sent, [1, 1, 2, 2, 3, 3, 4, 4])

    def test_retraction_of_an_alert_that_died_unsent_is_not_delivered(self):
        n = self.make()
        new = rec()
        back = rec(status='retract')
        back.update(supersedes=new['id'], dedupe_key=new['dedupe_key'])
        n.on_signal(entry(new))
        n.on_signal(entry(back))
        n.outbox.mark_dead(self.rows()[0][0], 'max attempts')
        n.run_once()
        self.assertEqual(len(self.tx.calls), 0)

    def test_signal_lookup_uses_an_index(self):
        n = self.make()
        seen, query = [], self.db.query
        self.db.query = lambda sql, args=(): (seen.append((sql, args)), query(sql, args))[1]
        n._latest('telegram:1', rec())
        self.db.query = query
        plan = ' '.join(str(r) for r in query('EXPLAIN QUERY PLAN ' + seen[0][0], seen[0][1]))
        self.assertIn('notification_outbox_signal', plan)

    def test_retract_of_unsent_is_dropped(self):
        n = self.make()
        n.on_signal(entry(rec('mss_reversal', 'retract', supersedes='n_' + 'a' * 20)))
        self.assertEqual(self.rows(), [])

    def test_429_retry_after_honored(self):
        n = self.make()
        self.tx.script = [TransportError('rate_limited', 'Too Many Requests', 7)]
        n.on_signal(entry(rec()))
        n.run_once()
        self.assertEqual(len(self.tx.calls), 1)
        self.clock.t += 6000
        n.run_once()
        self.assertEqual(len(self.tx.calls), 1)   # still blocked
        self.clock.t += 2000
        n.run_once()
        self.assertEqual(len(self.tx.calls), 2)
        self.assertEqual(len(self.rows('sent')), 1)

    def test_per_chat_rate_limit(self):
        n = self.make(rate_per_chat_per_sec=1)
        for _ in range(3):
            n.on_signal(entry(rec()))
        n.run_once()
        self.assertEqual(len(self.tx.calls), 1)
        self.clock.t += 1100
        n.run_once()
        self.assertEqual(len(self.tx.calls), 2)
        self.clock.t += 1100
        n.run_once()
        self.assertEqual(len(self.tx.calls), 3)
        self.assertEqual(self.rows('dead'), [])

    def test_group_20_per_minute(self):
        n = self.make(chats=('-100',), rate_per_chat_per_sec=0)
        for _ in range(25):
            n.on_signal(entry(rec()))
        n.run_once()
        self.assertEqual(len(self.tx.calls), 20)
        self.clock.t += 61_000
        n.run_once()
        self.assertEqual(len(self.tx.calls), 25)

    def test_5xx_backoff_then_dead(self):
        n = self.make(max_attempts=3)
        self.tx.script = [TransportError('retry', 'HTTP 502')] * 5
        n.on_signal(entry(rec()))
        n.run_once()
        self.clock.t += 1000
        n.run_once()
        self.assertEqual(len(self.tx.calls), 1)   # backoff 2s: not retried after 1s
        for _ in range(200):
            self.clock.t += 1000
            n.run_once()
        self.assertEqual(len(self.tx.calls), 3)
        self.assertEqual(len(self.rows('dead')), 1)
        self.assertEqual(len(self.db.query('SELECT 1 FROM notification_deliveries WHERE outcome = ?', ('dead',))), 1)

    def test_backoff_grows(self):
        n = self.make(max_attempts=9)
        self.assertEqual([n._backoff(a) for a in (1, 2, 3)], [2000, 4000, 8000])

    def test_ambiguous_timeout_is_uncertain_not_resent(self):
        n = self.make()
        self.tx.script = [TransportError('uncertain', 'timed out')]
        n.on_signal(entry(rec()))
        n.run_once()
        for _ in range(5):
            self.clock.t += 600_000
            n.run_once()
        self.assertEqual(len(self.tx.calls), 1)
        self.assertEqual(len(self.rows('uncertain')), 1)
        item = n.uncertain_items()[0]
        n.resolve_uncertain(item['id'], 'resend')
        n.run_once()
        self.assertEqual(len(self.tx.calls), 2)

    def test_crash_between_send_and_mark_not_blindly_resent(self):
        n = self.make()
        n.on_signal(entry(rec()))
        with mock.patch.object(Outbox, 'mark_sent', side_effect=RuntimeError('process died')):
            n.run_once()
        self.assertEqual(len(self.tx.calls), 1)          # Telegram got it
        self.assertEqual(len(self.rows('sending')), 1)   # but we never recorded it
        n2 = self.make()                                  # "restart"
        self.assertEqual(n2.recover(lease_ms=0), 1)
        for _ in range(3):
            self.clock.t += 600_000
            n2.run_once()
        self.assertEqual(len(self.tx.calls), 1)           # NOT resent: exactly-once is not promised, at-most-once here
        self.assertEqual(len(self.rows('uncertain')), 1)

    def test_403_unlinks_destination(self):
        n = self.make()
        self.tx.script = [TransportError('blocked', 'Forbidden: bot was blocked by the user')]
        n.on_signal(entry(rec()))
        n.on_signal(entry(rec()))
        n.run_once()
        self.assertEqual(self.dest.get('telegram:1')['state'], 'unlinked')
        n.on_signal(entry(rec()))
        self.assertEqual(len(self.rows('dead')), 2)   # 403 item + the one claimed in the same batch
        self.assertEqual(self.rows('pending'), [])

    def test_400_chat_not_found_dead(self):
        n = self.make()
        self.tx.script = [TransportError('dead', 'chat not found')]
        n.on_signal(entry(rec()))
        n.run_once()
        self.assertEqual(len(self.rows('dead')), 1)

    def test_image_hook_never_blocks_text(self):
        def boom(r):
            raise RuntimeError('render failed')
        n = self.make(image_hook=boom)
        n.on_signal(entry(rec()))
        self.assertEqual(n.run_once(), 1)
        self.assertEqual(len(self.rows('sent')), 1)

    def test_on_signal_never_raises(self):
        n = self.make()
        self.assertEqual(n.on_signal({'record': {'bad': 1}}), 0)

    def test_secret_redaction(self):
        self.assertNotIn('AAFake', redact(f'POST https://api.telegram.org/bot{FAKE_TOKEN}/sendMessage failed'))
        n = self.make()
        self.tx.script = [TransportError('dead', f'bad url /bot{FAKE_TOKEN}/sendMessage')]
        n.on_signal(entry(rec()))
        n.run_once()
        self.assertNotIn('AAFake', str(self.rows()))
        # transport layer: URL error text carrying the token is scrubbed
        def fetch(url, data, timeout):
            raise OSError(f'conn reset {url}')
        t = TelegramTransport(FAKE_TOKEN, fetch=fetch)
        with self.assertRaises(TransportError) as cm:
            t.send(1, 'x')
        self.assertEqual(cm.exception.kind, 'uncertain')
        self.assertNotIn(FAKE_TOKEN, str(cm.exception))
        self.assertNotIn('AAFake', repr(cm.exception))
        with self.assertLogs('msas.notify', 'WARNING') as lg:
            bad = Notifier(self.db, self.tx, self.dest)
            with mock.patch.object(bad, '_on_signal', side_effect=RuntimeError(f'x {FAKE_TOKEN}')):
                bad.on_signal(entry(rec()))
        self.assertNotIn('AAFake', '\n'.join(lg.output))

    def test_real_transport_gate(self):
        self.assertIsNone(build_transport({'enabled': True}, env={}))
        self.assertIsNone(build_transport({'enabled': False}, env={'MSAS_TELEGRAM_BOT_TOKEN': FAKE_TOKEN}))
        self.assertIsInstance(build_transport({'enabled': True}, env={'MSAS_TELEGRAM_BOT_TOKEN': FAKE_TOKEN}), TelegramTransport)

    def test_telegram_classification_offline(self):
        def mk(status, body):
            return TelegramTransport(FAKE_TOKEN, fetch=lambda u, d, t: (status, json.dumps(body).encode()))
        ok = mk(200, {'ok': True, 'result': {'message_id': 77}})
        self.assertEqual(ok.send(1, 'hi', reply_to='5'), '77')
        for status, body, kind in [(429, {'description': 'x', 'parameters': {'retry_after': 3}}, 'rate_limited'),
                                   (403, {'description': 'blocked'}, 'blocked'),
                                   (400, {'description': 'Bad Request: chat not found'}, 'dead'),
                                   (502, {}, 'retry')]:
            with self.assertRaises(TransportError) as cm:
                mk(status, body).send(1, 'hi')
            self.assertEqual(cm.exception.kind, kind)

    def test_attach_wires_listener_and_worker(self):
        mgr = mock.Mock(signal_listeners=[])
        self.assertIsNone(attach(mgr, {'notifications': {'enabled': False}}, self.db))
        n = attach(mgr, {'notifications': {'enabled': True, 'telegram': {'enabled': False}}}, self.db, transport=self.tx)
        self.addCleanup(n.stop)
        self.assertEqual(mgr.signal_listeners, [n.on_signal])
        n.destinations.upsert(9, 'u')
        mgr.signal_listeners[0](entry(rec(close_ms=int(__import__('time').time() * 1000))))
        for _ in range(100):
            if self.tx.calls:
                break
            threading.Event().wait(0.05)
        self.assertEqual(len(self.tx.calls), 1)
        n.stop()
        self.assertFalse(n.thread.is_alive())


class PairingTests(Base):
    def setUp(self):
        super().setUp()
        self.dest = Destinations(self.db, self.clock, {})
        self.pair = Pairing(self.db, self.dest, self.clock)
        self.bot = BotCommands(self.dest, self.pair, self.tx)

    def test_code_hashed_single_use_expiry(self):
        code = self.pair.create('u1')
        self.assertEqual(len(code), 8)
        stored = self.db.query('SELECT code_hash FROM notify_pairing')[0][0]
        self.assertNotEqual(stored, code)
        self.assertEqual(stored, hashlib.sha256(code.encode()).hexdigest())
        self.assertEqual(self.pair.redeem(code.lower(), 42), 'telegram:42')
        self.assertIsNone(self.pair.redeem(code, 43))          # single use
        old = self.pair.create('u1')
        self.clock.t += 600_001
        self.assertIsNone(self.pair.redeem(old, 44))           # expired
        self.assertIsNone(self.dest.get('telegram:44'))

    def test_allowlist(self):
        d = Destinations(self.db, self.clock, {}, allowlist=['7'])
        p = Pairing(self.db, d, self.clock)
        code = p.create('u1')
        self.assertIsNone(p.redeem(code, 8))
        self.assertEqual(p.redeem(code, 7), 'telegram:7')       # code not burned by the refused attempt

    def test_commands_and_unknown_chat(self):
        up = lambda cid, text: self.bot.handle_update({'update_id': 1, 'message': {'chat': {'id': cid}, 'text': text}})  # noqa: E731
        self.assertIsNone(up(99, '/status'))
        self.assertIsNone(up(99, '/watchlist'))
        self.assertIsNone(up(99, 'hello'))
        self.assertEqual(self.tx.calls, [])                     # unknown chat: total silence
        self.assertIn('Invalid', up(99, '/start BADCODE'))
        code = self.pair.create('u1')
        self.assertIn('Linked', up(99, f'/start {code}'))
        self.assertIn('ACTIVE', up(99, '/status'))
        self.assertIn('all series', up(99, '/watchlist'))
        self.assertIsNone(up(99, '/buy BTC'))                   # no trading commands

    def test_unlink_revokes(self):
        self.dest.upsert(5, 'u1')
        self.dest.unlink('telegram:5')
        self.assertEqual(self.dest.active(), [])
        self.assertIsNone(self.bot.handle_update({'update_id': 1, 'message': {'chat': {'id': 5}, 'text': '/status'}}))

    def test_poll_loop_fake_updates(self):
        code = self.pair.create('u1')
        self.tx.updates = [{'update_id': 10, 'message': {'chat': {'id': 3}, 'text': f'/start {code}'}}]
        stop = threading.Event()
        real = self.tx.get_updates

        def gu(offset=None, timeout=0):
            out = real(offset, timeout)
            if not out:
                stop.set()
            return out
        self.tx.get_updates = gu
        poll_loop(self.bot, self.tx, stop, timeout=0)
        self.assertIsNotNone(self.dest.get('telegram:3'))


class ApnsTests(Base):
    def test_register_invalid_cleanup(self):
        reg = DeviceRegistry(self.db, FakeAPNs(invalid_tokens={'tokB'}), clock=self.clock)
        reg.register('u1', 'd1', 'tokA')
        reg.register('u1', 'd2', 'tokB')
        self.assertNotIn('tokA', str(self.db.query('SELECT * FROM devices')))  # raw token never stored
        out = reg.push('u1', {'alert': 'x'})
        self.assertEqual(out, {'d1': 'accepted', 'd2': 'removed_invalid'})
        self.assertEqual(len(self.db.query('SELECT 1 FROM devices')), 1)


class LatencyTests(Base):
    def test_enqueue_to_ack_p95(self):
        import time
        lat = []
        starts = {}
        tx = FakeTransport()
        orig_send = tx.send

        def send(chat_id, text, reply_to=None, parse_mode=None):
            ref = orig_send(chat_id, text, reply_to, parse_mode)
            lat.append((time.perf_counter() - starts[text.split()[2]]) * 1000)
            return ref
        tx.send = send
        self.dest = Destinations(self.db, lambda: int(time.time() * 1000), {})
        self.dest.upsert(1, 'u')
        n = Notifier(self.db, tx, self.dest, rate_per_chat_per_sec=0)
        now = int(time.time() * 1000)
        recs = [rec(close_ms=now, rid='n_%020x' % (900000 + i)) for i in range(1000)]
        for r in recs:
            r['text']['en']['long'] = f"EN long {r['id']} x"
            starts[r['id']] = time.perf_counter()
            n.on_signal(entry(r))
            n.run_once()
        self.assertGreaterEqual(len(lat), 1000)
        lat.sort()
        p50, p95 = lat[len(lat) // 2], lat[int(len(lat) * 0.95)]
        print(f'\nenqueue->fake-ack over {len(lat)} sends (1 chat, steady state, durable SQLite): p50={p50:.1f} ms p95={p95:.1f} ms')
        self.assertLess(p95, 2000)


if __name__ == '__main__':
    unittest.main()
