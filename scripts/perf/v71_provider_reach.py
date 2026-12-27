"""V7.1 G7 / I25: provider reachability probe. Short, read-only, public, unauthenticated.

For every crypto venue the gateway can use it makes (a) a few REST server-time requests (clock offset and its
uncertainty) and (b) ONE WebSocket upgrade + subscribe through the REAL adapter code, waiting for the first parsed data
frame. It records HTTP status / region block (Binance 451, Bybit 403 as seen on the macOS CI runner) / latency and
nothing else: no payload rows, no credentials, no account or trading endpoint, no proxy (environment proxies are
ignored on purpose), no retry-around-a-block. Each endpoint is capped at <= 20 s.

Output: JSON at --out (default ./qa-artifacts/v71/provider-reach.json, which is git-ignored). Exit code 0 always when
the report was written: a blocked venue is a finding (status blocked / unreachable), not a failure of the probe.

Usage:  python scripts/perf/v71_provider_reach.py [--out PATH] [--only binance,okx] [--rest-samples 3]
"""
from __future__ import annotations

import argparse
import json
import platform
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from market_gateway import adapters as A              # noqa: E402
from market_gateway.streaming import StreamHub         # noqa: E402
from market_gateway.ws_client import WebSocket, WebSocketClosed, WebSocketError  # noqa: E402

REST_TIMEOUT = 8.0
WS_CONNECT_TIMEOUT = 8.0
WS_FIRST_FRAME_SECONDS = 9.0          # 8 + 9 + subscribe < 20 s per endpoint
UA = 'msas-market-gateway/1.0'        # the gateway's own User-Agent; never varied to get past a filter

# (url, extractor -> provider server time in ms, resolution_ms of that clock)
REST = {
    'binance': ('https://api.binance.com/api/v3/time', lambda j: int(j['serverTime']), 1),
    'binance_usdm': ('https://fapi.binance.com/fapi/v1/time', lambda j: int(j['serverTime']), 1),
    'bybit': ('https://api.bybit.com/v5/market/time', lambda j: int(j['time']), 1),
    'bybit_linear': ('https://api.bybit.com/v5/market/kline?category=linear&symbol=BTCUSDT&interval=1&limit=1',
                     lambda j: int(j['time']), 1),
    'okx': ('https://www.okx.com/api/v5/public/time', lambda j: int(j['data'][0]['ts']), 1),
    'coinbase': ('https://api.coinbase.com/api/v3/brokerage/time', lambda j: int(j['epochMillis']), 1),
    'kraken': ('https://api.kraken.com/0/public/Time', lambda j: int(j['result']['unixtime']) * 1000, 1000),
}
WS_SERIES = {                         # provider id -> (symbol, timeframe) used for the subscribe
    'binance': ('BTCUSDT', 'M1'), 'binance_usdm': ('BTCUSDT', 'M1'), 'bybit': ('BTCUSDT', 'M1'),
    'bybit_linear': ('BTCUSDT', 'M1'), 'okx': ('BTCUSDT', 'M1'), 'coinbase': ('BTCUSD', 'M5'),
    'kraken': ('BTCUSD', 'M1'),
}
ORDER = list(REST)


def now_ms() -> float:
    return time.time_ns() / 1e6


def classify(exc) -> str:
    """Short, payload-free label for a failure."""
    code = getattr(exc, 'code', None) if isinstance(exc, urllib.error.HTTPError) else getattr(exc, 'status', None)
    if code is not None:
        return {451: 'region_block', 403: 'forbidden_or_waf', 429: 'rate_limited', 418: 'rate_limited'}.get(
            code, 'server_error' if code >= 500 else 'http_error')
    if isinstance(exc, WebSocketClosed):
        return 'closed_by_venue'
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return 'timeout'
    if isinstance(exc, ConnectionResetError):
        return 'connection_reset'
    if isinstance(exc, socket.gaierror):
        return 'dns_failure'
    if isinstance(exc, ssl.SSLError):
        return 'tls_error'
    if isinstance(exc, urllib.error.URLError):
        return classify(exc.reason) if isinstance(exc.reason, BaseException) else 'network_error'
    if isinstance(exc, (OSError, WebSocketError)):
        return 'network_error'
    return 'error:' + type(exc).__name__


def http_status_of(exc):
    return getattr(exc, 'code', None) if isinstance(exc, urllib.error.HTTPError) else getattr(exc, 'status', None)


