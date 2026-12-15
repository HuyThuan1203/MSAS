# V6 candle finality settle (measured, provisional)

## Problem

A candle was marked closed when the provider clock passed its end (`now >= end`).
Venue REST klines keep aggregating trades for a short time after the end. The
engines therefore sometimes analysed a preliminary High/Low/Close, and the
venue's final values arrived later as `candle.corrected` (repaint risk for
Close-based S+ and for swings).

Evidence, 2.5 h live soak on 2026-12-14 (Binance/Bybit, BTC/ETH/SOL, M1/M5/M15):
24 closed candles were later corrected, 19 of them with an OHLC change (not only
volume). On Binance ETHUSDT M1 the rate was 14 of 145 closes. The first receipt
came 0.2-2.3 s after the end and the correction 3.4-7.3 s after it. None of
these corrections changed the Major/Internal state in that run.

## Measurement

`finality_probe.py` (private tooling; raw output kept outside the repository)
polled each venue's REST M1 kline from end-1 s to end+20 s (every 0.4 s; Coinbase
0.5 s, Kraken 1 s) and compared each sample with the value read at end+55 s.
The measurement ran for 30 min on 2026-12-15 and covered 442 candles.

| venue | candles | still changing after end | of which OHLC | last change seen (ms after end) | settle |
|---|---|---|---|---|---|
| binance | 88 | 16 | 12 | 1098 | 2000 |
| binance_usdm | 59 | 57 | 52 | 6117 | 7000 |
| bybit | 89 | 5 | 4 | 689 | 1500 |
| bybit_linear | 57 | 4 | 3 | 3077 | 4000 |
| okx | 60 | 17 | 16 | 1193 | 2000 |
| coinbase | 59 | 1 | 1 | 551 | 1500 |
| kraken | 30 | 6 | 5 | 30 | 1000 |

Each settle value is the largest last change seen, plus one probe interval
(the true last change lies before the next sample), plus a margin.

## Rule

A bar is closed only when `provider clock >= end + finality_settle_ms`. This is
`Provider.finality_settle_ms` per adapter, and you can override it with
`realtime.finality_settle_ms: {"<provider>": ms}`. While a bar settles, the
gateway shows it as the forming candle, and its status stays `live`. The poll
scheduler wakes at `end + settle`. A late venue revision is still delivered
as `candle.corrected`. This is a data-finality rule only: no trading rule changes.

## Cost and limits

- Close-to-display latency rises by about the settle value. The largest rise is binance_usdm, at about 7 s.
- 30 minutes is a small sample, so the values are provisional. Rerun the probe, and keep watching the
  `candle.corrected` count in soaks.
- WebSocket klines with the venue's own final flag (Binance `k.x`, Bybit `confirm`,
  OKX `confirm`) would remove the settle wait. That remains a V6 follow-up.
