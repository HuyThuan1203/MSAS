# Soak protocol: real final parity, 3 h per series, 24 h+ rotation (V7.1, issue I25)

Status: **tooling ready, long runs NOT executed.** V7.1 stabilization delivers the probe, the harness and this protocol. The 3 h and
24 h runs must be run later, against the **final release candidate** (a soak of an earlier commit certifies nothing).

## 1. Tools

| Tool | Purpose |
|---|---|
| `scripts/perf/v71_provider_reach.py` | Short read-only reachability probe per venue (REST time x3, one WS upgrade + first parsed frame, <= 20 s per endpoint). Records status, HTTP code, region-block label, latency and clock offset + uncertainty. Writes `qa-artifacts/v71/provider-reach.json`. No credentials, no proxy, no retry around a block. |
| `scripts/perf/v71_soak_plan.py plan` | Prints the 18-series plan and the finals per series for a given duration. |
| `scripts/perf/v71_soak_plan.py self-test` | Offline dry run with scripted faults. Must print `PASS` (the accounting is exact). Also run by `tests/test_v71_provider_soak.py`. |
| `scripts/perf/v71_soak_plan.py run --series a:SYM:TF,... --hours N` | The soak: real gateway path, independent REST reference, exact per-final accounting, stalls, rate limits, clock uncertainty, rotation log. Runs over 1 h need `--allow-long`. |
| `scripts/perf/v7_latency_probe.py` | Existing latency probe against the venue's own WS (Binance only). Kept for latency numbers; the soak harness is for parity coverage. |

## 2. What a run records for every series

The universe of a series is every candle that opened after the subscription and whose end + venue settle + 15 s grace is inside the run.
**Each universe member is in exactly one bucket, so nothing is hidden:**

| Bucket | Meaning |
|---|---|
| `compared_equal` | Published final, the reference returned the candle, OHLCV equal (relative tolerance 1e-9; a missing Volume equals only a missing Volume, never 0). |
| `compared_mismatch` | Published final, the reference returned a different candle. |
| `corrected` | Published final later followed by `candle.corrected`. The reference result for it is kept separately (`corrected_then_equal_to_reference`). |
| `missing_reference` | Published final the reference never returned (3 tries, 10 s apart). Not equal, not mismatch, counted and reported. |
| `reference_error` | Published final, the reference kept failing (network, rate limit). |
| `not_published_reference_has` | No final published but the reference has the candle: a hole in the gateway. |
| `not_published_no_reference` | Neither side has it (outage window): unobserved, not parity. |

Also recorded: final latency (final emit minus candle end on the provider clock), finality and transport mix (`final_native` / `final_settled`,
`ws` / `rest`), longest equal streak, duplicates, bootstrap finals ignored, feed stalls (every `feed.status` other than `live`, with duration),
rate-limit events (429/418, cooldown wording, hub `limit_hits`, reference rate limits), every hub connect classified `initial`,
`planned_rotation` (a reconnect with no new error) or `reconnect_after_error`, and clock offset + uncertainty **before and after** (one set of server
time samples per venue; the uncertainty is half the best round trip, plus half a second for venues with a 1 s clock such as Kraken).

Verdicts: `PASS` needs exact accounting, no mismatch, no correction, no gateway hole, no duplicate, no source change and at least one equal
comparison. Anything else is `REVIEW`. `promotion_eligible` is true only with `max_consecutive_equal >= 30` and zero corrections and zero mismatches.
The harness never edits `NATIVE_FINAL_EVIDENCE`: promotion is a reviewed code change (docs/v7/PROVIDER_MATRIX.md).

## 3. How to run it

Preconditions: the final candidate commit is checked out and recorded; a clean data directory (the harness uses a temporary one); the
host clock is NTP-synchronised; no VPN, proxy or region workaround; one process per host egress.

1. `python scripts/perf/v71_provider_reach.py` and keep the JSON. A venue that is blocked (451/403/reset) is **not** run: it stays BLOCKED/UNVERIFIED below.
2. `python scripts/perf/v71_soak_plan.py self-test` must print PASS.
3. **3 h per series** (one process; at most 6 series per process to keep the reference request rate low):
   `python scripts/perf/v71_soak_plan.py run --series binance:BTCUSDT:M1,binance_usdm:BTCUSDT:M1,okx:BTCUSDT:M1 --hours 3 --allow-long --out qa-artifacts/v71/soak`
4. **24 h+ extension** for the series that passed step 3 (at least one per venue that streams): `--hours 25 --allow-long`. The hub rotates every 23 h
   (`streaming.ROTATE_SECONDS`). The summary has `rotation.run_reached_marker` and the connect log; the extension counts only if a
   `planned_rotation` for every streamed hub appears after 23 h with the series still `PASS` afterwards.
5. Keep the JSONL and summary under `qa-artifacts/` (private, never committed). Only counts, status codes and the matrix go into the repository.

Rules that hold for every run: public market data only, no keys, no trading; no fallback provider (a fallback would restart the lineage and make
the run meaningless), no synthetic data; REST bootstrap/reconcile/settle stay on exactly as in production.

## 4. Acceptance (QA_ACCEPTANCE G7)

- For every certified series: 3 h with at least 30 finals compared (M1 gives 180, M5 gives 36, M15 only 12: M15 is cadence coverage, not promotion evidence).
- `compared_mismatch = 0`, `corrected = 0`, no gateway hole; `missing_reference` and `reference_error` are reported next to the coverage
  (`coverage_compared`), never subtracted. A series with more than 10 % of its finals not compared is reported as under-covered.
