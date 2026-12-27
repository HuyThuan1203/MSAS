# V7 latency: baseline and results

All numbers come from live probes against public market data on 2026-12-15, on one Windows workstation (Python 3.10.6, Node 24.12.0).
Raw probe captures stay in the private evidence store, outside the repository. Re-run them with the scripts named below.

## Method

- `scripts/perf/v7_latency_probe.py --path v6|v7 --provider binance|binance_usdm --minutes N`
  - Runs the real gateway path (V6 REST polling, or V7 WS dual path).
  - At the same time it runs an independent reference: the venue's own WebSocket kline and aggTrade streams.
  - It corrects the local clock against the venue server time, and records the offset and its uncertainty (about 85–175 ms).
- **Final latency** = wall time at `candle.closed` publish − candle end time.
- **Forming info age** = how old the price shown by the latest `candle.partial` is, measured against the reference trade stream.
- **Parity** = whether every gateway final is OHLCV-equal to the reference final.
- `scripts/perf/v7_browser_latency.py` drives Chromium and measures a venue event to the rendered frame.
- `scripts/perf/v7_load_test.py` runs a synthetic exchange with N series and M SSE clients, plus the engine worker.

## Binance spot BTCUSDT M1, 20 min each

| Metric | V6 (REST 2 s poll + settle) | V7 (WS dual path) | Venue reference WS |
|---|---|---|---|
| Final latency p50 | 2 561 ms | **112 ms** | 93 ms |
| Final latency p95 | 3 168 ms | **299 ms** | 324 ms |
| Final latency p99 | 3 354 ms | 2 133 ms ¹ | 3 582 ms ¹ |
| Forming info age p50 | 1 325 ms | **240 ms** | – |
| Forming info age p95 | 2 437 ms | **1 221 ms** | – |
| Forming price error p95 | 4.4 bps | **1.0 bps** | – |
| Final parity | 20/20 | 20/20 | – |
| Corrections after final | 0 | 0 | – |

¹ The p99 is a single network stall that the reference stream also saw, so it is not caused by the gateway.
Forming-age p99 (about 9.6 s on V7, 7.9 s on V6) comes from the same kind of stall episodes.

## Binance USD-M BTCUSDT M1

Each run below is 15 minutes, using the fixed `/market/stream` URL.
An earlier 20-minute run used the old `/stream` URL: it connected but carried no data, and it is not counted.

| Run | Final p50 / p95 (V7, REST-settled final) | Reference WS final p50 / p95 | Parity |
|---|---|---|---|
| r1 | 8 019 / 8 539 ms | 352 / 500 ms | 15/15 |
| r2 | 7 825 / 8 517 ms | 159 / 307 ms | 15/15 |
| **native, 10 min** | **235 / 287 ms** | 216 / 265 ms | 10/10, 0 corrections |

These runs used `ws_native_final=False`, so finals waited for the 7 s REST settle.
Because the stream final equalled the settled REST kline 30/30 times, USD-M now uses `ws_native_final=True` (see PROVIDER_MATRIX.md).
A 10-minute re-measurement with the native final gave final p50 235 ms (it was 7.8 s) and forming info age p50/p95 210/430 ms (p95 was about 5 s, because the next candle no longer waits for the REST settle).

## OKX spot BTC-USDT M1, 8 min

- 8/8 stream `confirm=1` candles were OHLCV-equal to the REST final.
- The WS final arrived 266–1 186 ms after close; the REST final arrived about 2.6 s after close.
- The WS partial interval p50 was 836 ms.
- OKX stays on REST settle, because 8 samples are too few to trust the native final.

## One-hour soak (Binance spot, two series at the same time)

Commit `9c5cae7`, 60 min each, REST reconcile every 30 s.

| Metric | BTCUSDT M1 | ETHUSDT M5 |
|---|---|---|
| Finals published | 60 | 12 |
| Final latency p50 / p95 / p99 / max | 131 / 277 / 331 / 361 ms | 151 / 328 / 351 / 357 ms |
| Reference WS final p50 / p95 | 118 / 260 ms | 154 / 329 ms |
| Forming info age p50 / p95 / p99 | 374 / 1 342 / 1 840 ms | 500 / 1 910 / 3 462 ms |
| Finals equal to the reference | 28 of 28 compared | 6 of 6 compared |
| Corrections after final | 0 | 0 |

The reference connection recorded only 28 and 6 finals in that hour, so 32 and 6 finals have no independent comparison.
The owner reduced the soak from 3 hours to 1 hour. The 24 h extension was not run.

## Browser end to end (Chromium, 15 min per run, Binance spot BTCUSDT M1, localhost)

Forming updates are sent at most every 50 ms. Commit `8a03a7e` is the first one with the history-gap fix.

| Segment | `9c5cae7` p50 / p95 | `8a03a7e` p50 / p95 |
|---|---|---|
| Gateway receive → rendered frame (forming) | 6 / 61 ms | **0 / 54 ms** |
| Gateway receive → rendered frame (closed) | – / 28 ms | 11 / 28 ms |
| Venue event → rendered frame | 120 / 180 ms | 153 / 217 ms |
| Candle end → closed candle rendered | 151 / 191 ms | 173 / 240 ms |
| Gateway receive → durable commit | – / 12.3 ms | 7 / 20.2 ms |
| Engine per closed bar | – / 0.6 ms | 0.2 / 0.3 ms |

The second run had 2 991 events, 15 closed candles and no page errors, while the full test gate ran on the same machine.
Its commit p95 (20.2 ms) is just over the 20 ms target, on 15 samples. The venue times carry a clock uncertainty of about 85 ms.
With the earlier forming cadence, receive → frame p95 was 115 ms, above the 100 ms target.

## Load test

Synthetic exchange, 100 series × 20 SSE clients, 120 s, with the engine worker on.

| Metric | Value |
|---|---|
| Finals delivered | 11 900 / 11 900 |
| Gaps, resyncs, errors | 0 / 0 / 0 |
| Publish → client `candle.closed` p50 / p95 / p99 | 41 / 110 / 179 ms |
| Partial p95 | 91 ms |
| Engine round trip p50 / p95 | 70 / 288 ms (queue 0) |
| CPU | 162 % of one core |
| RSS | 93 → 421 MB |

The independent QA repeated the load on `9c5cae7` for 60 s: 5 900 / 5 900 finals, closed p50 / p95 / p99 32 / 79 / 109 ms, CPU 146 % of one core.
The 500 series / 100 clients stretch goal was not run.

The first load run found three defects, all fixed before the run above:

- The listen backlog was 5, which caused connection refusals; it is now 128.
- The engine round trip p50 was 13.7 s; requests are now pipelined in batches of 128.
- That pipelining first deadlocked on full pipes; writes now go through a helper thread.

Isolated engine throughput rose from 541 to 929 requests/s.

## Engine (G0 bench, unchanged)

The 50 000-bar replay `analyzePrefix` step has p95 0.022 ms and max 60.8 ms (the first JIT run).

## Not measured

- Real iPhone and Telegram delivery latency (blocked: no device or credentials).
- A WS soak longer than 1 hour, and the 23 h connection rotation on a live venue (rotation is covered by unit tests only).
