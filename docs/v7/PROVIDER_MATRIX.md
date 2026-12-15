# V7 provider matrix

| Provider id | Venue | Bootstrap and repair | Stream | Native final used | Evidence |
|---|---|---|---|---|---|
| `binance` | Binance spot | REST klines | `wss://stream.binance.com:9443/stream`: kline + aggTrade | **yes** (`k.x`) | 20/20 equal to REST, 0 corrections (20 min) |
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
- How to promote a provider to native final:
  - get at least 30 consecutive equal finals from `scripts/v7_latency_probe.py` (or an equivalent parity probe), with 0 corrections;
  - record them here;
  - flip `ws_native_final` in `market_gateway/adapters.py`;
  - update `tests/test_v7_stream.py::TestUntrustedStreamFinal.test_native_final_defaults`.
- **Data rights:** only public market data endpoints are used. There are no API keys, no account endpoints and no trading.
  - Each venue's terms apply to redistribution. See SECURITY_AND_DATA_RIGHTS.md.

## Known venue quirks

- USD-M `/stream` (without `/market`) accepts the connection but has carried no market data since the 2026 endpoint split.
- OKX candle pushes about every 0.8 s. The OKX adapter does not use trades, so the forming candle updates more slowly than on Binance.
