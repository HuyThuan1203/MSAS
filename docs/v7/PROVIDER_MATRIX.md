# V7 provider matrix

| Provider id | Venue | Bootstrap and repair | Stream | Native final used | Evidence |
|---|---|---|---|---|---|
| `binance` | Binance spot | REST klines | `wss://stream.binance.com:9443/stream`: kline + aggTrade | **yes** (`k.x`), waiver | 20/20 equal to REST, 0 corrections (20 min): below the 30 rule |
| `binance_usdm` (opt-in) | Binance USD-M perpetuals | REST `/fapi` klines, 7 s settle | `wss://fstream.binance.com/market/stream`: kline + aggTrade | **yes** since 2026-12-15 | 30/30 equal to REST settled (2 x 15 min), then 10/10 with native final, final p50 235 ms |
| `okx` | OKX spot | REST candles, 2 s settle | `wss://ws.okx.com/ws/v5/business` (port 443): candle + trades-all, text ping | no (provisional) | 8/8 equal (8 min): too few samples |
| `bybit` | Bybit spot | REST klines | `wss://stream.bybit.com/v5/public/spot`: kline + publicTrade (V7.1) | no: forming only until evidence | none yet (REST-final) |
| `bybit_linear` (opt-in) | Bybit USDT perpetual | REST klines | `wss://stream.bybit.com/v5/public/linear`: kline + publicTrade (V7.1) | no | none yet |
| `coinbase` (opt-in) | Coinbase Advanced spot | REST candles | `wss://advanced-trade-ws.coinbase.com`: `candles` (**M5 only**, no closed flag) + heartbeats (V7.1) | **never**: the channel has no final flag | none (forming only) |
| `kraken` (opt-in) | Kraken spot | REST OHLC | `wss://ws.kraken.com/v2`: `ohlc` 1/5/15/60 (no closed flag) (V7.1) | **never**: the channel has no final flag | none (forming only) |
| `simulated` | local | generator | none | - | tests only |
| XAU / FX / equities | - | - | - | - | **BLOCKED**, see PROVIDER_XAU_FX_EQUITY_AUDIT.md |

## Rules that apply to every provider

- **Native final** means the stream's own closed flag publishes `candle.closed` with `finality=final_native`. That only happens after:
  - an OHLC validity check;
  - an exact-next-index check (a gap or reorder is held until REST repairs it);
  - a durable store append.
- When a provider has no native final (or the stream is down), finals come from the REST settle rule (`final_settled`).
- REST is never switched off:
  - it bootstraps history;
  - it reconciles every `realtime.ws_reconcile_seconds` (30 s);
  - it re-checks each final at end + settle.
  - Any difference produces `candle.corrected`, and the engine replays from it.
- **Promotion rule (enforced in code, V7.1):**
  - A venue's closed flag may publish `final_native` only with at least `NATIVE_FINAL_MIN_EQUAL` (30) consecutive finals equal to the settled REST kline and 0 corrections, per venue and market (the provider id encodes both).
  - The evidence lives in `NATIVE_FINAL_EVIDENCE` (`market_gateway/adapters.py`). `ws_native_final = True` alone does nothing: `native_final_allowed()` also needs eligible evidence. A provider without evidence stays REST-final.
  - `binance` (spot) carries an explicit **waiver**: V7.0 shipped it with 20/20, below the threshold. It is honoured by default; `realtime.strict_native_final = true` ignores waivers and makes it REST-final. Owner decision: keep the waiver until G7 reaches 30, or demote now.
  - OKX (8/8) stays REST-final.
  - REST stays on for every provider (bootstrap, reconcile every `ws_reconcile_seconds`, re-check at end + settle). Any difference gives `candle.corrected`.
  - Live comparison is reported per series (`status_view()['native_final']['live_parity']`, metrics `msas_series_native_final_*_total`): `compared`, `equal`, `corrected`, `missing_reference` (REST answered past the candle without it), `streak`, plus `unverified` (not yet checked).
