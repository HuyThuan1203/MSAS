# MSAS V7 security and data rights

## Secrets

* No secret is stored in the repository, the config file or logs.
* `MSAS_API_TOKEN` (API access) and `MSAS_TELEGRAM_BOT_TOKEN` (bot) come from the
  environment only (`ops/env.private.example` holds placeholders).
* The server redacts `token=` from request logs; the notifier redacts bot tokens
  from errors; pairing codes are stored as SHA-256 only.

## API access

* With `MSAS_API_TOKEN` set, every `/api/*` route except `/api/health` needs
  `Authorization: Bearer`, the HttpOnly `SameSite=Strict` cookie set by
  `/?token=`, or `?token=` (EventSource). 10 failures per minute per IP -> 429.
* `MSAS_REQUIRE_TOKEN=1` (set by the private service image) refuses to start
  without a token. A non-loopback bind without a token prints a warning.
* Not done here: TLS termination (owner chooses reverse proxy or VPN), token
  rotation UI, per-device tokens. Recommended access: private VPN; no public
  binding without owner authorization.

## Market data rights

* Only public, unauthenticated market-data endpoints are used (Binance Spot and
  USD-M, OKX, Bybit, Coinbase, Kraken REST; Binance and OKX WebSocket).
* No region block is bypassed (Binance HTTP 451 and Bybit 403 stay permanent errors).
* Data is stored locally for the owner's own analysis. Redistributing it,
  e.g. a public deployment or sharing the stream with other people, needs the
  venue's terms to be checked first. That is an owner decision; V7 does not do it.
* Paid feeds (OANDA, Twelve Data, Dukascopy, equities) are not enabled.

## Extensions

Plugins are bundled, reviewed code, disabled by default. In-process Python is
not a sandbox: untrusted or heavy plugins must be rejected or run out of
process (see `PLUGIN_SDK.md`).

## Outbound notifications

* No real send happens unless BOTH the env token is set AND
  `notifications.enabled` + `notifications.telegram.enabled` are true.
* Only commands `/start /status /watchlist /pause /resume` exist. There are no
  trading commands, and no broker accounts are involved anywhere.
