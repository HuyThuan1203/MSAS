"""V7.1 G7 / I25: soak harness, plan and exact final accounting.

NOT run for hours by the V7.1 stabilization lane: it must run later against the FINAL candidate (docs/v7/SOAK_PROTOCOL.md).
What it does:

  run        Subscribe real series through the REAL gateway path (LiveManager, WebSocket where the adapter has one,
             REST bootstrap/reconcile as in production, NO fallback provider so a lineage is never stitched) and compare
             every final it publishes with an INDEPENDENT REST reference (separate request, separate adapter instance,
             queried after the venue settle margin; the parser is shared, see the limitation in the summary).
  plan       Print the 18-series coverage plan and the per-series sample sizes (no network).
  self-test  Dry run on the offline fake exchange with scripted faults; proves the accounting is exact (exit 0 only if
             every universe member is in exactly one bucket and each scripted fault lands in its bucket).

Accounting: the UNIVERSE of a series is every candle that opened after the subscription and whose end plus the
reference grace is inside the run. Each universe member lands in EXACTLY ONE bucket:

  compared_equal              published final, reference answered, OHLCV equal
  compared_mismatch           published final, reference answered, OHLCV different
  corrected                   published final, later followed by candle.corrected (reference result kept separately)
  missing_reference           published final, the reference never returned that candle (never hidden, never "equal")
  reference_error             published final, the reference request kept failing (network / rate limit)
  not_published_reference_has no final published but the reference has the candle (a hole in the gateway)
  not_published_no_reference  neither side has it (outage window: unobserved, not counted as parity)

Also recorded: clock offset + uncertainty before and after (one server-time sample set per venue), feed stalls (every
feed.status other than live, with duration), rate-limit events (429/418, cooldown wording, hub limit_hits), connection
log of every hub connect with a planned-rotation vs after-error classification, and a 23 h rotation marker.
"""
from __future__ import annotations

import argparse
import collections
import heapq
import json
import math
import os
import queue
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from market_gateway import adapters as A              # noqa: E402
from market_gateway import config as C                # noqa: E402
from market_gateway import streaming as S             # noqa: E402
from market_gateway import timeframes as T            # noqa: E402
from market_gateway.manager import LiveManager        # noqa: E402

REFERENCE_GRACE_S = 15.0       # the reference asks this long after candle end + the venue settle margin
REFERENCE_RETRY_S = 10.0
REFERENCE_TRIES = 3
ROTATION_MARK_S = 23 * 3600
BUCKETS = ('compared_equal', 'compared_mismatch', 'corrected', 'missing_reference', 'reference_error',
           'not_published_reference_has', 'not_published_no_reference')

# The 18-series target (provider-market x timeframe). M1/M5 give >= 30 finals in 3 h (180 / 36) so they can support a
# native-final promotion; M15 gives 12 and is coverage of the cadence only.
PLAN = ([(p, 'M1') for p in ('binance', 'binance_usdm', 'bybit', 'bybit_linear', 'okx', 'coinbase', 'kraken')] +
        [(p, 'M5') for p in ('binance', 'binance_usdm', 'bybit', 'bybit_linear', 'okx', 'coinbase', 'kraken')] +
        [(p, 'M15') for p in ('binance', 'okx', 'kraken', 'bybit_linear')])
DEFAULT_SYMBOL = {'coinbase': 'BTCUSD', 'kraken': 'BTCUSD'}


def now_ms() -> float:
    return time.time_ns() / 1e6


def pct(values, q):
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo), 1)


def same(a, b) -> bool:
    """OHLCV equality with the tolerance of scripts/perf/v7_latency_probe.py (1e-9 relative); None volume equals None only."""
    for x, y in zip(a, b):
        if x is None or y is None:
            if x is not y:
                return False
        elif abs(x - y) > 1e-9 * max(1.0, abs(y)):
            return False
    return True


