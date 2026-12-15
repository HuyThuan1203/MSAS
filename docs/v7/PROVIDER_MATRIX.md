# V7 provider matrix

| Provider id | Venue | Bootstrap and repair | Stream | Native final used | Evidence |
|---|---|---|---|---|---|
| `binance` | Binance spot | REST klines | `wss://stream.binance.com:9443/stream`: kline + aggTrade | **yes** (`k.x`), waiver | 20/20 equal to REST, 0 corrections (20 min): below the 30 rule |
| `binance_usdm` (opt-in) | Binance USD-M perpetuals | REST `/fapi` klines, 7 s settle | `wss://fstream.binance.com/market/stream`: kline + aggTrade | **yes** since 2026-12-15 | 30/30 equal to REST settled (2 × 15 min), then 10/10 with native final, final p50 235 ms |
| `okx` | OKX spot | REST candles, 2 s settle | `wss://ws.okx.com:8443/ws/v5/business` candle channel, text ping | no (provisional) | 8/8 equal (8 min): too few samples |
| `bybit` | Bybit spot | REST | none | – | REST only |
| `coinbase` | Coinbase | REST | none | – | REST only |
| `kraken` | Kraken | REST | none | – | REST only |
| `simulated` | local | generator | none | – | tests only |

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
- How to promote: collect >= 30 consecutive equal finals (`scripts/v7_latency_probe.py` or an equivalent probe), record them in `NATIVE_FINAL_EVIDENCE` and in the table above, flip `ws_native_final`, update `tests/test_v7_stream.py::TestUntrustedStreamFinal.test_native_final_defaults` and `tests/test_v71_stream_promotion.py`. Real 3 h / 24 h parity is G7.
- **Data rights:** only public market data endpoints are used. There are no API keys, no account endpoints and no trading.
  - Each venue's terms apply to redistribution. See SECURITY_AND_DATA_RIGHTS.md.

## Known venue quirks

- USD-M `/stream` (without `/market`) accepts the connection but has carried no market data since the 2026 endpoint split.
- OKX candle pushes about every 0.8 s. The OKX adapter does not use trades, so the forming candle updates more slowly than on Binance.
