# XAU / FX / equities: source audit (V7.1, issue I24)

Status: **BLOCKED for every candidate. No code was written and no non-crypto adapter exists.**
Audit date: 2026-12-16 (local; 2026-12-15 UTC). Research only: public web pages were read, no endpoint of any
data vendor was called, no key was requested or used, nothing was scraped.

## Rule applied

An XAU / FX / equity series may be added only when all of these are proven for one named source:

1. a free tier that is **publicly accessible without a credential that the owner has not supplied**;
2. the exact **instrument** (for example XAU/USD spot, not a gold ETF or a crypto gold token), market, session and price basis;
3. **licence terms that allow the use MSAS makes of it** (display in the chart, live notifications), recorded with URL and date;
4. an OHLC granularity that matches the series (M1/M5/M15/H1), live or with an honest, labelled delay.

If any item fails, the answer is BLOCKED with the reason. A BLOCKED source is not bought, not scraped, not routed
through a proxy, and **never replaced by a crypto instrument** (no XAU CFD mapped to a crypto symbol, no gold token
shown as XAU, no "LIVE" label on delayed or unlicensed data). Crypto release is qualified separately.

## Candidates

| Candidate | What the official page says (URL, read 2026-12-16) | Instrument and OHLC fit | Licence for MSAS use | Verdict |
|---|---|---|---|---|
| Twelve Data, Basic (free) | https://twelvedata.com/pricing: "API requests: 8 (800 a day)", "Websockets: 8 trial", commodities market data **not included**, forex and US equities listed, Basic is for "Internal non-display usage" and "is not licensed for commercial use". The page does not say whether a key is required; no key was requested or used. | XAU is a commodity: not in Basic. Forex/equities intraday OHLC availability on Basic is not stated. | **Non-display**: showing the data in the MSAS chart or in notifications is outside the licence. | **BLOCKED**: XAU not included in Basic, display not licensed; any key would be a credential the owner has not supplied. |
| Alpha Vantage, free | https://www.alphavantage.co/support/#api-key: free key, "25 API requests per day", realtime and 15-minute delayed US market data are premium-only; use implies the Terms of Service. | 25 requests/day cannot serve even one M1 series (1 440 candles/day). Realtime US equities are premium. | Terms of Service not read in full; no display/redistribution grant found on the support page. | **BLOCKED**: free key is a credential the owner has not supplied, quota is about 2 orders of magnitude too small, realtime is premium. |
| Finnhub, free | Docs landing page https://www.finnhub.io/docs/api only says "Free APIs for realtime stock, forex, and cryptocurrency"; it does not say which endpoints are free. Third-party reports (a GitHub issue and vendor comparisons, not official) say stock candles answer 403 on the free plan. No statement found that XAU forex candles are free. | Entitlement of forex/XAU candles on the free plan is **not established**. | Terms of use not located. | **BLOCKED (entitlement unproven)**: cannot prove instrument + entitlement + licence; key requirement not stated on the page read. |
| Dukascopy historical export | https://www.dukascopy.com/swiss/english/marketwatch/historical/ could not be fetched (connection reset). The Terms of Use found by search (https://www.dukascopy.com/swiss/english/legal-pages/important-disclaimer/, only search excerpts read) are a general disclaimer (use of downloaded data is at the user's risk); nothing found about automated download of the `datafeed` files, rate limits or redistribution. | Historical export, not a live feed. | **Not established.** Automated bulk access is not documented as allowed. | **BLOCKED**: no licence for automated use found; not live. |
| Stooq CSV | https://stooq.com/q/d/?s=xauusd returned an empty page to the fetch tool. No terms text could be read. | Daily/intraday CSV existence not confirmed here. | **Unknown.** | **UNVERIFIED**: licence text could not be read, so it is not used. |
| ECB euro reference rates | https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html: one reference rate per currency per working day (about 14:10 CET concertation, published about 16:00 CET), "for information purposes only", use for transactions "strongly discouraged"; the reuse licence is on a separate Disclaimer & Copyright page that was not read. | A **single daily rate**, not OHLC, not intraday, no XAU. | Not established. | **BLOCKED**: wrong granularity, wrong instrument set. |
| Crypto venues' gold products (tokenised gold, gold-linked perpetuals) | Not evaluated against any doc. | They are crypto instruments with their own price basis, session and counterparty. | n/a | **EXCLUDED by rule**: never shown or stored as XAU/USD. If an owner ever wants one, it needs its own provider id and an explicit label such as "Bybit XAUUSDT linear perpetual", and passes the crypto qualification, not this audit. |
| Yahoo Finance and similar unofficial endpoints | No official public API found. | n/a | Not evaluated; scraping or unofficial use is not allowed by the task rules. | **EXCLUDED**. |
| Paid feeds (OANDA, LSEG, Polygon, ICE ...) | Not contacted. | n/a | Paid. | **BLOCKED, not purchased** (owner decision). |

## Result

| Market | Status | Reason |
|---|---|---|
| XAU/USD spot | **BLOCKED** | No free, credential-free source with a proven instrument, session and a licence that allows display. |
| FX majors | **BLOCKED** | Same. The only keyless official source read (ECB) is a daily reference rate. |
| US equities | **BLOCKED** | Free tiers are key-gated, delayed or non-display licensed. |

What would unblock it (owner action, not done here):

- an owner-supplied key for a named vendor **plus** written confirmation that the plan's licence covers display of the
  specific instrument in MSAS (Twelve Data's free plan explicitly does not);
- or a paid/licensed feed approved by the owner;
- then the adapter would follow the same road as the crypto ones: public/limited-scope docs verified first, REST-final,
  recorded-frame tests, reachability probe (`scripts/perf/v71_provider_reach.py` gets a new row), soak per `SOAK_PROTOCOL.md`.

Until then the UI must keep offering crypto providers only, and the provider matrix lists these markets as BLOCKED.