def ohlcv_of(c):
    return [c['open'], c['high'], c['low'], c['close'], c['volume']]


class Ledger:
    """Pure accounting for one series: no network, no clocks. Everything the tests need to prove exactness."""

    def __init__(self, tf: str, first_open: int):
        self.tf, self.step, self.first_open = tf, T.FIXED_MS[tf], first_open
        self.finals: dict[int, dict] = {}        # open_ms -> {'ohlcv','emit_ms','finality','transport'}
        self.corrected: dict[int, list] = {}     # open_ms -> corrected ohlcv
        self.ref: dict[int, object] = {}         # open_ms -> ohlcv list | 'missing' | 'error'
        self.ignored_bootstrap = 0
        self.duplicates = 0

    def on_final(self, open_ms, ohlcv, emit_ms, finality, transport):
        if open_ms < self.first_open:
            self.ignored_bootstrap += 1           # history that closed before the subscription: not a live final
            return
        if open_ms in self.finals:
            self.duplicates += 1                  # a second candle.closed for the same candle is a defect: count it
            return
        self.finals[open_ms] = {'ohlcv': ohlcv, 'emit_ms': emit_ms, 'finality': finality, 'transport': transport}

    def on_corrected(self, open_ms, ohlcv):
        if open_ms >= self.first_open:
            self.corrected[open_ms] = ohlcv

    def on_reference(self, open_ms, result):
        self.ref[open_ms] = result

    def universe(self, last_open: int):
        return list(range(self.first_open, last_open + 1, self.step))

    def bucket(self, open_ms):
        ref, fin = self.ref.get(open_ms), self.finals.get(open_ms)
        if fin is None:
            return 'not_published_reference_has' if isinstance(ref, list) else 'not_published_no_reference'
        if open_ms in self.corrected:
            return 'corrected'
        if ref == 'error':
            return 'reference_error'
        if ref is None or ref == 'missing':
            return 'missing_reference'
        return 'compared_equal' if same(fin['ohlcv'], ref) else 'compared_mismatch'

    def summary(self, last_open: int) -> dict:
        uni = self.universe(last_open)
        counts = collections.Counter(self.bucket(o) for o in uni)
        out = {b: counts.get(b, 0) for b in BUCKETS}
        published = [o for o in uni if o in self.finals]
        # published finals the universe does not cover (later than last_open) would be silently lost: account for them
        beyond = sorted(o for o in self.finals if o > last_open)
        streak = best = 0
        for o in uni:
            if self.bucket(o) == 'compared_equal':
                streak += 1
                best = max(best, streak)
            else:
                streak = 0
        corrected_equal = sum(1 for o in self.corrected if o in self.ref and isinstance(self.ref[o], list)
                              and same(self.corrected[o], self.ref[o]))
        lat = [f['emit_ms'] for f in self.finals.values()]
        return {'universe': len(uni), 'published_in_universe': len(published), 'published_after_universe': len(beyond),
                'buckets': out, 'sum_of_buckets': sum(out.values()), 'exact': sum(out.values()) == len(uni),
                'duplicates': self.duplicates, 'ignored_bootstrap_finals': self.ignored_bootstrap,
                'max_consecutive_equal': best, 'corrected_then_equal_to_reference': corrected_equal,
                'finality': dict(collections.Counter(f['finality'] for f in self.finals.values())),
                'transport': dict(collections.Counter(f['transport'] for f in self.finals.values())),
                'coverage_compared': round(out['compared_equal'] + out['compared_mismatch'], 0)
                / max(1, len(published))}


