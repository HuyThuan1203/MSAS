"""Provider adapters: transport + parsing only (no engine access).

Closed-candle rule: a candle is CLOSED only when the provider's own server
clock is at or past the candle's exclusive end. Local clocks are never used to
finalize a candle. Hosts are fixed per adapter; only an allow-listed symbol
pattern is interpolated into the query (no user-supplied URLs).
"""
from __future__ import annotations

import json
import math
import time
import threading
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, replace
from typing import Callable

from . import timeframes as T

SYMBOL = re.compile(r'^[A-Z0-9]{2,20}$')


class ProviderError(Exception):
    """``permanent`` = entitlement/region/symbol problem: retrying the same
    provider will not help, so the manager may fall back immediately."""

    def __init__(self, message: str, permanent: bool = False, status: int | None = None, retry_after: float = 0):
        super().__init__(message)
        self.permanent = permanent
        self.status = status
        self.retry_after = retry_after


@dataclass(frozen=True)
class Bar:
    open_ms: int
    open: float
    high: float
    low: float
    close: float
    volume: float | None
    closed: bool


# Shared across all series in one runtime. Pace new venues conservatively.
_SPACING = {'api.kraken.com': 1.5, 'api.coinbase.com': .51, 'www.okx.com': .26,
            'fapi.binance.com': .21, 'api.bybit.com': .025, 'api.binance.com': .04}
_slots = {}
_guard = threading.Lock()


def _reserve(host, timeout):
    with _guard:
        now = time.monotonic()
        delay = max(0., _slots.get(host, 0.) - now)
        if delay > timeout:
            raise ProviderError('Provider cooldown', retry_after=delay)
        _slots[host] = now + delay + _SPACING.get(host, 0)
    if delay:
        time.sleep(delay)
    with _guard:
        remaining = _cooldown.get(host, 0.) - time.monotonic()
        if remaining > 0:
            raise ProviderError('Provider cooldown', retry_after=remaining)


_cooldown = {}


def _retry_after(value):
    try:
        seconds = float(value) if value.isdigit() else parsedate_to_datetime(value).timestamp() - time.time()
        return max(0., seconds) if math.isfinite(seconds) else 0.
    except (ValueError, OverflowError, TypeError, AttributeError):
        return 0.


