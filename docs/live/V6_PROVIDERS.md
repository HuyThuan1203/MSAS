# V6 public candle adapters • candidate

Technical references consulted 2026-12-14 UTC. For private local analysis only where the operator has permission. No public data dumps, external redistribution, account calls or API keys. An anonymous endpoint does not establish a commercial license, availability in a specific region or a zero-cost subscription. Check local terms and entitlements before opting in. Do not expose the gateway to others. Commercial rights, fee schedules for a specific user and region-specific availability remain unverified.

## Activation and rollback

Keep `realtime.additional_providers` empty (default) unless authorized. To enable a venue, add its exact ID, e.g. `"additional_providers": ["kraken"]` inside the existing realtime configuration and restart. Realtime must itself be enabled. Only configured providers are offered in the live selector. To revert, remove the new entries, their autostarts and any new default, then restart. Leave existing local venue folders intact. New IDs cannot fall back to other venues. Binance Spot and Bybit Spot retain separate physical stores and switch lineage on fallback.

## Scope and evidence

All new adapters implement the same REST provider interface for M1/M5/M15/H1, BTC, ETH and SOL, UTC 24/7, last-trade OHLC and base-asset volume (null when absent). The UI uses canonical symbols without separators. Venue allowlists are conservative, not listing discovery. Prices pass through the existing Python float contract, without additional rounding. Exact exchange decimal strings and tick size are not retained. No alternate index, mark, stablecoin or fiat quotes are substituted. Upper limits below are **application** limits per page including any partial. Bootstrap uses one page. Smaller bootstrap windows may yield different context than requested. Polling uses a bounded cursor with overlap and the shared persistent revision store. Server time sampled before the page must reach the exclusive candle end. Explicitly partial rows stay outside analysis.

| Provider ID and market | Canonical → venue | Page and additional finality checks | Validation |
|---|---|---|---|
| binance, bybit Spot | BTCUSDT → BTCUSDT | Existing 1000 limit, millisecond start. Bybit newest first, bounded end | Existing offline gateway suite. See acceptance report for capture |
| okx Spot | BTCUSDT → BTC-USDT | 100, exclusive after/before in ms, confirm=1 required | Offline tested + short public REST smoke |
| coinbase Advanced Spot | BTCUSD → BTC-USD | 350, inclusive second window, no explicit final flag. Request no-cache and reconcile on overlap | Offline tested + short public REST smoke |
| kraken Spot | BTCUSD → XBTUSD | 720, since in seconds, last row always excluded from analysis. Older gaps outside vendor history cannot be recovered | Offline tested + short public REST smoke |
| binance_usdm USD-M perpetual | BTCUSDT → BTCUSDT | 499, fapi v1 startTime in ms | Offline tested + short public REST smoke |
| bybit_linear USDT perpetual | BTCUSDT → BTCUSDT | 1000, category=linear, bounded ms range | Offline tested, live blocked by HTTP 403 on Bybit clock. Do not bypass |

No new venue qualifies as fully live verified. Initial BTC M1 reads on four venues each returned five ordered rows, four closed, and matching two-row historical pages. No all-symbol browser soak, cross-region tests or long-run finality evidence. Public smoke does not certify latency. Synthetic tests exercise each venue through manager subscription, gap repair, correction, duplicate, outage and recovery. The underlying HTTP helper handles Retry-After and status classification. Process-local pacing is shared by host (Kraken ≥1.05 s/request, Coinbase 0.51, OKX 0.26, USD-M 0.21, Bybit 0.025, Binance Spot 0.04). Independent processes and other applications can still exceed IP budgets. Bybit 403 imposes a minimum ten-minute host cooldown. WebSockets remain deferred pending disconnect, reconciliation, sequence, packaging and soak validation. Binance x and Bybit confirm are documented finality flags but are not consumed by this REST implementation.

```sh
python -m unittest discover -s tests -p test_v6_providers.py -v
# Explicit network access only when permitted. Select only authorized venues.
python scripts/perf/v6_provider_smoke.py binance_usdm kraken coinbase okx
```

## Official references and remaining blocks

- [OKX V5](https://www.okx.com/docs-v5/en/) history-candles (20/2 s by IP), public time, [API agreement](https://www.okx.com/help/okx-api-agreement). Respect domain and jurisdiction restrictions.
- [Kraken OHLC](https://docs.kraken.com/api-reference/market-data/get-ohlc-data), [time](https://docs.kraken.com/api-reference/market-data/get-server-time), [rate guidance](https://support.kraken.com/gb/articles/206548367-what-are-the-api-rate-limits-), [terms guidance](https://docs-legacy.kraken.com/api/docs/guides/global-intro/).
- [Coinbase endpoints and cache](https://docs.cdp.coinbase.com/coinbase-app/advanced-trade-apis/rest-api), [candles](https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/public/get-public-product-candles), [terms](https://www.coinbase.com/legal/market_data). Exact account/IP budget not established. No authorization for third-party display assumed.
- [Bybit Kline](https://bybit-exchange.github.io/docs/v5/market/kline), [IP rules](https://bybit-exchange.github.io/docs/v5/rate-limit) (600/5 s by default), [WS](https://bybit-exchange.github.io/docs/v5/websocket/public/kline), [API terms](https://www.bybit.com/common-static/compliance/legal/BYBIT/df1923006718fbba8ba70d7d762b9866.pdf).
- [Binance Spot streams](https://developers.binance.com/docs/binance-spot-api-docs/web-socket-streams), [USD-M klines](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Kline-Candlestick-Data), [official connector endpoint references](https://github.com/binance/binance-futures-connector-python/blob/main/binance/um_futures/market.py). Check current exchangeInfo request weights and regional terms before activation. This app does not dynamically negotiate quota.
- **Blocked, not implemented** — [OANDA practice](https://developer.oanda.com/rest-live-v20/instrument-ep/) and [Twelve Data FX](https://support.twelvedata.com/en/articles/12520817-forex-api-v2). Missing verified account access, instrument availability, quote basis and session/holiday calendar. A 24/7 recovery loop would misreport closures. [Dukascopy](https://www.dukascopy.com/) historical import deferred pending authorized dataset and use rights. Never splice another venue's history.
