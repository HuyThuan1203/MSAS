"""Offline REST fixtures through the real live manager and revision/event path."""
import tempfile
import unittest
import urllib.error
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from test_live_gateway import T0, M1, manager, drain
from market_gateway import adapters as A


class Venue:
    def __init__(self):
        self.now = T0 + 3 * M1 + 3000
        self.indices = [0, 2, 3]
        self.calls = []
        self.close = 10

    def __call__(self, url, timeout):
        self.calls.append(url)
        path = urlsplit(url).path
        if path.endswith(('/time', '/Time')):
            return {'retCode': 0, 'time': self.now, 'serverTime': self.now,
                    'result': {'unixtime': self.now // 1000}, 'epochSeconds': str(self.now // 1000),
                    'data': [{'ts': str(self.now)}]}
        rows = [[T0 + M1 * i, 10, 12, 8, self.close if i == 0 else 11, None] for i in self.indices]
        if 'history-candles' in path:
            return {'code': '0', 'data': [[*r, '0', '0', '0' if r == rows[-1] else '1']
                                          for r in reversed(rows)]}
        if path.endswith('/OHLC'):
            return {'error': [], 'result': {'last': 0, 'XXBTZUSD':
                    [[r[0] // 1000, *r[1:5], '10', r[5], 1] for r in rows]}}
        if path.endswith('/candles'):
            return {'candles': [dict(start=str(r[0] // 1000), open=r[1], high=r[2], low=r[3], close=r[4])
                                for r in reversed(rows)]}
        if path == '/v5/market/kline':
            return {'retCode': 0, 'result': {'list': list(reversed(rows))}}
        if path == '/fapi/v1/klines':
            return rows
        raise AssertionError(path)


class TestProviders(unittest.TestCase):
    def test_opt_in_only(self):
        with tempfile.TemporaryDirectory() as root:
            m = manager(root, Venue())
            for key in A.EXTRA_PROVIDERS:
                with self.assertRaises(ValueError):
                    m.subscribe(key, 'BTCUSDT', 'M1')
            with self.assertRaises(ValueError):
                manager(root, Venue(), additional_providers=['unknown'])

    def test_all_new_venues(self):
        for name, cls in A.EXTRA_PROVIDERS.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as root:
                fx = Venue()
                m = manager(root, fx, additional_providers=[name])
                symbol = cls.symbols[0]
                with self.assertRaises(A.ProviderError):
                    m.subscribe(name, 'BAD', 'M1')
                with self.assertRaises(ValueError):
                    m.subscribe(name, symbol, 'MN1')
                self.assertFalse(fx.calls)
                s = m.subscribe(name, symbol, 'M1')
                self.assertIs(s, m.subscribe(name, symbol, 'M1'))
                self.assertIn(cls.feed, s.lineage_id)
                self.assertFalse(s._fallback('test'))
                s.step()
                self.assertEqual(len(s.candles), 2, s.detail)
                self.assertEqual(s.gaps, 1)
                self.assertIsNone(s.candles[0]['volume'])
                self.assertEqual(s.partial['open_ms'], T0 + 3 * M1)
                q = s.listen(None).queue
                fx.indices = [0, 1, 2, 3]
                s.step()
                self.assertEqual(s.gaps, 0)
                self.assertIn('history.reset', [e['type'] for e in drain(q)])
                fx.close = 11
                s.step()
                s.step()
                self.assertEqual([e['type'] for e in drain(q)].count('candle.corrected'), 1)
                params = parse_qs(urlsplit(fx.calls[-1]).query)
                if name == 'kraken':
                    self.assertEqual(params['pair'], ['XBTUSD'])
                    self.assertEqual(params['since'], [str(T0 // 1000)])
                elif name == 'coinbase':
                    self.assertIn('/BTC-USD/', fx.calls[-1])
                    self.assertEqual(params['start'], [str(T0 // 1000)])
                elif name == 'okx':
                    self.assertEqual(params['instId'], ['BTC-USDT'])
                    self.assertEqual(params['before'], [str(T0 - 1)])
                elif name == 'bybit_linear':
                    self.assertEqual(params['category'], ['linear'])
                    self.assertEqual(params['start'], [str(T0)])
                else:
                    self.assertIn('fapi.binance.com', fx.calls[-1])
                    self.assertEqual(params['startTime'], [str(T0)])
                with patch.object(s.provider, 'fetch', side_effect=A.ProviderError('down', status=503)):
                    s.step(); s.step()       # the first transient failure is retried quietly
                    self.assertEqual(s.status, 'reconnecting')
                fx.indices.append(4)
                fx.now += M1
                s.step()
                self.assertEqual(len(s.candles), 4)
                self.assertEqual(s.status, 'live')

    def test_exchange_flag_overrides_elapsed_clock(self):
        for cls in (A.KrakenSpot, A.OKXSpot):
            bars = cls(fetch=Venue()).klines(cls.symbols[0], 'M1', 10, now_ms=T0 + M1 * 5)
            self.assertFalse(bars[-1].closed)

    def test_conflicting_rows_and_nonfinite(self):
        row = [T0, 10, 12, 8, 11, None]
        self.assertEqual(len(A.Provider._parse([row, row], 'M1', T0)), 1)
        for other in [row[:4] + [10, None], row[:5] + ['inf']]:
            with self.assertRaises(A.ProviderError):
                A.Provider._parse([row, other], 'M1', T0)

    def test_malformed_fields_are_redacted(self):
        for value in ['private', T0 + 1]:
            with self.assertRaises(A.ProviderError) as caught:
                A.Provider._parse([[value, 10, 12, 8, 11, None]], 'M1', T0)
            self.assertNotIn('private', str(caught.exception))

    def test_http_status_and_redaction(self):
        for status in (400, 429, 503):
            err = urllib.error.HTTPError('https://example.invalid/', status, 'private',
                                         {'Retry-After': '31'}, None)
            with patch('urllib.request.urlopen', side_effect=err), patch.dict(A._slots, {}), \
                    patch.dict(A._cooldown, {}), self.assertRaises(A.ProviderError) as caught:
                A.http_get_json('https://example.invalid/?secret=private', 2)
            self.assertEqual(caught.exception.permanent, status == 400)
            self.assertEqual(caught.exception.retry_after, 31)
            self.assertNotIn('private', str(caught.exception))