- How to promote: collect >= 30 consecutive equal finals (`scripts/perf/v71_soak_plan.py` or `scripts/perf/v7_latency_probe.py`), record them in `NATIVE_FINAL_EVIDENCE` and in the table above, flip `ws_native_final`, update `tests/test_v7_stream.py::TestUntrustedStreamFinal.test_native_final_defaults` and `tests/test_v71_stream_promotion.py`. Real 3 h / 24 h parity: `SOAK_PROTOCOL.md`.
- **Hub supervision (V7.1):**
  - Backoff is bounded exponential (2 s .. 30 s) with +-20 % jitter.
  - HTTP 429/418 or a close with code 1008/1013 start an escalating cooldown (60 s up to 5 min); `Retry-After` is honoured.
  - 403/451 are retried only every 5 min. Nothing is retried with other headers, paths or proxies.
  - Each venue has a rolling connect budget and a floor between connects.
  - The failure counter resets after a connection that lived 60 s and delivered data.
  - One unparsable frame is dropped and counted; 5 in a row reconnect.
  - A series with no channel for its timeframe registers nothing and stays on REST (it is never marked stream-owned).
- **Data rights:** only public market data endpoints are used. There are no API keys, no account endpoints and no trading.
  - Each venue's terms apply to redistribution. See SECURITY_AND_DATA_RIGHTS.md.

## V7.1 WebSocket adapters (I23): what was verified