def probe_rest(url, extract, resolution_ms=1, samples=1, timeout=REST_TIMEOUT, pause=0.4):
    """Server-time GETs (no proxy). Returns a dict; never raises."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    best, statuses, lat = None, [], []
    result = {'url': url.split('?')[0], 'samples': 0}
    for i in range(samples):
        t0 = now_ms()
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'application/json',
                                                       'Cache-Control': 'no-cache'})
            with opener.open(req, timeout=timeout) as resp:
                body = json.loads(resp.read().decode('utf-8'))
                status = resp.status
            t1 = now_ms()
            server = extract(body)
            rtt = t1 - t0
            statuses.append(status)
            lat.append(round(rtt, 1))
            if best is None or rtt < best[1]:
                best = (server - (t0 + t1) / 2, rtt)
        except Exception as exc:                                     # noqa: BLE001 - classified, not hidden
            result.update(status=classify(exc), http_status=http_status_of(exc), error=type(exc).__name__,
                          latency_ms=round(now_ms() - t0, 1))
            if best is None:
                return result
            break
        if i + 1 < samples:
            time.sleep(pause)
    result.update(status='ok', http_status=statuses[-1], samples=len(statuses), latency_ms=lat[-1],
                  rtt_min_ms=min(lat), rtt_p50_ms=sorted(lat)[len(lat) // 2],
                  clock={'offset_ms': round(best[0], 1), 'min_rtt_ms': round(best[1], 1),
                         'resolution_ms': resolution_ms,
                         'uncertainty_ms': round(best[1] / 2 + (resolution_ms / 2 if resolution_ms > 1 else 0), 1)})
    return result


def probe_ws(url, messages, parse, first_frame_seconds=WS_FIRST_FRAME_SECONDS, connect_timeout=WS_CONNECT_TIMEOUT):
    """One upgrade + subscribe + wait for the first frame that the adapter parses into data. Never raises."""
    out = {'url': url.split('?')[0]}
    t0 = now_ms()
    try:
        ws = WebSocket(url, timeout=connect_timeout)
    except Exception as exc:                                         # noqa: BLE001
        out.update(status=classify(exc), http_status=http_status_of(exc), error=type(exc).__name__,
                   latency_ms=round(now_ms() - t0, 1))
        return out
    out.update(handshake_ms=round(now_ms() - t0, 1), http_status=101)
    frames = data_frames = bad = 0
    first = None
    try:
        for m in messages:
            ws.send_text(m)
        ws.settimeout(2.0)
        deadline = time.monotonic() + first_frame_seconds
        while time.monotonic() < deadline and data_frames == 0:
            try:
                text = ws.recv()
            except socket.timeout:
                continue
            frames += 1
            if not isinstance(text, str):
                continue
            try:
                if parse(text) is not None:
                    data_frames += 1
                    first = round(now_ms() - t0, 1)
            except A.ProviderError:
                bad += 1
        out['status'] = 'ok' if data_frames else 'connected_no_data'
    except Exception as exc:                                         # noqa: BLE001
        out.update(status=classify(exc), error=type(exc).__name__)
    finally:
        ws.close()
    out.update(frames=frames, data_frames=data_frames, unparsable_frames=bad, first_data_ms=first,
               latency_ms=round(now_ms() - t0, 1))
    return out


def ws_plan(pid):
    """URL + subscribe messages + parser, all taken from the real adapter."""
    cls = A.PROVIDERS[pid]
    prov = cls()
    symbol, tf = WS_SERIES[pid]
    streams = prov.ws_streams(symbol, tf)
    hub = StreamHub(prov)
    url = hub._url(streams)
    initial = getattr(prov, 'ws_initial', None)
    msgs = initial(streams, 1) if initial else []
    msgs = [msgs] if isinstance(msgs, str) else list(msgs)
    return url, msgs, prov.ws_parse, f'{symbol}/{tf}'


def run(only=None, rest_samples=3, pause=1.0):
    report = {'probe': 'v71_provider_reach', 'when_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
              'host': {'platform': platform.platform(), 'python': sys.version.split()[0]},
              'rules': {'public_only': True, 'credentials': False, 'proxy': False, 'region_bypass': False,
                        'user_agent': UA, 'per_endpoint_cap_s': 20},
              'venues': {}}
    for pid in ORDER:
        if only and pid not in only:
            continue
        url, extract, res = REST[pid]
        entry = {'rest': probe_rest(url, extract, res, samples=1 if pid == 'bybit_linear' else rest_samples)}
        time.sleep(pause)
        wsurl, msgs, parse, series = ws_plan(pid)
        entry['ws'] = probe_ws(wsurl, msgs, parse)
        entry['ws']['series'] = series
        entry['ws']['native_final_allowed'] = A.native_final_allowed(A.PROVIDERS[pid]())
        entry['ws']['adapter_forming_only'] = bool(A.PROVIDERS[pid].ws_forming_only)
        report['venues'][pid] = entry
        time.sleep(pause)
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--out', default='qa-artifacts/v71/provider-reach.json')
    ap.add_argument('--only', default='', help='comma separated provider ids')
    ap.add_argument('--rest-samples', type=int, default=3)
    a = ap.parse_args(argv)
    only = {x for x in a.only.split(',') if x}
    unknown = only - set(ORDER)
    if unknown:
        ap.error('unknown provider ' + ','.join(sorted(unknown)))
    report = run(only or None, max(1, min(5, a.rest_samples)))
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1), encoding='utf-8')
    for pid, e in report['venues'].items():
        r, w = e['rest'], e['ws']
        print(f"{pid:13s} REST {r['status']:>16s} {r.get('http_status')!s:>4s} {r.get('rtt_min_ms', r.get('latency_ms'))!s:>7s} ms"
              f"   WS {w['status']:>17s} {w.get('http_status')!s:>4s} first-data {w.get('first_data_ms')!s:>7s} ms")
    print('report:', out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
