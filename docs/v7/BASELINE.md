# V7 baseline (G0)

The baseline commit is `d85bc7e` (origin/main, V6 merged via PR #5), which matches the execution pack baseline. The V7 work is on branch `feat/v7-realtime-ecosystem`.

## Quality gate on the baseline

`python scripts/qa_gate.py --browser --stress --require-node` gave **28/28 PASS**, with 0 FAIL and 0 SKIP. It covered:

- Python unit tests;
- every JavaScript structure suite, including the XAU40/XAU48 rolling regression, MSS/CISD, FVG, and V6 stream/oracle/checkpoint;
- the deterministic stress run;
- Playwright UI, SSE live parity, and the drawing-tools E2E (220/220).

Docker was not run (it is not installed on the workstation) and is outside this gate.

## Engine benchmark

The baseline engine benchmark is `analyzePrefix` over 50 000 bars:

- p50 0.0046 ms, p95 0.0216 ms, p99 0.034 ms, max 60.8 ms;
- 88 632 events and 10 538 FVGs;
- peak RSS 326 MB.

## Live latency on the baseline

The V6 baseline was measured with a 20-minute probe on Binance BTCUSDT M1:

- final latency p50 2 561 ms and p95 3 168 ms;
- forming info age p50 1 325 ms and p95 2 437 ms.

Full tables, the method and the V7 comparison are in LATENCY_BASELINE_AND_RESULTS.md.

## Root cause of the V6 delay

1. **Forming candle.** It comes from REST polling every `poll_seconds` (2 s), so the information shown is on average more than 1 s old, plus the round trip.
2. **Closed candle.** It waits for the per-venue finality settle (2 s on spot, 7 s on USD-M) and then for the next poll tick.
3. **Not the cause.** SSE fan-out and the browser engine were each well under 10 ms. The delay came entirely from data acquisition and finality, which is why G1 replaced them with the WebSocket dual path.