- Stalls, rate limits, final latency p50/p95/max and the clock uncertainty are reported with the result.
- A real provider that is blocked or unreachable stays **UNVERIFIED** and is reported as such; it is not a failure of the gateway and not a pass.
- Limitation to disclose with the results: the reference is independent in request, adapter instance and time, but it **shares the adapter's REST
  parser**; a parser defect would be common-mode. The parser is covered by the recorded-frame tests. A truly separate second source (the venue's own
  stream, as in `v7_latency_probe.py`) exists only for Binance.

## 5. The 18-series coverage matrix

Selection (`PLAN` in `scripts/perf/v71_soak_plan.py`): every venue at M1 and M5 (30 or more finals in 3 h), plus M15 at four venues for cadence
coverage. Status is from `scripts/perf/v71_provider_reach.py` on the QA host (Windows 11, one egress) and the 5 minute smoke on 2026-12-15 UTC:

- **AUTHORIZED**: public REST and WS reached with the gateway's own client, frames parsed by the adapter, nothing blocking seen. Run it.
- **UNVERIFIED**: reachable at least once, but not shown to be stable, or not tested from the egress that matters.
- **BLOCKED(reason)**: not allowed or not reachable; do not run.

| # | Provider (market) | TF | Transport in the run | Status | Note |
|---|---|---|---|---|---|
| 1 | `binance` (spot) | M1 | WS, native final (waiver) | AUTHORIZED | REST 200, WS 101. 4/4 equal in the smoke. Binance 451 seen on the macOS CI runner: UNVERIFIED from that egress |
| 2 | `binance` (spot) | M5 | WS, native final (waiver) | AUTHORIZED | same |
| 3 | `binance` (spot) | M15 | WS, native final (waiver) | AUTHORIZED | cadence only (12 finals) |
| 4 | `binance_usdm` (perpetual) | M1 | WS, native final | AUTHORIZED | REST 200, WS 101 |
| 5 | `binance_usdm` (perpetual) | M5 | WS, native final | AUTHORIZED | same |
| 6 | `bybit` (spot) | M1 | WS forming + REST final | UNVERIFIED | WS upgrade reset 4 times, then 101 in the probe; 5 resets in the smoke before it connected. Re-probe until stable; REST leg alone is AUTHORIZED (200). Bybit 403 seen on the macOS CI runner |
| 7 | `bybit` (spot) | M5 | WS forming + REST final | UNVERIFIED | same |
| 8 | `bybit_linear` (perpetual) | M1 | WS forming + REST final | UNVERIFIED | same endpoint family, same intermittent reset |
| 9 | `bybit_linear` (perpetual) | M5 | WS forming + REST final | UNVERIFIED | same |
| 10 | `bybit_linear` (perpetual) | M15 | WS forming + REST final | UNVERIFIED | same, cadence only |
| 11 | `okx` (spot) | M1 | WS forming + REST final | AUTHORIZED | REST 200 (gateway User-Agent), WS 101 on port 443; 4/4 equal in the smoke |
| 12 | `okx` (spot) | M5 | WS forming + REST final | AUTHORIZED | same |
| 13 | `okx` (spot) | M15 | WS forming + REST final | AUTHORIZED | cadence only |
| 14 | `coinbase` (spot) | M1 | REST only (no M1 stream) | AUTHORIZED | REST 200; the WS candles channel is M5 only |
| 15 | `coinbase` (spot) | M5 | WS forming (about 10 s updates) + REST final | AUTHORIZED | REST 200, WS 101 + data |
| 16 | `kraken` (spot) | M1 | WS forming + REST final | AUTHORIZED | REST 200, WS 101 + data; 4/4 equal in the smoke. Venue clock has 1 s resolution (uncertainty +-0.7 s) |
| 17 | `kraken` (spot) | M5 | WS forming + REST final | AUTHORIZED | same |
| 18 | `kraken` (spot) | M15 | WS forming + REST final | AUTHORIZED | cadence only |

Totals (none of the crypto cells is BLOCKED on this host):

| Total | AUTHORIZED | UNVERIFIED | BLOCKED |
|---|---|---|---|
| 18 | 13 | 5 | 0 |

Outside the 18: **XAU/USD, FX and US equities are BLOCKED(no free, credential-free, licensed source with a proven instrument)** in every
timeframe. See `PROVIDER_XAU_FX_EQUITY_AUDIT.md`. Coinbase H1 / M15, Kraken H1, Bybit H1 and the other H1 series exist in the adapters but are not in the 18
(3 finals in 3 h cannot support any parity claim).

## 6. Evidence so far (not certification)

| Item | Result |
|---|---|
| Probe, 7 venues | 7 of 7 REST 200 and WS 101 + a parsed data frame on the probe run (see PROVIDER_MATRIX.md for latencies and clock uncertainty) |
| Smoke, 324 s, 4 series (binance, okx, kraken, bybit at M1) | 16 of 16 finals compared equal, 0 missing, 0 corrected, 0 stalls; 7 planned rotations recorded with the rotation shortened to 150 s; 5 bybit connection resets |
| Dry run (`self-test`) | PASS: 37 universe members, each in exactly one bucket (30 equal, 2 mismatch, 1 corrected, 1 missing reference, 1 reference error, 1 gateway hole, 1 unobserved) |
| 3 h per series, 24 h with 23 h rotation | **NOT RUN**: must run against the final candidate |