class Reference:
    """Independent REST reference: a fresh adapter instance and its own requests (not the series' fetch path)."""

    def __init__(self, provider_id, symbol, tf, fetch=None):
        kw = {'fetch': fetch} if fetch else {}
        self.provider = A.PROVIDERS[provider_id](**kw)
        self.symbol, self.tf = symbol, tf
        self.rate_limited = 0
        self.errors = 0

    def get(self, open_ms):
        """-> ohlcv list | 'missing' | 'error'. A candle is only returned when the venue says it is closed."""
        try:
            bars = self.provider.klines(self.symbol, self.tf, 2, start_ms=open_ms)
        except A.ProviderError as exc:
            self.errors += 1
            if exc.status in (418, 429) or exc.retry_after:
                self.rate_limited += 1
            return 'error'
        for b in bars:
            if b.open_ms == open_ms and b.closed:
                return [b.open, b.high, b.low, b.close, b.volume]
        return 'missing'


class SeriesRun:
    def __init__(self, mgr, provider_id, symbol, tf, reference, clock_ms):
        self.id = f'{provider_id}:{symbol}:{tf}'
        self.provider_id, self.symbol, self.tf = provider_id, symbol, tf
        self.series = mgr.subscribe(provider_id, symbol, tf)
        self.listener = self.series.listen(None)
        self.reference = reference
        self.clock_ms = clock_ms
        self.step = T.FIXED_MS[tf]
        start = int(clock_ms())
        self.ledger = Ledger(tf, -(-start // self.step) * self.step)   # first candle that OPENS after the subscription
        self.due: list = []                                            # heap of (due_ms, open_ms, tries)
        self.scheduled: set[int] = set()
        self.status_since = (None, None)
        self.stalls: list[dict] = []
        self.rate_events: list[dict] = []
        self.latency: list[float] = []
        self.source_changed = 0
        self.events = collections.Counter()

    def settle_ms(self) -> int:
        return int(self.series.provider.finality_settle_ms) + int(REFERENCE_GRACE_S * 1000)

    def drain(self, log):
        n = 0
        while True:
            try:
                ev = self.listener.queue.get_nowait()
            except queue.Empty:
                return n
            n += 1
            typ = ev.get('type')
            self.events[typ] += 1
            t = self.clock_ms()
            if typ == 'candle.closed':
                c = ev['candle']
                self.ledger.on_final(c['open_ms'], ohlcv_of(c), t, ev.get('finality'), ev.get('transport'))
                end = T.end_ms(self.tf, c['open_ms'])
                if c['open_ms'] >= self.ledger.first_open:
                    self.latency.append(t - end)
                log({'s': self.id, 'ev': 'final', 'open_ms': c['open_ms'], 'finality': ev.get('finality'),
                     'transport': ev.get('transport'), 'latency_ms': round(t - end, 1)})
            elif typ == 'candle.corrected':
                c = ev['candle']
                self.ledger.on_corrected(c['open_ms'], ohlcv_of(c))
                self.schedule(c['open_ms'], True)
                log({'s': self.id, 'ev': 'corrected', 'open_ms': c['open_ms']})
            elif typ == 'feed.status':
                self.status_change(ev.get('status'), ev.get('detail') or '', t, log)
            elif typ == 'source.changed':
                self.source_changed += 1
                log({'s': self.id, 'ev': 'source_changed'})

    def status_change(self, status, detail, t, log):
        word = detail.lower()
        if any(k in word for k in ('429', '418', 'rate', 'cooldown', 'too many')):
            self.rate_events.append({'t_ms': round(t), 'detail': detail[:120]})
        prev, since = self.status_since
        if status != prev:
            if prev not in (None, 'live') and since is not None:
                self.stalls.append({'status': prev, 'start_ms': round(since), 'end_ms': round(t),
                                    'seconds': round((t - since) / 1000, 1)})
            self.status_since = (status, t)
            log({'s': self.id, 'ev': 'status', 'status': status, 'detail': detail[:120]})

    def schedule_all(self):
        """Queue every universe candle whose end + settle + grace has passed (live finals and holes alike)."""
        now = self.clock_ms()
        o = self.ledger.first_open
        while T.end_ms(self.tf, o) + self.settle_ms() <= now:
            self.schedule(o, False)
            o += self.step

    def schedule(self, open_ms, force):
        if force or open_ms not in self.scheduled:
            self.scheduled.add(open_ms)
            heapq.heappush(self.due, (T.end_ms(self.tf, open_ms) + self.settle_ms() if not force else 0, open_ms, 0, force))

    def poll_reference(self, log, budget=4):
        now, done = self.clock_ms(), 0
        while self.due and self.due[0][0] <= now and done < budget:
            _, open_ms, tries, force = heapq.heappop(self.due)
            res = self.reference.get(open_ms)
            done += 1
            if res in ('missing', 'error') and tries + 1 < REFERENCE_TRIES:
                heapq.heappush(self.due, (now + REFERENCE_RETRY_S * 1000, open_ms, tries + 1, force))
                continue
            if res == 'error' and self.reference.rate_limited:
                self.rate_events.append({'t_ms': round(now), 'detail': 'reference rate limited'})
            self.ledger.on_reference(open_ms, res)
            log({'s': self.id, 'ev': 'reference', 'open_ms': open_ms,
                 'result': res if isinstance(res, str) else 'candle'})


def hub_of(mgr, run):
    return mgr.hubs.get(run.series.provider.ws_url)


def clock_samples(pids, samples=3):
    import v71_provider_reach as R
    out = {}
    for pid in pids:
        url, extract, res = R.REST[pid]
        r = R.probe_rest(url, extract, res, samples=samples)
        out[pid] = r.get('clock') or {'status': r.get('status')}
        time.sleep(0.5)
    return out


def finish(runs, mgr, t_start, t_end, clock_before, clock_after, log, rotation, wall_s, planned_s):
    summary = {'tool': 'v71_soak_plan', 'planned_seconds': planned_s, 'ran_seconds': round(wall_s, 1),
               'clock_before': clock_before, 'clock_after': clock_after,
               'reference_note': ('independent request/adapter instance/time; parser code is shared with the gateway '
                                  '(a parser defect would be common-mode: covered by the recorded-frame parser tests)'),
               'rotation': rotation, 'series': {}}
    for r in runs:
        r.poll_reference(log, budget=10_000)
        # universe = candles whose end + settle + grace lies inside the run
        last_open = (int(t_end) - r.settle_ms() - r.step) // r.step * r.step
        # unresolved holes get one last look so "not published" is decided with evidence
        for o in r.ledger.universe(last_open):
            if o not in r.ledger.ref:
                r.ledger.on_reference(o, r.reference.get(o))
        hub = hub_of(mgr, r)
        hs = hub.status() if hub is not None else {}
        s = r.ledger.summary(last_open)
        s.update({'provider': r.provider_id, 'symbol': r.symbol, 'tf': r.tf,
                  'native_final_allowed': A.native_final_allowed(r.series.provider),
                  'stalls': r.stalls, 'stall_seconds_total': round(sum(x['seconds'] for x in r.stalls), 1),
                  'rate_limit_events': r.rate_events + ([{'hub_limit_hits': hs.get('limit_hits')}] if hs.get('limit_hits') else []),
                  'reference': {'errors': r.reference.errors, 'rate_limited': r.reference.rate_limited},
                  'final_latency_ms': {'n': len(r.latency), 'p50': pct(r.latency, .5), 'p95': pct(r.latency, .95),
                                       'max': round(max(r.latency), 1) if r.latency else None},
                  'source_changed_events': r.source_changed, 'event_counts': dict(r.events),
                  'hub': {k: hs.get(k) for k in ('connects', 'errors', 'limit_hits', 'malformed', 'last_error')} if hs else None})
        b = s['buckets']
        s['verdict'] = ('PASS' if (s['exact'] and not b['compared_mismatch'] and not b['corrected']
                                   and not b['not_published_reference_has'] and not s['duplicates']
                                   and not r.source_changed and b['compared_equal'] > 0) else 'REVIEW')
        s['promotion_eligible'] = (s['max_consecutive_equal'] >= A.NATIVE_FINAL_MIN_EQUAL and not b['corrected']
                                   and not b['compared_mismatch'])
        summary['series'][r.id] = s
    return summary


def rotation_tracker(mgr, runs, state, t, log):
    """Record every hub connect; a connect with no new error since the last sample is a planned rotation."""
    seen = set()
    for r in runs:
        hub = hub_of(mgr, r)
        if hub is None or id(hub) in seen:
            continue
        seen.add(id(hub))
        st = hub.status()
        key = id(hub)
        prev = state.get(key, {'connects': 0, 'errors': 0})
        if st['connects'] > prev['connects']:
            kind = 'initial' if prev['connects'] == 0 else (
                'planned_rotation' if st['errors'] == prev['errors'] else 'reconnect_after_error')
            state.setdefault('log', []).append({'hub': hub.provider.id, 'kind': kind, 't_s': round(t, 1)})
            log({'ev': 'hub_connect', 'hub': hub.provider.id, 'kind': kind, 't_s': round(t, 1)})
        state[key] = {'connects': st['connects'], 'errors': st['errors']}


def run_live(series, hours, out, transport, rotate_after_s=None, allow_long=False):
    if hours > 1 and not allow_long:
        sys.exit('refusing a run longer than 1 h without --allow-long (see docs/v7/SOAK_PROTOCOL.md)')
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    tag = time.strftime('%Y%m%dT%H%M%S')
    logf = open(out / f'soak_{tag}.jsonl', 'w', encoding='utf-8', buffering=1)
    log = lambda rec: logf.write(json.dumps({'t': round(now_ms()), **rec}) + '\n')   # noqa: E731
    if rotate_after_s:
        S.ROTATE_SECONDS = rotate_after_s
    pids = sorted({p for p, _, _ in series})
    clock_before = clock_samples(pids)
    data_dir = tempfile.mkdtemp(prefix='msas_v71_soak_')
    extra = [p for p in pids if p in A.EXTRA_PROVIDERS]
    cfg = C.load(path=os.devnull, overrides={'realtime': {
        'enabled': True, 'autostart': [], 'additional_providers': extra, 'fallback_providers': [],
        'transport': transport, 'history_limit': 200}, 'storage': {'data_dir': data_dir}}, env={})
    mgr = LiveManager(cfg)
    runs = []
    for pid, symbol, tf in series:
        runs.append(SeriesRun(mgr, pid, symbol, tf, Reference(pid, symbol, tf), now_ms))
    t0 = now_ms()
    deadline = t0 + hours * 3600_000
    rot_state, marker = {}, {'expected_at_s': ROTATION_MARK_S if not rotate_after_s else rotate_after_s,
                             'due_logged': False}
    last_sched = 0.0
    try:
        while now_ms() < deadline:
            for r in runs:
                r.drain(log)
                r.poll_reference(log)
            if now_ms() - last_sched > 5000:
                last_sched = now_ms()
                for r in runs:
                    r.schedule_all()
                rotation_tracker(mgr, runs, rot_state, (now_ms() - t0) / 1000, log)
                if not marker['due_logged'] and (now_ms() - t0) / 1000 >= marker['expected_at_s']:
                    marker['due_logged'] = True
                    log({'ev': 'rotation_due', 't_s': round((now_ms() - t0) / 1000, 1)})
            time.sleep(0.05)
    finally:
        wall = (now_ms() - t0) / 1000
        t_end = now_ms()
        for r in runs:
            r.drain(log)
        clock_after = clock_samples(pids)
        rotation = {'marker_s': marker['expected_at_s'], 'run_reached_marker': wall >= marker['expected_at_s'],
                    'hub_connects': rot_state.get('log', []),
                    'planned_rotations_observed': sum(1 for x in rot_state.get('log', []) if x['kind'] == 'planned_rotation')}
        summary = finish(runs, mgr, t0, t_end, clock_before, clock_after, log, rotation, wall, hours * 3600)
        mgr.stop()
        (out / f'soak_{tag}.summary.json').write_text(json.dumps(summary, indent=1), encoding='utf-8')
        logf.close()
    print(json.dumps({k: {x: v[x] for x in ('verdict', 'universe', 'buckets', 'max_consecutive_equal')}
                      for k, v in summary['series'].items()}, indent=1))
    return summary


# ---- plan --------------------------------------------------------------------------------------------------------
def plan_rows(hours=3.0):
    rows = []
    for pid, tf in PLAN:
        n = int(hours * 3600 * 1000 // T.FIXED_MS[tf])
        rows.append({'provider': pid, 'tf': tf, 'symbol': DEFAULT_SYMBOL.get(pid, 'BTCUSDT'),
                     'expected_finals': n, 'can_support_30_equal_rule': n >= A.NATIVE_FINAL_MIN_EQUAL,
                     'stream': bool(A.PROVIDERS[pid]().ws_streams(DEFAULT_SYMBOL.get(pid, 'BTCUSDT'), tf))})
    return rows


# ---- self test ---------------------------------------------------------------------------------------------------
def self_test(verbose=True) -> dict:
    """Dry run on the offline fake exchange (tests/test_live_gateway.FakeExchange) with virtual time and scripted faults.

    Scripted faults over 40 candles of binance M1 (REST transport, no network, no sleeping):
      * candle 7 and 8: the reference answers a different close            -> compared_mismatch x2
      * candle 11: the reference never has it                              -> missing_reference
      * candle 15: the reference fails every time                          -> reference_error
      * candle 20: the venue revises it after the final                    -> corrected
      * candle 25: the gateway never sees it (late fill after the run)     -> not_published_reference_has
      * candle 30: neither side has it                                     -> not_published_no_reference
    """
    sys.path.insert(0, str(ROOT / 'tests'))
    from test_live_gateway import FakeExchange, M1, T0   # noqa: E402

    class RefExchange(FakeExchange):
        """The independent reference's view of the venue: same candles except the scripted differences."""
        def __init__(self, gateway):
            super().__init__()
            self.gateway, self.mismatch, self.missing, self.error = gateway, {7, 8}, {11}, {15}

        def __call__(self, url, timeout):
            self.candles = {k: v for k, v in self.gateway.truth.items()}
            self.now = self.gateway.now + 3_600_000        # the reference asks later: every candle is settled
            for i in self.mismatch:
                if T0 + i * M1 in self.candles:
                    o, h, l, c, v = self.candles[T0 + i * M1]
                    self.candles[T0 + i * M1] = (o, h, l, c + 0.25, v)
            for i in self.missing | {30}:
                self.candles.pop(T0 + i * M1, None)
            if self.error and any(f'startTime={T0 + i * M1}' in url for i in self.error):
                raise A.ProviderError('HTTP 429 from api.binance.com', status=429, retry_after=1)
            return super().__call__(url, timeout)

    class GatewayExchange(FakeExchange):
        def __init__(self):
            super().__init__()
            self.truth, self.hidden = {}, {25, 30}

        def put(self, i, row):
            self.truth[T0 + i * M1] = row
            if i not in self.hidden:
                self.candles[T0 + i * M1] = row

    gw = GatewayExchange()
    ref_ex = RefExchange(gw)
    tmp = tempfile.mkdtemp(prefix='msas_v71_selftest_')
    cfg = C.load(path=os.devnull, overrides={'realtime': {'enabled': True, 'autostart': [], 'fallback_providers': [],
                                                          'history_limit': 100, 'finality_settle_ms': {p: 0 for p in A.PROVIDERS}},
                                             'storage': {'data_dir': tmp}}, env={})
    mgr = LiveManager(cfg, fetch=gw, start_threads=False)
    virt = [T0 + 2 * M1 + 5000]
    clock = lambda: virt[0]                       # noqa: E731
    for i in range(3):
        gw.put(i, (100 + i, 101 + i, 99 + i, 100.5 + i, 2.0))
    gw.now = virt[0]
    run = SeriesRun(mgr, 'binance', 'BTCUSDT', 'M1', Reference('binance', 'BTCUSDT', 'M1', fetch=ref_ex), clock)
    run.series.step()
    events = []
    log = events.append
    N = 40
    for i in range(3, N):
        gw.put(i, (100 + i, 101 + i, 99 + i, 100.5 + i, 2.0))
        virt[0] = T0 + (i + 1) * M1 + 2000
        gw.now = virt[0]
        run.series.step()
        run.drain(log)
        if i == 20 + 3:                               # 3 candles after 20 was published, the venue revises it
            gw.truth[T0 + 20 * M1] = gw.candles[T0 + 20 * M1] = (120, 121, 119, 120.9, 2.0)
        run.schedule_all()
        run.poll_reference(log)
    virt[0] = T0 + (N + 1) * M1 + 60_000
    gw.now = virt[0]
    for _ in range(6):
        run.series.step()
        run.drain(log)
        run.schedule_all()
        virt[0] += 11_000
        run.poll_reference(log)
    t_end = virt[0]
    last_open = T0 + (N - 1) * M1
    run.poll_reference(log, budget=10_000)
    for o in run.ledger.universe(last_open):
        if o not in run.ledger.ref:
            run.ledger.on_reference(o, run.reference.get(o))
    s = run.ledger.summary(last_open)
    b = s['buckets']
    expected_ok = (s['exact'] and s['sum_of_buckets'] == s['universe']
                   and b['compared_mismatch'] == 2 and b['missing_reference'] == 1 and b['reference_error'] == 1
                   and b['corrected'] == 1 and b['not_published_reference_has'] == 1
                   and b['not_published_no_reference'] == 1 and s['duplicates'] == 0
                   and b['compared_equal'] == s['universe'] - 7)
    result = {'self_test': 'PASS' if expected_ok else 'FAIL', 'summary': s}
    if verbose:
        print(json.dumps(result, indent=1))
    return result


def parse_series(text):
    out = []
    for item in text.split(','):
        bits = item.strip().split(':')
        pid, tf = bits[0], bits[-1]
        symbol = bits[1] if len(bits) == 3 else DEFAULT_SYMBOL.get(pid, 'BTCUSDT')
        if pid not in A.PROVIDERS or pid == 'simulated' or tf not in T.FIXED_MS:
            raise SystemExit(f'bad series {item!r}: use provider[:SYMBOL]:TF, e.g. binance:BTCUSDT:M1')
        out.append((pid, symbol, tf))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    r = sub.add_parser('run')
    r.add_argument('--series', required=True)
    r.add_argument('--hours', type=float, default=3.0)
    r.add_argument('--out', default='qa-artifacts/v71/soak')
    r.add_argument('--transport', choices=['ws', 'rest'], default='ws')
    r.add_argument('--rotate-after-s', type=float, default=None, help='shorten the hub rotation to prove the marker')
    r.add_argument('--allow-long', action='store_true')
    p = sub.add_parser('plan')
    p.add_argument('--hours', type=float, default=3.0)
    sub.add_parser('self-test')
    a = ap.parse_args(argv)
    if a.cmd == 'plan':
        rows = plan_rows(a.hours)
        for row in rows:
            print(row)
        print(len(rows), 'series')
        return 0
    if a.cmd == 'self-test':
        return 0 if self_test()['self_test'] == 'PASS' else 1
    run_live(parse_series(a.series), a.hours, a.out, a.transport, a.rotate_after_s, a.allow_long)
    return 0


if __name__ == '__main__':
    sys.exit(main())