Docs were read on 2026-12-16 (local time; 2026-12-15 UTC). Reachability and frames were measured the same day from the QA host
(Windows 11, one residential egress, no proxy, the gateway's own User-Agent) with `scripts/perf/v71_provider_reach.py`. The raw report
stays in `qa-artifacts/` (not in git); only counts and status codes are recorded here.

| Venue / adapter | Official docs used | Subscribe / keepalive | Limits honoured | Reach from this host (REST / WS) | Finality mode | Offline tests |
|---|---|---|---|---|---|---|
| Bybit spot + linear | https://bybit-exchange.github.io/docs/v5/ws/connect , .../websocket/public/kline , .../websocket/public/trade | message `{"op":"subscribe","args":[...]}`, at most 10 args per request (chunked); ping `{"op":"ping"}` (docs: every 20 s; idle cut after 10 min) | under 500 connections / 5 min / domain (we cap at 100 per 10 min); spot and linear never share a hub or a lineage | **200 / 101 on the probe run, but the first 4 gateway-client upgrade attempts were reset (WinError 10054) and in the 5 min smoke the bybit hub needed 5 resets (about 60 s) before it connected.** Intermittent: UNVERIFIED | REST-final; `confirm` is forming-only until 30 equal / 0 corrections exist | `tests/test_v71_provider_bybit.py` (19) |
| Coinbase | https://docs.cdp.coinbase.com/coinbase-app/advanced-trade-apis/websocket/websocket-overview , .../websocket-channels , .../websocket-rate-limits , https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/websocket/candles | one channel per subscribe message (candles, then heartbeats); disconnected without a subscribe within 5 s; idle channels close in 60-90 s so `heartbeats` is subscribed | 8 connections / s and 8 unauthenticated messages / s per IP (we cap at 60 connects per 10 min, 1 s floor); `sequence_num` per connection: reorder/duplicate dropped, gap counted | 200 / 101 + data (first data about 1.7 s) | **forming only, M5 only.** No closed flag; M1/M15/H1 series register no stream and stay on REST | `tests/test_v71_provider_coinbase.py` (13) |
| Kraken | https://docs.kraken.com/api/docs/websocket-v2/ohlc , .../websocket-v2/ping , https://docs.kraken.com/api/docs/guides/spot-ws-intro | `{"method":"subscribe","params":{"channel":"ohlc","symbol":[...],"interval":N}}` (one message per interval); app ping `{"method":"ping"}`; idle close about 1 min | about 150 connection attempts / rolling 10 min per IP, else a 10 min ban (we cap at 60); no reconnect faster than every 5 s after a drop (floor 5 s) | 200 / 101 + data (first data about 0.9 s) | **forming only.** `ohlc` has no closed flag (`timestamp` is the deprecated interval END; `interval_begin` is used) | `tests/test_v71_provider_kraken.py` (12) |
| OKX (cadence) | https://www.okx.com/docs-v5/en/ (WebSocket overview), https://www.okx.com/docs-v5/log_en , https://www.okx.com/help/changes-to-v5-api-websocket-subscription-parameter-and-url | `{"op":"subscribe",...}`; text `ping` / `pong` (under 30 s); notice 64008 = reconnect for an upgrade (forces a reconnect), 64010 = port 8443 retired | 3 connection requests / s per IP, 480 subscribe/unsubscribe per connection per hour (we cap at 60 connects per 10 min) | 200 / 101 + data (REST needs the gateway User-Agent: a bare Python-urllib agent got 403) | unchanged: REST-final (8/8 is below 30). Forming cadence now uses `trades-all` trades | `tests/test_v71_provider_okx.py` (15) |

Notes:

- **OKX port 8443 is retired for the public internet from 2026-10-31** (https://www.okx.com/docs-v5/log_en). The adapter used `:8443`; it now uses
  `wss://ws.okx.com/ws/v5/business`. A live subscribe on `:8443` still returned notice 64010 on 2026-12-15 UTC, so the old URL was about to break.
- **OKX `trades-all`** was verified by a live subscribe on the business endpoint (2026-12-15 UTC), but its section of the OKX docs page could not be
  fetched (the page is about 400 000 characters and the tool truncates it). It is live-verified, doc-unverified. A rejected subscribe is only counted
  (`venue.rejected` in the hub status); the candle channel keeps working.
- Bybit WS frames of the probe run were parsed by the real adapter (1 data frame, 0 unparsable) for both spot and linear, so the documented
  shapes match the live ones.
- Coinbase candle updates were measured about every 10 s (3 updates in 25 s), not "updated every second" as the channel overview says. Forming
  candles for Coinbase are therefore slow, and only M5 has them.
- The hub never stitches venues: each provider id has its own hub (`ws_url`), its own lineage and its own store folder. A fallback venue restarts an
  independent history (manager behaviour; covered for the new adapters by `tests/test_v71_provider_bybit.py::TestBybitSeries`).
- No new adapter uses a native final. Coinbase and Kraken cannot (no flag). Bybit and the existing OKX need `NATIVE_FINAL_MIN_EQUAL` equal finals and
  zero corrections first (`SOAK_PROTOCOL.md`).

## Reachability and 5 minute smoke (QA host, 2026-12-15 UTC)

Counts and status codes only. No raw rows are stored in the repository.

| Provider | REST status / min RTT | WS upgrade / first data | Clock offset (server - local) +- uncertainty |
|---|---|---|---|
| `binance` | 200 / 209 ms | 101 / 718 ms | +74 ms +- 105 ms |
| `binance_usdm` | 200 / 457 ms | 101 / 398 ms | +208 ms +- 229 ms |
| `bybit` | 200 / 212 ms | 101 / 531 ms (intermittent resets, see above) | +90 ms +- 106 ms |
| `bybit_linear` | 200 / 200 ms | 101 / 460 ms (same) | +90 ms +- 100 ms |
| `okx` | 200 / 238 ms | 101 / 524 ms | +94 ms +- 119 ms |
| `coinbase` | 200 / 422 ms | 101 / 1 700 ms | +109 ms +- 211 ms |
| `kraken` | 200 / 363 ms | 101 / 918 ms | -858 ms +- 682 ms (the venue clock has 1 s resolution) |

No HTTP 451 and no 403 was seen from this host. Binance 451 and Bybit 403 were seen on the macOS CI runner; that egress is UNVERIFIED here.

`scripts/perf/v71_soak_plan.py run` smoke, 324 s, binance / okx / kraken / bybit M1, WS transport, no fallback provider, independent REST reference:

- 4 finals per series, **16 of 16 compared equal**, 0 missing reference, 0 corrected, 0 stalls, 0 rate limits.
- 7 planned rotations were recorded with the hub rotation shortened to 150 s, so the rotation marker works.
- 0 connection errors on binance / okx / kraken; 5 connection resets on bybit before its first connect.
- 4 samples per series is a wiring check, **not** parity evidence (the rule needs 30).

## Known venue quirks

- USD-M `/stream` (without `/market`) accepts the connection but has carried no market data since the 2026 endpoint split.
- OKX candle pushes about every 0.8 s; since V7.1 the adapter also subscribes `trades-all`, so the forming close follows trades.
- Bybit: a WS upgrade can be reset by the network edge (WinError 10054) several times in a row and then succeed. The hub backs off and the series
  stays on REST meanwhile.
