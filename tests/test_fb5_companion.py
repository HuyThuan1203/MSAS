"""Feedback 5 F4b: closed M15 candles next to a live chart (LiveManager.companion, GET /api/live/companion). Offline: a fake exchange with its own clock."""
import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from threading import Thread
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / p) for p in ('tests', 'app', '.')]
from market_gateway import manager as M  # noqa: E402
from market_gateway.adapters import BinanceSpot, ProviderError  # noqa: E402
from test_live_gateway import M1, T0, FakeExchange, manager  # noqa: E402

M15, DAY = 15 * M1, 1440 * M1
SIZES = {'1m': 1, '5m': 5, '15m': 15, '30m': 30, '1h': 60, '4h': 240}


def bar15(k):
    """The M15 candle number k since 1970: open, high, low, close."""
    p = 100 + k * 37 % 50 / 10
    return p, p + 1 + k % 7 / 10, p - 1 - k % 5 / 10, p + .2


class Market(FakeExchange):
    """A market without a beginning. Every minute exists; the M15 high is made in minute 4 and the low in minute 9 of its quarter hour."""
    fixes: dict = {}

    def minute(self, t):
        k = t // M15
        o, h, lo, c = self.fixes.get(k * M15) or bar15(k)
        m = t % M15 // M1
        return o if m == 0 else c, h if m == 4 else max(o, c), lo if m == 9 else min(o, c), c

    def __call__(self, url, timeout):
        u = urllib.parse.urlsplit(url)
        q = dict(urllib.parse.parse_qsl(u.query))
        if u.path != '/api/v3/klines':
            return super().__call__(url, timeout)
        self.calls.append(url)
        if u.netloc in self.down or 'm15' in self.down and q['interval'] == '15m':
            raise ProviderError('HTTP 503 from ' + u.netloc, status=503)
        size, limit = SIZES[q['interval']] * M1, int(q['limit'])
        head = self.now // size * size
        first = -(-int(q['startTime']) // size) * size if q.get('startTime') else head - (limit - 1) * size
        out = []
        for t in range(first, min(head, first + (limit - 1) * size) + 1, size):
            ms = [self.minute(x) for x in range(t, min(t + size, self.now + M1), M1)] or [self.minute(t)]
            out.append([t, str(ms[0][0]), str(max(x[1] for x in ms)), str(min(x[2] for x in ms)), str(ms[-1][3]), '1', t + size - 1, '0', 1, '0', '0', '0'])
        return out

    def asked(self, interval='15m'):
        return sum('klines' in c and f'interval={interval}&' in c + '&' for c in self.calls)


class Companion(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.fx = Market()
        self.fx.now = T0 + 10 * DAY + 3 * M15 + 5 * M1                      # 00:50 UTC, five minutes into a quarter hour
        self.m = manager(self.tmp.name, self.fx)
        self.addCleanup(self.m.stop)
        self.s = self.m.subscribe('binance', 'BTCUSDT', 'M1')
        self.s.step()
        self.clock = 1000.0
        p = mock.patch.object(M.time, 'monotonic', lambda: self.clock)
        p.start()
        self.addCleanup(p.stop)
        self.end = T0 + 10 * DAY + 3 * M15

    def later(self, ms):
        self.fx.now += ms
        self.clock += ms / 1000

    def test_eight_days_of_closed_candles_and_nothing_else(self):
        before = list(self.m.series)
        c = self.m.companion(self.s.id)
        self.assertEqual([r[0] for r in c['rows']], list(range(self.end - 8 * DAY, self.end, M15)), 'the forming candle is not in it')
        for t, h, lo in c['rows']:
            self.assertEqual((h, lo), bar15(t // M15)[1:3])
        self.assertEqual({k: c[k] for k in ('provider', 'symbol', 'timeframe', 'end', 'stale', 'error', 'next_ms')},
                         {'provider': 'binance', 'symbol': 'BTCUSDT', 'timeframe': 'M15', 'end': None, 'stale': False, 'error': '', 'next_ms': 10 * M1})
        self.assertEqual(list(self.m.series), before, 'no subscription: no worker, no alerts')

    def test_the_venue_is_asked_once_per_closed_candle_for_all_charts(self):
        other = self.m.subscribe('binance', 'BTCUSDT', 'H4')
        got = []
        jobs = [Thread(target=lambda k=k: got.append(self.m.companion(k))) for k in (self.s.id, other.id) * 6]
        for j in jobs:
            j.start()
        for j in jobs:
            j.join()
        self.assertEqual((len(got), self.fx.asked()), (12, 1))
        self.assertTrue(all(g == got[0] for g in got))
        self.later(9 * M1)
        self.assertEqual(self.m.companion(self.s.id)['next_ms'], M1)
        self.assertEqual(self.fx.asked(), 1)
        self.later(M1)
        self.assertEqual(self.m.companion(self.s.id)['rows'][-1][0], self.end)
        self.assertEqual(self.fx.asked(), 2)

    def test_a_correction_of_the_venue_arrives_with_the_next_candle(self):
        self.m.companion(self.s.id)
        self.fx.fixes = {self.end - M15: (100, 150, 50, 100)}
        self.later(10 * M1)
        self.assertEqual(self.m.companion(self.s.id)['rows'][-2], [self.end - M15, 150.0, 50.0])

    def test_an_error_keeps_the_last_good_candles_and_waits_longer_each_time(self):
        good = self.m.companion(self.s.id)['rows']
        self.fx.down = {'m15': 1}
        self.later(10 * M1)
        waits = []
        for _ in range(8):
            c = self.m.companion(self.s.id)
            self.assertEqual((c['stale'], c['rows'] == good), (True, True))
            self.assertIn('503', c['error'])
            asked = self.fx.asked()
            self.m.companion(self.s.id)
            self.assertEqual(self.fx.asked(), asked, 'no second question before the time is up')
            waits.append(round(c['next_ms'] / 1000))
            self.later(c['next_ms'] + 1)
        self.assertEqual(waits, [15, 30, 60, 120, 240, 480, 900, 900])
        self.fx.down = {}
        c = self.m.companion(self.s.id)
        self.assertEqual((c['stale'], c['error'], c['rows'][-1][0]), (False, '', self.fx.now // M15 * M15 - M15))

    def test_retry_after_is_respected(self):
        with mock.patch.object(BinanceSpot, 'klines', side_effect=ProviderError('limit', retry_after=70)):
            c = self.m.companion(self.s.id)
        self.assertEqual((c['rows'], c['stale'], c['next_ms']), ([], True, 70000))

    def test_a_late_candle_is_asked_for_again(self):
        real = BinanceSpot.klines
        with mock.patch.object(BinanceSpot, 'klines', lambda *a, **k: real(*a, **k)[:-2]):
            c = self.m.companion(self.s.id)
        self.assertEqual((c['stale'], c['rows'][-1][0], c['next_ms']), (True, self.end - 2 * M15, 15000))
        self.assertEqual(self.m.companion(self.s.id)['stale'], True, 'not before the time is up')
        self.later(15000)
        self.assertEqual(self.m.companion(self.s.id)['rows'][-1][0], self.end - M15)
        self.assertEqual(self.m.companion(self.s.id)['stale'], False)

    def test_small_pages(self):
        with mock.patch.object(BinanceSpot, 'max_limit', 100):                # OKX
            c = self.m.companion(self.s.id)
        self.assertEqual([r[0] for r in c['rows']], list(range(self.end - 8 * DAY, self.end, M15)))
        self.assertEqual(self.fx.asked(), 8)

    def test_a_block_of_the_past_is_asked_for_once(self):
        end = T0 // M.COMPANION_GRID * M.COMPANION_GRID
        c = self.m.companion(self.s.id, end)
        self.assertEqual(([r[0] for r in c['rows']], c['next_ms'], c['end']), (list(range(end - 8 * DAY, end, M15)), None, end))
        self.later(3 * DAY)
        self.m.companion(self.s.id, end)
        self.assertEqual(self.fx.asked(), 1)

    def test_the_store_is_bounded_and_an_unknown_series_has_none(self):
        self.assertIsNone(self.m.companion('nope'))
        g = M.COMPANION_GRID
        with mock.patch.object(M, 'COMPANION_KEEP', 3):
            for i in range(1, 6):
                self.m.companion(self.s.id, T0 // g * g - i * g)
        self.assertEqual(len(self.m._companions), 3)


class Route(unittest.TestCase):
    def test_http(self):
        import server
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            fx = Market()
            fx.now = T0 + 5 * M1
            m = manager(tmp, fx)
            s = m.subscribe('binance', 'BTCUSDT', 'M1')
            s.step()
            http = server.Server(('127.0.0.1', 0), server.Handler)
            Thread(target=http.serve_forever, daemon=True).start()

            def get(q):
                try:
                    with urllib.request.urlopen(f'http://127.0.0.1:{http.server_port}/api/live/companion?{q}', timeout=10) as r:
                        return r.status, json.loads(r.read())
                except urllib.error.HTTPError as e:
                    return e.code, json.loads(e.read())
            try:
                with mock.patch.object(server, 'LIVE', m), mock.patch.object(server, 'time', mock.Mock(time=lambda: T0 / 1000)):
                    sub = 'subscription_id=' + urllib.parse.quote(s.id)
                    code, body = get(sub)
                    self.assertEqual((code, len(body['rows']), body['rows'][-1][0], body['stale']), (200, 768, T0 - M15, False))
                    end = T0 // M.COMPANION_GRID * M.COMPANION_GRID - M.COMPANION_GRID
                    self.assertEqual(get(f'{sub}&end={end}')[1]['rows'][-1][0], end - M15)
                    for bad in (end + 1, -end, 0, 'x', '1' * 20, '%D9%A3', end + 3 * M.COMPANION_GRID, end - 140 * M.COMPANION_GRID):   # the last two: the future, too old
                        self.assertEqual(get(f'{sub}&end={bad}')[0], 422, bad)
                    self.assertEqual(get('subscription_id=nope')[0], 404)
                    self.assertGreaterEqual(get('')[0], 400)
                    fx.down = {'m15': 1}
                    fx.now += M15
                    code, body = get(sub)
                    self.assertEqual((code, len(body['rows'])), (200, 768), 'a failing venue is no failing request')
            finally:
                http.shutdown()
                http.server_close()
                m.stop()


if __name__ == '__main__':
    unittest.main()