def http_get_json(url: str, timeout: float) -> object:
    host = urllib.parse.urlsplit(url).hostname
    _reserve(host, timeout)
    req = urllib.request.Request(url, headers={'Cache-Control': 'no-cache', 'User-Agent': 'msas-market-gateway/1.0', 'Accept': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        # 429/418 rate limit and 5xx are transient; other 4xx (incl. 451
        # restricted region, 400 bad symbol) are permanent for this provider.
        transient = exc.code in (418, 429) or exc.code >= 500
        retry = _retry_after((exc.headers or {}).get('Retry-After', ''))
        if host == 'api.bybit.com' and exc.code == 403:
            retry = max(retry, 600)
        if retry:
            with _guard:
                _cooldown[host] = max(_cooldown.get(host, 0.), time.monotonic() + retry)
                _slots[host] = max(_slots.get(host, 0.), _cooldown[host])
        raise ProviderError(f'HTTP {exc.code} from {host}', permanent=not transient,
                            status=exc.code, retry_after=retry) from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise ProviderError(f'Network error: {type(exc).__name__}') from None


# ---- native final promotion (I10; docs/v7/PROVIDER_MATRIX.md) -------------------------------------------
# A venue's own closed flag may publish `final_native` only after it matched the settled REST kline for
# NATIVE_FINAL_MIN_EQUAL consecutive finals with zero corrections, per venue AND market (the provider id encodes
# both). Everything else keeps finals on the REST settle rule; REST reconcile stays on for every provider.
# `waiver` marks a promotion that predates the rule: it is honoured unless `realtime.strict_native_final` is on.
# Long-run parity (3 h per series, 24 h rotation) is lane G7's job; this table only records what was measured.
NATIVE_FINAL_MIN_EQUAL = 30
NATIVE_FINAL_EVIDENCE = {
    'binance': {'compared': 20, 'consecutive_equal': 20, 'corrections': 0, 'missing_reference': 0,
                'waiver': 'V7.0 shipped native final with 20/20 (20 min); below the 30 threshold until G7 confirms',
                'source': 'docs/v7/PROVIDER_MATRIX.md'},
    'binance_usdm': {'compared': 30, 'consecutive_equal': 30, 'corrections': 0, 'missing_reference': 0,
                     'waiver': None, 'source': 'docs/v7/PROVIDER_MATRIX.md (2 x 15 min, 2026-12-15)'},
    'okx': {'compared': 8, 'consecutive_equal': 8, 'corrections': 0, 'missing_reference': 0,
            'waiver': None, 'source': 'docs/v7/PROVIDER_MATRIX.md (8 min): too few, stays REST-final'},
}


def native_final_status(provider_id: str, minimum: int = NATIVE_FINAL_MIN_EQUAL) -> dict:
    ev = NATIVE_FINAL_EVIDENCE.get(provider_id)
    if ev is None:
        return {'provider': provider_id, 'evidence': None, 'minimum_equal': minimum, 'eligible': False,
                'waived': False, 'reason': 'no parity evidence recorded'}
    ok = ev['consecutive_equal'] >= minimum and ev['corrections'] == 0
    return {'provider': provider_id, 'evidence': dict(ev), 'minimum_equal': minimum, 'eligible': ok,
            'waived': (not ok) and bool(ev.get('waiver')),
            'reason': 'meets the promotion rule' if ok else (ev.get('waiver') or 'below the promotion threshold')}


def native_final_allowed(provider, strict: bool = False) -> bool:
    """True when the stream's closed flag may publish finals for this provider (flag AND evidence)."""
    if not getattr(provider, 'ws_native_final', False):
        return False
    st = native_final_status(provider.id)
    return st['eligible'] or (st['waived'] and not strict)


_RFC3339 = re.compile(r'(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(?:\.(\d+))?Z')


def rfc3339_ms(value) -> int | None:
    """'2026-12-15T18:17:00.123456789Z' -> epoch ms (fraction truncated); None when it is not that exact UTC form."""
    m = _RFC3339.fullmatch(str(value))
    if not m:
        return None
    try:
        y, mo, d, h, mi, s = map(int, m.groups()[:6])
        return int(datetime(y, mo, d, h, mi, s, tzinfo=timezone.utc).timestamp()) * 1000 + \
            int((m.group(7) or '0')[:3].ljust(3, '0'))
    except ValueError:
        return None


class SubscribeByMessage:
    """Venues that subscribe with a message after the upgrade (everything except Binance) open one fixed URL."""

    def ws_open_url(self, streams) -> str:
        return self.ws_url


class Provider:
    feed = 'spot'
    symbols = ()
    id = ''
    name = ''
    venue = ''
    base = ''
    intervals: dict[str, str] = {}
    max_limit = 1000
    ws_url = None   # V7: set by adapters that implement ws_streams/ws_parse
    ws_native_final = False
    # V7.1 venue limits honoured by StreamHub (docs/v7/PROVIDER_MATRIX.md has the source of each number)
    ws_ping_text = None               # application-level keepalive text sent after an idle interval
    ws_min_reconnect_s = 0.0          # floor between two connection attempts
    ws_max_connects_per_10min = 0     # rolling connect budget (0 = not limited by us)
    ws_forming_only = False           # True: the stream carries no closed flag, so it can never publish a final
    # REST klines keep aggregating trades for a moment after the candle end:
    # a bar is final only when the provider clock is >= end + this (measured
    # per venue, docs/live/V6_FINALITY.md). Overridable: realtime.finality_settle_ms.
    finality_settle_ms = 0

    def __init__(self, fetch: Callable[[str, float], object] = http_get_json, timeout: float = 10):
        self.fetch = fetch
        self.timeout = timeout
        self.ws_stats: dict[str, int] = {}   # per hub instance: frames dropped/rejected, shown in StreamHub.status()

    def ws_count(self, key: str) -> None:
        self.ws_stats[key] = self.ws_stats.get(key, 0) + 1

    def ws_bar(self, tf_interval: str, start_ms: int, o, h, l, c, v, closed: bool) -> 'Bar | None':
        """Validated stream bar or None (dropped and counted). A malformed number raises ProviderError upstream;
        a well-formed but impossible candle (NaN, high < low, negative volume) is never forwarded."""
        tf = next((k for k, val in self.intervals.items() if val == tf_interval), None)
        if tf is None:
            raise ProviderError('Unsupported interval')
        if tf in T.FIXED_MS and (start_ms - (4 * T.FIXED_MS['D1'] if tf == 'W1' else 0)) % T.FIXED_MS[tf]:
            raise ProviderError('Misaligned candle timestamp')
        vals = (o, h, l, c)
        if not (all(math.isfinite(x) and x > 0 for x in vals) and (v is None or math.isfinite(v) and v >= 0)
                and l <= min(o, c) <= max(o, c) <= h):
            self.ws_count('invalid_ohlc')
            return None
        return Bar(start_ms, o, h, l, c, v, closed)

    def capabilities(self) -> dict:
        return {'id': self.id, 'name': self.name, 'venue': self.venue, 'asset_class': 'crypto_' + self.feed,
                'symbols': list(self.symbols), 'transport': 'REST', 'stream': 'WS' if self.ws_url else None,
                'max_page': self.max_limit,
                'price_basis': 'last_trade', 'volume_kind': 'base_asset_traded', 'calendar': 'crypto_24_7',
                'timeframes': [tf for tf in T.TIMEFRAMES if tf in self.intervals], 'required_secrets': []}

    def _get(self, path: str, params: dict) -> object:
        return self.fetch(self.base + path + '?' + urllib.parse.urlencode(params), self.timeout)

    def check_symbol(self, symbol: str) -> str:
        symbol = str(symbol).upper()
        if not SYMBOL.fullmatch(symbol) or (self.symbols and symbol not in self.symbols):
            raise ProviderError('Invalid symbol for this provider', permanent=True)
        return symbol

    def interval(self, tf):
        if tf not in self.intervals:
            raise ProviderError('Unsupported interval', permanent=True)
        return self.intervals[tf]

    def server_time_ms(self) -> int:
        raise NotImplementedError

    def klines(self, symbol: str, tf: str, limit: int, start_ms: int | None = None,
               now_ms: int | None = None) -> list[Bar]:
        """Bars ascending. ``closed`` is decided with a provider clock sampled
        BEFORE the bars were fetched (``now_ms``, else fetched first): a later
        clock must never finalize an earlier, possibly partial snapshot."""
        raise NotImplementedError

    @staticmethod
    def _parse(rows, tf: str, now: int) -> list[Bar]:
        try:
            bars = [Bar(int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), None if r[5] is None else float(r[5]),
                        now >= T.end_ms(tf, int(r[0]))) for r in rows]
        except (TypeError, ValueError, IndexError, KeyError, OverflowError, OSError):
            raise ProviderError('Malformed kline payload') from None
        unique = {}
        for bar in bars:
            if tf in T.FIXED_MS:
                origin = 4 * T.FIXED_MS['D1'] if tf == 'W1' else 0  # Monday UTC
                if (bar.open_ms - origin) % T.FIXED_MS[tf]:
                    raise ProviderError('Misaligned candle timestamp')
            # A non-finite or inconsistent row is NOT a reason to reject the whole page: the manager quarantines it
            # (valid_ohlc), so the other rows of the page still count and the bad candle stays a visible hole.
            if unique.setdefault(bar.open_ms, bar) != bar:
                raise ProviderError('Conflicting duplicates within one provider page')
        return sorted(unique.values(), key=lambda b: b.open_ms)


class BinanceSpot(Provider):
    prefix = '/api/v3'
    id, name, venue, base = 'binance', 'Binance Spot', 'BINANCE', 'https://api.binance.com'
    finality_settle_ms = 2000   # docs/live/V6_FINALITY.md
    intervals = {'M1': '1m', 'M3': '3m', 'M5': '5m', 'M15': '15m', 'M30': '30m', 'H1': '1h', 'H2': '2h',
                 'H4': '4h', 'H6': '6h', 'H12': '12h', 'D1': '1d', 'W1': '1w', 'MN1': '1M'}

    def server_time_ms(self) -> int:
        try:
            return int(self._get(self.prefix + '/time', {})['serverTime'])
        except (TypeError, KeyError, ValueError, OverflowError):
            raise ProviderError('Malformed time payload') from None

    def klines(self, symbol, tf, limit, start_ms=None, now_ms=None):
        params = {'symbol': self.check_symbol(symbol), 'interval': self.interval(tf),
                  'limit': max(1, min(self.max_limit, int(limit)))}
        if start_ms is not None:
            params['startTime'] = int(start_ms)   # oldest-first from startTime
        now = self.server_time_ms() if now_ms is None else int(now_ms)
        rows = self._get(self.prefix + '/klines', params)
        # [openTime, open, high, low, close, volume, closeTime, ...]
        return self._parse(rows if isinstance(rows, list) else None, tf, now)

    # ---- V7 WebSocket (market data only, no auth) -------------------------
    # Combined stream: {"stream": "...", "data": {...}}. kline k.x is the
    # venue's own final flag; aggTrade is every trade (forming path only).
    ws_url = 'wss://stream.binance.com:9443/stream'
    ws_native_final = True   # k.x; equality with the settled REST kline is probed (docs/v7/PROVIDER_MATRIX.md)

    def ws_streams(self, symbol: str, tf: str) -> list[str]:
        s = self.check_symbol(symbol).lower()
        return [f'{s}@kline_{self.interval(tf)}', f'{s}@aggTrade']

    def ws_subscribe(self, streams: list[str], req_id: int) -> str:
        return json.dumps({'method': 'SUBSCRIBE', 'params': streams, 'id': req_id})

    def ws_unsubscribe(self, streams: list[str], req_id: int) -> str:
        return json.dumps({'method': 'UNSUBSCRIBE', 'params': streams, 'id': req_id})

    def ws_parse(self, text: str):
        """-> (stream, kind, payload) or None. kind 'kline': (Bar, E); 'trade': (T, price, E)."""
        try:
            msg = json.loads(text)
            stream, d = msg.get('stream'), msg.get('data')
            if not stream or not isinstance(d, dict):
                return None                      # subscribe acks, unknown frames
            if d.get('e') == 'kline':
                k = d['k']
                bar = Bar(int(k['t']), float(k['o']), float(k['h']), float(k['l']), float(k['c']), float(k['v']),
                          bool(k['x']))
                return stream, 'kline', (bar, int(d['E']))
            if d.get('e') == 'aggTrade':
                return stream, 'trade', (int(d['T']), float(d['p']), int(d['E']))
        except (TypeError, KeyError, ValueError, OverflowError):
            raise ProviderError('Malformed stream payload') from None
        return None


class BybitSpot(SubscribeByMessage, Provider):
    category = 'spot'
    id, name, venue, base = 'bybit', 'Bybit Spot', 'BYBIT', 'https://api.bybit.com'
    finality_settle_ms = 1500   # docs/live/V6_FINALITY.md
    intervals = {'M1': '1', 'M3': '3', 'M5': '5', 'M15': '15', 'M30': '30', 'H1': '60', 'H2': '120',
                 'H4': '240', 'H6': '360', 'H12': '720', 'D1': 'D', 'W1': 'W', 'MN1': 'M'}

    def _check(self, body):
        if not isinstance(body, dict) or body.get('retCode') != 0:
            code = body.get('retCode') if isinstance(body, dict) else None
            raise ProviderError('Bybit request rejected', permanent=code in (10001, 10003, 10005))
        return body

    def server_time_ms(self) -> int:
        body = self._check(self._get('/v5/market/time', {}))
        try:
            return int(body.get('time') or int(body['result']['timeNano']) // 1_000_000)
        except (TypeError, KeyError, ValueError, OverflowError):
            raise ProviderError('Malformed time payload') from None

    # ---- V7.1 WebSocket (I23). Source: https://bybit-exchange.github.io/docs/v5/ws/connect and
    # .../websocket/public/kline, .../public/trade (read 2026-12-16). Public, no auth. Subscribe by message,
    # `{"op":"subscribe","args":["kline.1.BTCUSDT"]}`; spot allows <= 10 args per request; recommended ping every 20 s
    # `{"op":"ping"}`; idle connection cut after 10 min; < 500 connections / 5 min / domain. The kline topic pushes
    # every 1-60 s with `confirm` (true = closed). No stream final is used: a NEW adapter starts REST-final.
    ws_url = 'wss://stream.bybit.com/v5/public/spot'
    ws_ping_text = '{"op":"ping"}'
    ws_min_reconnect_s = 1.0
    ws_max_connects_per_10min = 100
    ws_args_per_request = 10

    def ws_streams(self, symbol, tf):
        s = self.check_symbol(symbol)
        return [f'kline.{self.interval(tf)}.{s}', f'publicTrade.{s}']

    def _ws_msgs(self, op, streams, req_id):
        n = self.ws_args_per_request
        return [json.dumps({'req_id': f'{req_id}.{i // n}', 'op': op, 'args': streams[i:i + n]})
                for i in range(0, len(streams), n)]

    def ws_initial(self, streams, req_id):
        return self._ws_msgs('subscribe', streams, req_id)

    def ws_subscribe(self, streams, req_id):
        return self._ws_msgs('subscribe', streams, req_id)

    def ws_unsubscribe(self, streams, req_id):
        return self._ws_msgs('unsubscribe', streams, req_id)

    def ws_parse(self, text):
        """-> (stream, kind, payload) or None. kline: (Bar, ts) with closed=False/True from `confirm`; trade: (T, p, ts)."""
        try:
            msg = json.loads(text)
            if not isinstance(msg, dict):
                raise ValueError('frame')
            topic = msg.get('topic')
            if topic is None:
                if msg.get('success') is False:
                    self.ws_count('rejected')          # failed subscribe / ping: REST keeps the series alive
                return None                            # acks, pong
            ts, rows = int(msg['ts']), msg['data']
            if topic.startswith('kline.'):
                _, interval, _symbol = topic.split('.')
                row = max(rows, key=lambda r: int(r['start']))
                if str(row['interval']) != interval or not isinstance(row['confirm'], bool):
                    raise ValueError('kline row')
                bar = self.ws_bar(interval, int(row['start']), float(row['open']), float(row['high']),
                                  float(row['low']), float(row['close']), float(row['volume']), row['confirm'])
                return None if bar is None else (topic, 'kline', (bar, ts))
            if topic.startswith('publicTrade.'):
                if not rows:
                    return None
                last = max(rows, key=lambda r: int(r['T']))
                return topic, 'trade', (int(last['T']), float(last['p']), ts)
        except (TypeError, KeyError, ValueError, OverflowError, AttributeError, IndexError):
            raise ProviderError('Malformed stream payload') from None
        return None

    def klines(self, symbol, tf, limit, start_ms=None, now_ms=None):
        params = {'category': self.category, 'symbol': self.check_symbol(symbol), 'interval': self.interval(tf),
                  'limit': max(1, min(self.max_limit, int(limit)))}
        if start_ms is not None:
            # Bybit returns the NEWEST `limit` bars inside [start, end]; bound the
            # window so a gap backfill gets the bars right after `start`.
            params['start'] = int(start_ms)
            if tf in T.FIXED_MS:
                params['end'] = int(start_ms) + params['limit'] * T.FIXED_MS[tf] - 1
        now = self.server_time_ms() if now_ms is None else int(now_ms)
        body = self._check(self._get('/v5/market/kline', params))
        # result.list: [startTime, open, high, low, close, volume, turnover], newest FIRST
        return self._parse((body.get('result') or {}).get('list'), tf, now)


class SimulatedFeed(Provider):
    """Offline test feed: deterministic SYNTHETIC candles with an accelerated
    server clock (``speed`` x real time). Not market data; only offered when
    realtime.simulator is true. Used to exercise the live UI without network."""
    id, name, venue, base = 'simulated', 'Simulated feed (synthetic, offline test)', 'SIM', 'sim://'
    intervals = {tf: tf for tf in ('M1', 'M5', 'M15')}
    speed = 30.0
    _epoch_real = None
    _epoch_server = None

    def capabilities(self) -> dict:
        cap = super().capabilities()
        cap.update(asset_class='synthetic', price_basis='synthetic', synthetic=True)
        return cap

    def server_time_ms(self) -> int:
        import time as _t
        cls = SimulatedFeed
        if cls._epoch_real is None:
            cls._epoch_real = _t.time()
            cls._epoch_server = int(cls._epoch_real * 1000) - 600 * 60_000  # 600 minutes of history
        return int(cls._epoch_server + (_t.time() - cls._epoch_real) * 1000 * self.speed)

    @staticmethod
    def _ohlc(open_ms: int, tf: str) -> tuple:
        import random as _r
        step = T.FIXED_MS[tf]
        n = open_ms // step
        rng = _r.Random(n * 7919 + len(tf))
        price = 100 + 8 * __import__('math').sin(n / 37) + 3 * __import__('math').sin(n / 7.3)
        o = round(price + rng.uniform(-0.6, 0.6), 2)
        c = round(price + rng.uniform(-1.4, 1.4), 2)
        h = round(max(o, c) + rng.uniform(0, 1.2), 2)
        l = round(min(o, c) - rng.uniform(0, 1.2), 2)
        return o, h, l, c, round(rng.uniform(1, 9), 3)

    def klines(self, symbol, tf, limit, start_ms=None, now_ms=None):
        self.check_symbol(symbol)
        now = self.server_time_ms() if now_ms is None else int(now_ms)
        step = T.FIXED_MS[T.check(tf)]
        cur = now // step * step
        opens = [cur - i * step for i in range(int(limit) - 1, -1, -1)]
        if start_ms is not None:
            first = -(-int(start_ms) // step) * step
            opens = [t for t in range(first, cur + step, step)][:int(limit)]
        bars = []
        for t in opens:
            o, h, l, c, v = self._ohlc(t, tf)
            closed = now >= T.end_ms(tf, t)
            if not closed:  # reveal the forming candle progressively, never its final values early
                f = (now - t) / step
                c = round(o + (c - o) * f, 2)
                h, l = max(o, c, o + (h - max(o, c)) * f), min(o, c, o - (min(o, c) - l) * f)
                v = round(v * f, 3)
            bars.append(Bar(t, o, h, l, c, v, closed))
        return bars


PROVIDERS = {cls.id: cls for cls in (BinanceSpot, BybitSpot, SimulatedFeed)}
REAL_PROVIDERS = ('binance', 'bybit')

_USDT = ('BTCUSDT', 'ETHUSDT', 'SOLUSDT')
_USD = ('BTCUSD', 'ETHUSD', 'SOLUSD')


class BinanceUSDM(BinanceSpot):
    id, name, venue, base = 'binance_usdm', 'Binance USD-M perpetual', 'BINANCE', 'https://fapi.binance.com'
    finality_settle_ms = 7000   # docs/live/V6_FINALITY.md
    feed, symbols, prefix, max_limit = 'linear_perpetual', _USDT, '/fapi/v1', 499
    ws_url = 'wss://fstream.binance.com/market/stream'   # 2026-12-15: /stream connects but carries no data
    ws_native_final = True   # 2026-12-15: stream final == REST settled 30/30 (PROVIDER_MATRIX.md);
                             # REST reconcile + settle verify stay on and emit candle.corrected on any diff
    intervals = {'M1': '1m', 'M5': '5m', 'M15': '15m', 'H1': '1h'}


class BybitLinear(BybitSpot):
    id, name = 'bybit_linear', 'Bybit USDT linear perpetual'
    finality_settle_ms = 4000   # docs/live/V6_FINALITY.md
    feed, symbols, category = 'linear_perpetual', _USDT, 'linear'
    ws_url = 'wss://stream.bybit.com/v5/public/linear'
    intervals = {'M1': '1', 'M5': '5', 'M15': '15', 'H1': '60'}


class SpotWindow(Provider):
    """Request one bounded page, preserve holes and never promote an unconfirmed row."""
    def klines(self, symbol, tf, limit, start_ms=None, now_ms=None):
        symbol = self.check_symbol(symbol)
        interval = self.interval(tf)
        limit = max(1, min(int(limit), self.max_limit))
        now = self.server_time_ms() if now_ms is None else int(now_ms)
        step = T.FIXED_MS[tf]
        start = now // step * step - (limit - 1) * step if start_ms is None else int(start_ms)
        end = min(now, start + limit * step - 1)
        if end < start:
            return []
        try:
            rows, unconfirmed = self.page(symbol, interval, start, end, limit)
            bars = self._parse(rows, tf, now)
        except (ValueError, IndexError, TypeError, KeyError, AttributeError, OverflowError):
            raise ProviderError('Malformed candle page') from None
        return [replace(b, closed=False) if b.open_ms in unconfirmed else b
                for b in bars if start <= b.open_ms <= end]

    def server_time_ms(self):
        try:
            return int(self.clock(self._get(self.time_path, {}))) * self.clock_unit
        except (ValueError, IndexError, TypeError, KeyError, AttributeError, OverflowError):
            raise ProviderError('Malformed server clock') from None


class OKXSpot(SpotWindow):
    id, name, venue, base = 'okx', 'OKX Spot', 'OKX', 'https://www.okx.com'
    finality_settle_ms = 2000   # docs/live/V6_FINALITY.md
    symbols, max_limit = _USDT, 100
    intervals = {'M1': '1m', 'M5': '5m', 'M15': '15m', 'H1': '1H'}
    time_path, clock_unit = '/api/v5/public/time', 1

    def clock(self, body):
        return body['data'][0]['ts']

    def page(self, symbol, interval, start, end, limit):
        body = self._get('/api/v5/market/history-candles',
                         {'instId': symbol[:-4] + '-USDT', 'bar': interval,
                          'before': start - 1, 'after': end + 1, 'limit': limit})
        if body.get('code') != '0':
            raise ProviderError('OKX request rejected', permanent=body.get('code') in ('51001', '51000'))
        rows = body['data']
        if any(r[8] not in ('0', '1') for r in rows):
            raise ProviderError('Invalid OKX confirmation')
        return rows, {int(r[0]) for r in rows if r[8] == '0'}


    # ---- V7 / V7.1 WebSocket: OKX v5 business endpoint (candle<bar> + trades-all) ------------------------------
    # Sources (read 2026-12-16): https://www.okx.com/docs-v5/en/ (WebSocket overview: ping/pong < 30 s, 3 connection
    # requests/s per IP, 480 subscribe/unsubscribe per connection per hour, notice 64008 = reconnect for an upgrade,
    # 64010 = port 8443 retired), https://www.okx.com/docs-v5/log_en (port 8443 closed to the public internet from
    # 2026-10-31: the adapter now uses 443) and https://www.okx.com/help/changes-to-v5-api-websocket-subscription-
    # parameter-and-url (candle channels live on /ws/v5/business). `trades-all` on the same business endpoint was
    # verified by a live subscribe on 2026-12-16 but its section of the docs page could not be fetched (page is 400 k
    # characters): treat it as live-verified, doc-unverified. Candle pushes `confirm` "0"/"1"; no event time.
    ws_url = 'wss://ws.okx.com/ws/v5/business'
    ws_native_final = False    # REST settle 2 s until stream confirm is proven equal (PROVIDER_MATRIX.md)
    ws_ping_text = 'ping'      # OKX closes idle connections after 30 s; it answers 'pong'
    ws_min_reconnect_s = 1.0
    ws_max_connects_per_10min = 60

    def ws_streams(self, symbol, tf):
        inst = f'{self.check_symbol(symbol)[:-4]}-USDT'
        return [f'candle{self.interval(tf)}:{inst}', f'trades-all:{inst}']

    def ws_open_url(self, streams):
        return self.ws_url

    def _args(self, streams):
        return [{'channel': s.split(':')[0], 'instId': s.split(':')[1]} for s in streams]

    def ws_initial(self, streams, req_id):
        return json.dumps({'op': 'subscribe', 'args': self._args(streams)})

    def ws_subscribe(self, streams, req_id):
        return json.dumps({'op': 'subscribe', 'args': self._args(streams)})

    def ws_unsubscribe(self, streams, req_id):
        return json.dumps({'op': 'unsubscribe', 'args': self._args(streams)})

    def ws_parse(self, text):
        if text == 'pong':
            return None
        try:
            msg = json.loads(text)
            if not isinstance(msg, dict):
                raise ValueError('frame')
            event = msg.get('event')
            if event:
                if event == 'notice' and str(msg.get('code')) == '64008':
                    raise ProviderError('Venue asked for a reconnect (service upgrade)')
                if event == 'notice':
                    self.ws_count('notice_' + str(msg.get('code')))
                elif event in ('error', 'channel-conn-count-error'):
                    self.ws_count('rejected')
                return None
            arg, rows = msg.get('arg') or {}, msg.get('data')
            channel, inst = str(arg.get('channel', '')), arg.get('instId')
            if not rows or not inst:
                return None
            if channel == 'trades-all':
                last = max(rows, key=lambda r: int(r['ts']))
                ts, px = int(last['ts']), float(last['px'])          # parse first: a bad frame must not touch state
                self._last_trade_ms = getattr(self, '_last_trade_ms', {})
                self._last_trade_ms[inst] = max(ts, self._last_trade_ms.get(inst, 0))
                return f'{channel}:{inst}', 'trade', (ts, px, ts)
            if not channel.startswith('candle'):
                return None
            r = max(rows, key=lambda x: int(x[0]))
            if r[8] not in ('0', '1'):
                raise ValueError('confirm')
            closed = r[8] == '1'
            bar = self.ws_bar(channel[6:], int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]),
                              float(r[5]), closed)
            if bar is None:
                return None
            # A forming push has no event time of its own: stamp it with the newest trade this connection delivered
            # (same TCP order, so the push already contains it) so it cannot move the close backwards over a newer
            # trade; a final carries none. Nothing is invented when no trade was seen.
            src = None if closed else getattr(self, '_last_trade_ms', {}).get(inst)
            return f'{channel}:{inst}', 'kline', (bar, src)
        except (TypeError, KeyError, ValueError, IndexError, OverflowError, AttributeError):
            raise ProviderError('Malformed stream payload') from None


class CoinbaseSpot(SubscribeByMessage, SpotWindow):
    id, name, venue = 'coinbase', 'Coinbase Advanced Spot', 'COINBASE'
    finality_settle_ms = 1500   # docs/live/V6_FINALITY.md
    base, symbols, max_limit = 'https://api.coinbase.com/api/v3/brokerage', _USD, 350
    intervals = {'M1': 'ONE_MINUTE', 'M5': 'FIVE_MINUTE', 'M15': 'FIFTEEN_MINUTE', 'H1': 'ONE_HOUR'}
    time_path, clock_unit = '/time', 1000

    def clock(self, body):
        return body['epochSeconds']

    # ---- V7.1 WebSocket (I23). Source: https://docs.cdp.coinbase.com/coinbase-app/advanced-trade-apis/websocket/
    # websocket-overview, .../websocket-channels, .../websocket-rate-limits and the candles/heartbeats API reference
    # (read 2026-12-16). Public market-data endpoint, no JWT; one channel per subscribe message; disconnected if no
    # subscribe within 5 s; 8 connections and 8 unauthenticated messages per second per IP; idle channels close within
    # 60-90 s, so `heartbeats` (1/s) is subscribed too. The candles channel carries FIVE-MINUTE buckets only
    # ("updated every second" in the doc; measured ~10 s on 2026-12-16) and NO closed flag: the stream is forming-only,
    # M5 only, and every other timeframe stays on REST. `sequence_num` is per connection and gap-checked.
    ws_url = 'wss://advanced-trade-ws.coinbase.com'
    ws_forming_only = True
    ws_min_reconnect_s = 1.0
    ws_max_connects_per_10min = 60
    ws_candle_timeframe = 'M5'

    def _pair(self, symbol):
        return self.check_symbol(symbol)[:-3] + '-USD'

    def ws_streams(self, symbol, tf):
        pair = self._pair(symbol)
        self.interval(tf)
        return [f'candles:{pair}'] if tf == self.ws_candle_timeframe else []

    def _ws_sub(self, op, streams):
        return json.dumps({'type': op, 'channel': 'candles', 'product_ids': [s.split(':', 1)[1] for s in streams]})

    def ws_initial(self, streams, req_id):
        self._seq = None                        # sequence numbers restart with every connection
        return [self._ws_sub('subscribe', streams), json.dumps({'type': 'subscribe', 'channel': 'heartbeats'})]

    def ws_subscribe(self, streams, req_id):
        return [self._ws_sub('subscribe', streams)]

    def ws_unsubscribe(self, streams, req_id):
        return [self._ws_sub('unsubscribe', streams)]

    def _ws_sequence(self, msg) -> bool:
        """False = out-of-order or duplicate frame (dropped). A gap is counted and tolerated: the stream only feeds
        the forming candle, and REST reconcile repairs the closed history."""
        seq = msg.get('sequence_num')
        if not isinstance(seq, int) or isinstance(seq, bool):
            return True
        last = getattr(self, '_seq', None)
        if last is not None and seq <= last:
            self.ws_count('seq_reorder')
            return False
        if last is not None and seq != last + 1:
            self.ws_count('seq_gap')
        self._seq = seq
        return True

    def ws_parse(self, text):
        """-> list of (stream, 'kline', (Bar(closed=False), event_ms)) or None."""
        try:
            msg = json.loads(text)
            if not isinstance(msg, dict):
                raise ValueError('frame')
            if msg.get('type') == 'error' or msg.get('channel') == 'error':
                self.ws_count('rejected')
                return None
            if not self._ws_sequence(msg):
                return None
            if msg.get('channel') != 'candles':
                return None                                  # subscriptions, heartbeats
            event_ms = rfc3339_ms(msg.get('timestamp'))
            newest = {}
            for event in msg['events']:
                for c in event['candles']:
                    start = int(c['start']) * 1000
                    if c['product_id'] not in newest or start > newest[c['product_id']][0]:
                        newest[c['product_id']] = (start, c)
            out = []
            for pid, (start, c) in newest.items():
                bar = self.ws_bar('FIVE_MINUTE', start, float(c['open']), float(c['high']), float(c['low']),
                                  float(c['close']), float(c['volume']), False)
                if bar is not None:
                    out.append((f'candles:{pid}', 'kline', (bar, event_ms)))
            return out or None
        except (TypeError, KeyError, ValueError, OverflowError, AttributeError, IndexError):
            raise ProviderError('Malformed stream payload') from None

    def page(self, symbol, interval, start, end, limit):
        pair = symbol[:-3] + '-USD'
        body = self._get(f'/market/products/{pair}/candles',
                         {'granularity': interval, 'start': start // 1000, 'end': end // 1000, 'limit': limit})
        return [[int(c['start']) * 1000, c['open'], c['high'], c['low'], c['close'], c.get('volume')]
                for c in body['candles']], set()


class KrakenSpot(SubscribeByMessage, SpotWindow):
    id, name, venue, base = 'kraken', 'Kraken Spot', 'KRAKEN', 'https://api.kraken.com'
    finality_settle_ms = 1000   # docs/live/V6_FINALITY.md
    symbols, max_limit = _USD, 720
    intervals = {'M1': '1', 'M5': '5', 'M15': '15', 'H1': '60'}
    time_path, clock_unit = '/0/public/Time', 1000

    # ---- V7.1 WebSocket (I23). Source: https://docs.kraken.com/api/docs/websocket-v2/ohlc, .../websocket-v2/ping and
    # https://docs.kraken.com/api/docs/guides/spot-ws-intro (read 2026-12-16). Public v2 endpoint wss://ws.kraken.com/v2,
    # no auth. `ohlc` intervals 1/5/15/30/60/240/1440 ...; update on every trade; NO closed flag (the deprecated
    # `timestamp` is the interval END, `interval_begin` the start); app-level ping `{"method":"ping"}`; idle connection
    # closed after ~1 min; ~150 connection attempts / rolling 10 min per IP (else a 10 min IP ban); after a drop do not
    # reconnect faster than once per 5 s. The stream is forming-only and REST stays the only final.
    ws_url = 'wss://ws.kraken.com/v2'
    ws_forming_only = True
    ws_ping_text = '{"method":"ping"}'
    ws_min_reconnect_s = 5.0
    ws_max_connects_per_10min = 60

    def _pair(self, symbol):
        return self.check_symbol(symbol)[:-3] + '/USD'            # v2 uses BTC, not XBT

    def ws_streams(self, symbol, tf):
        return [f'ohlc:{self._pair(symbol)}:{self.interval(tf)}']

    def _ws_msgs(self, method, streams, req_id):
        by_interval: dict[str, list[str]] = {}
        for s in streams:
            _, pair, interval = s.split(':')
            by_interval.setdefault(interval, []).append(pair)
        return [json.dumps({'method': method, 'req_id': int(req_id) * 100 + i,
                            'params': {'channel': 'ohlc', 'symbol': pairs, 'interval': int(interval)}})
                for i, (interval, pairs) in enumerate(sorted(by_interval.items(), key=lambda kv: int(kv[0])))]

    def ws_initial(self, streams, req_id):
        return self._ws_msgs('subscribe', streams, req_id)

    def ws_subscribe(self, streams, req_id):
        return self._ws_msgs('subscribe', streams, req_id)

    def ws_unsubscribe(self, streams, req_id):
        return self._ws_msgs('unsubscribe', streams, req_id)

    def ws_parse(self, text):
        """-> list of (stream, 'kline', (Bar(closed=False), event_ms)) or None."""
        try:
            msg = json.loads(text)
            if not isinstance(msg, dict):
                raise ValueError('frame')
            if msg.get('method') in ('subscribe', 'unsubscribe'):
                if msg.get('success') is not True:
                    self.ws_count('rejected')
                return None
            if msg.get('channel') != 'ohlc' or msg.get('type') not in ('snapshot', 'update'):
                return None                                      # heartbeat, status, pong
            event_ms = rfc3339_ms(msg.get('timestamp'))
            newest = {}
            for row in msg['data']:
                begin = rfc3339_ms(row['interval_begin'])
                if begin is None:
                    raise ValueError('interval_begin')
                key = (row['symbol'], int(row['interval']))
                if key not in newest or begin > newest[key][0]:
                    newest[key] = (begin, row)
            out = []
            for (pair, interval), (begin, row) in newest.items():
                bar = self.ws_bar(str(interval), begin, float(row['open']), float(row['high']), float(row['low']),
                                  float(row['close']), float(row['volume']), False)
                if bar is not None:
                    out.append((f'ohlc:{pair}:{interval}', 'kline', (bar, event_ms)))
            return out or None
        except (TypeError, KeyError, ValueError, OverflowError, AttributeError, IndexError):
            raise ProviderError('Malformed stream payload') from None

    def clock(self, body):
        return body['result']['unixtime']

    def page(self, symbol, interval, start, end, limit):
        pair = 'XBTUSD' if symbol == 'BTCUSD' else symbol
        body = self._get('/0/public/OHLC', {'pair': pair, 'interval': interval, 'since': start // 1000})
        if body['error']:
            code = str(body['error'][0]).split(':')[-1][:40] if isinstance(body['error'], list) else ''
            limited = 'rate limit' in code.lower() or 'too many' in code.lower()
            raise ProviderError(f'Kraken request rejected ({code})' if code.replace(' ', '').isalnum() else
                                'Kraken request rejected', retry_after=3 if limited else 0)
        (rows,) = [v for k, v in body['result'].items() if k != 'last']
        # Kraken always includes the in-progress row. Never infer finality for it.
        partial = int(rows[-1][0]) * 1000
        return [[int(r[0]) * 1000, *r[1:5], r[6]] for r in rows], {partial}


EXTRA_PROVIDERS = {cls.id: cls for cls in (OKXSpot, CoinbaseSpot, KrakenSpot, BinanceUSDM, BybitLinear)}
PROVIDERS.update(EXTRA_PROVIDERS)
