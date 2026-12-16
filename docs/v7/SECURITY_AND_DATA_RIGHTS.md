# MSAS V7 security and data rights

## Secrets

* No secret is stored in the repository, the config file or logs.
* `MSAS_API_TOKEN` (API access) and `MSAS_TELEGRAM_BOT_TOKEN` (bot) come from the
  environment only (`ops/env.private.example` holds placeholders).
* The server redacts credential-looking query values from request logs; the notifier redacts bot tokens
  from errors; pairing codes are stored as SHA-256 only.

## API access

* With `MSAS_API_TOKEN` set, every `/api/*` route except `/api/health` needs
  `Authorization: Bearer`, the HttpOnly `SameSite=Strict` cookie set by
  `/?token=`, or `?token=` (EventSource). 10 failures per minute per IP -> 429.
* `MSAS_REQUIRE_TOKEN=1` (set by the private service image) refuses to start
  without a token.
* **Bind policy (V7.1):** loopback (`127.0.0.1`, `localhost`, `::1`) is the default. A non-loopback bind
  without `MSAS_API_TOKEN` is **refused at start-up** (`check_bind`), unless `MSAS_ALLOW_INSECURE_BIND=1` is
  set explicitly. The public Docker image sets it because its compose file publishes `127.0.0.1:8080` only;
  never combine it with a wider port mapping.
* **Host / Origin (DNS rebinding, CSRF), V7.1:** when the server is loopback-bound, tokenless, or
  `MSAS_ALLOWED_HOSTS` (comma list of host names) is set, the `Host` header must be `127.0.0.1`, `localhost`,
  `[::1]` (any port, so published-port mappings work) or a listed name; anything else, including a missing
  Host, is `403 HOST_NOT_ALLOWED`. For `/api/*` and every non-GET request a browser `Origin` must equal
  `Host` and `Sec-Fetch-Site` must not be `cross-site`/`same-site`, otherwise `403 ORIGIN_NOT_ALLOWED`.
  Clients that send neither header (curl, scripts, tests) are not affected and still need the token when one
  is configured. No CORS headers are ever sent. The desktop handler adds its own stricter exact-origin check.
* Credentials: header and cookie are preferred; `?token=` stays accepted for EventSource and older scripts
  (compatibility) but ends up in browser history and proxy logs, so do not use it for anything else. The
  request log masks every query value whose name contains token/key/secret/passw/signature/auth/credential.
  `diagnostics.snapshot()` masks credential-looking text, Bearer values, bot tokens, URL passwords and the
  exact values of the known secret env variables. The cookie is HttpOnly + SameSite=Strict (no `Secure`: the
  service speaks plain HTTP; TLS is the owner's reverse proxy or VPN).
* Bounds: uploads <= 12 MB with a mandatory `Content-Length`, subscription body <= 4 KB, desktop analysis
  <= 32 MiB, 60 s socket timeout, failed-auth table capped at 1024 addresses.
* `/api/health` is public by design and returns only ok/service/version/schema/dataset count/realtime flag.
* Not done here: TLS termination, token rotation UI, per-device tokens (owner decisions, below). Recommended
  access: private VPN; no public binding without owner authorization.

## IP protection limits and public source (I32)

* The repository is **public**. Everything in it, including `static/engine.js` and `static/advanced_engine.js`,
  is readable by anyone; the web and Docker builds serve those files by design. There is **no secrecy** to
  protect there and none is promised. Visibility and licence are not changed by this software.
* The Windows/macOS desktop artifact withholds the raw core JS: the staged static folder does not contain
  it, the page loads without it, and every route of the desktop handler answers 404 for it (including
  case, `%2e`, `%5c`, backslash, double-encoding, `::$DATA`, `/static/../`). The core runs as ONE QuickJS-NG
  **bytecode** module in a native session. Bytecode is **reversible** (it is a compiled form, not encryption);
  the build only guarantees that the raw source text is neither served over HTTP nor embedded verbatim. It
  raises the effort to copy the engine from an installed copy; it is not a licence-enforcement or DRM mechanism.
* Regression tests: `tests/test_v71_security_ip.py` (route table + staged tree), the desktop self-test
  (`core_js_routes_404`) and the build-time check that the exact source bytes are absent from the engine.
* Shipped components and their licences: `docs/v7/LICENSES.md`.

## Repository secret scan

`python scripts/v71_secret_scan.py [--history] [--json]` scans tracked files (and, with `--history`, every
added line of the local git history) for private keys, provider tokens, URL credentials, assigned secrets,
tracked `.env` files and absolute user paths. Output is redacted (class, file, line, length only; never the
match). Exit 1 on an open `high` finding. Test: `tests/test_v71_security_scan.py`. It cannot prove absence
of secrets in places it does not read (the owner's machine, CI secrets store, container volumes).

## Open owner decisions (not made by the software)

* TLS: none in-process. Reverse proxy (Caddy/nginx) or VPN is required for any non-loopback use.
* Token rotation: change `MSAS_API_TOKEN` and restart; old cookies stop working immediately. No rotation UI.
* Public deployment of market data: see below.

## Market data rights

* Only public, unauthenticated market-data endpoints are used (Binance Spot and
  USD-M, OKX, Bybit, Coinbase, Kraken REST; Binance and OKX WebSocket).
* No region block is bypassed (Binance HTTP 451 and Bybit 403 stay permanent errors).
* Data is stored locally for the owner's own analysis. Redistributing it,
  e.g. a public deployment or sharing the stream with other people, needs the
  venue's terms to be checked first. That is an owner decision; V7 does not do it.
* Paid feeds (OANDA, Twelve Data, Dukascopy, equities) are not enabled.

## Extensions

Plugins are bundled, reviewed code, disabled by default; no plugin store or download exists. In-process
Python is not a sandbox. `isolation: process` (V7.1) contains crashes, hangs and runaway memory with a real
kill timeout, no secrets and no network capability, but it is still not a security boundary, so untrusted
third-party plugins are rejected (see `PLUGIN_SDK.md`). External webhook delivery is off: no plugin is
enabled by default and the server wiring gives plugins no network transport.

## Outbound notifications

* No real send happens unless BOTH the env token is set AND
  `notifications.enabled` + `notifications.telegram.enabled` are true.
* Only commands `/start /status /watchlist /pause /resume` exist. There are no
  trading commands, and no broker accounts are involved anywhere.
