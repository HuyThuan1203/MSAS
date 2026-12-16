# MSAS V7 plugin SDK

Contract: `msas.live/7.0`. Code: `plugins/`. Tests: `tests/test_v7_plugins.py`, `tests/test_v71_plugin_isolation.py`.

## Policy: no marketplace, no remote code

Plugins are **bundled, reviewed source files** under `plugins/builtin/<id>/`. There is no download,
no install-from-URL, no arbitrary path loading, no plugin store. Discovery reads only
`plugins/builtin/*/plugin.json`; the entry point must be `plugins.builtin.<id>[.mod]:attr`. Adding a
plugin is a normal code change with review and tests.

## Categories

| category | receives events | purpose |
|---|---|---|
| `output_channel` | yes | notification-style sinks (webhook example) |
| `storage_export` | yes | write signals/candles elsewhere (JSONL example) |
| `analytics` | yes | derived numbers, presentation only |
| `chart_overlay` | yes | overlay series for the UI (SMA example) |
| `diagnostics` | yes | extra health views |
| `provider_adapter` | **no** | maps onto `market_gateway.adapters.Provider`; never auto-registered. The integrator must add the class to `PROVIDERS` by a code change |

Plugins are display/side-output only: they get **copies** of events and have no handle on the engine,
the series store or the event log. A plugin can never change canonical structure (Major/Internal,
MSS/CISD). Overlay and analytics plugins must be derived from closed candles and are labelled
`presentation_only`.

## Manifest (`plugin.json`, schema `plugins/manifest.schema.json`)

`id`, `version` (x.y.z), `contract_version` (same major as the host and minor not newer than
`msas.live/7.0`, otherwise refused), `category`, `capabilities`, `subscribes` (subset of `signal`,
`candle.closed`, `candle.corrected`, `candle.partial`, `feed.status`; default: first three),
`permissions` {`network.hosts` (bare hosts, https only, no wildcard), `filesystem.scope`
(`none`|`plugin_data`), `secrets` (env names)}, `budget` {`max_queue`, `max_ms_per_call`,
`max_calls_per_sec`}, `config_schema` (name -> type/default/required; unknown config keys refused),
`license`, `entrypoint`, `tests`, `rollback`, optional `isolation` (`inprocess` default | `process`).
Unknown manifest fields are rejected. Validation is a
stdlib validator (`plugins.registry.validate_manifest`).

## Lifecycle

1. `Registry().discover()` reads and validates manifests; no plugin code is imported.
2. Everything is **disabled**. Config key `plugins.enabled: ["id@version"]` enables exactly that
   bundled id and version. A bare id, a different version or an unknown id raises `PluginError`
   at start-up (fail closed). A plugin whose factory or config fails is listed as `refused` and the
   gateway keeps running.
3. `create(ctx)` is called once with a `Context` (config, `ctx.secret`, `ctx.path`, `ctx.fetch`,
   `ctx.log`) and returns an object with `handle(kind, payload)`; optional `snapshot()` (read-only
   output, fetched with `host.output(id)`) and `close()`.
4. Each enabled plugin gets its own bounded queue and worker thread.

## Permissions and their real limits

Python in-process code is **not sandboxed**. A plugin can `import socket` or `open()` regardless of
its manifest. Permissions are therefore declarative plus enforced only on the capabilities the host
hands out:

* `ctx.secret(name)`: only env names listed in the manifest; others raise `PermissionDenied`.
  Secrets read are redacted from `ctx.log` output; URL query values are redacted too.
* `ctx.path(rel)`: only under `<data_dir>/<id>/`; absolute paths, `..` and symlink escapes are refused.
* `ctx.fetch(url)`: https only, host must be in `network.hosts`; the transport is injected by the
  host (tests inject a fake), so there is no real network in tests or defaults.

Consequence: only bundled, reviewed code may run in-process. Nothing in V7.1 describes in-process
plugins as sandboxed: `health()` reports `sandboxed: false` for every plugin.

## Process isolation mode (V7.1, G8)

A bundled plugin may declare `"isolation": "process"` in its manifest (default `inprocess`). The host then
runs it in its own `python -I -B` child (`plugins/isolated.py`, `plugins/_child.py`):

* **Real per-call timeout**: the call budget (`max_ms_per_call` + 0.25 s pipe slack) is enforced by killing
  the child; the next event starts a fresh child (spawn time is not charged to the plugin). Slot worker
  thread, queue, rate limit and circuit breaker are the same as for in-process plugins.
* **Bounded IPC**: JSON lines over stdin/stdout, request <= 1 MiB (larger is refused before sending), reply
  <= 64 KiB, protocol noise from plugin `print` is discarded, EOF/garbage = failure and restart.
* **No secrets, no network**: the manifest validator rejects `permissions.secrets` and
  `permissions.network.hosts` for process mode; the child gets a minimal environment (no inherited
  variables), `ctx.secret` raises, `ctx.fetch` raises. The child's cwd is its data directory.
* **Resource limits where the OS allows**: Windows Job Object (256 MiB per process, one process, kill when the
  host closes the job); POSIX `RLIMIT_AS/FSIZE/NOFILE` (written, NOT_RUN on the Windows dev host). `health()`
  lists the limits actually applied or the error.
* **Deterrent audit hook** (sockets, new processes, ctypes, writes/deletes outside the data directory) for
  ordinary Python code.

What it is NOT: the child can still read any file the account can read, use CPU/disk, and native code can
bypass the audit hook. It is containment of crashes, hangs and runaway memory, not a security boundary, so
**untrusted third-party plugins remain rejected** (discovery only reads `plugins/builtin`, entry points must
be `plugins.builtin.*`, there is no store or download). Not available in a frozen (PyInstaller) build, where
no separate interpreter exists: the plugin is refused. `snapshot()` output is not supported in process mode.

## Resource budgets and failure isolation

* Producer side (`PluginHost.dispatch`) snapshots the payload once and does a non-blocking append
  per subscribed plugin. Measured producer cost per event: ~0.3 us with no plugins, ~40 us with
  one, ~350 us with four (see test output; machine dependent).
* Each plugin works on its own deep copy; mutating it never reaches the caller or other plugins.
* Exceptions are caught in the worker. `max_ms_per_call` is measured after the call (a Python
  thread cannot be pre-empted); an overrun counts as a failure. `breaker_failures` consecutive
  failures (default 5) open the circuit for `breaker_cooldown_s` (default 30 s); the first call
  after the cooldown is a trial and success closes it.
* **Replaceable vs critical**: `candle.partial` and `feed.status` are replaceable (the next one supersedes
  it). `signal` (internal signal), `candle.closed` (final) and `candle.corrected` (correction) are critical.
* Queue full: replaceable kinds are dropped and counted (`dropped_replaceable`). Critical kinds first evict
  the oldest replaceable item; if none, the item is dropped, `dropped_critical` is incremented, the plugin is
  marked `degraded` (sticky until `host.reset(id)`) and **`delivery` becomes `lossy`**. Items skipped while
  the circuit is open or over `max_calls_per_sec` are accounted the same way. The gateway is never blocked.
* **Delivery is best-effort, never claimed lossless.** The canonical copy is independent of any plugin:
  closed/corrected candles are in the durable `event_log` (with a cursor) and signals in the derived ledger.
  `critical_gap` in `health()` gives `replay_from_cursor` (lowest dropped candle cursor - 1) and
  `unreplayable` (dropped signals). `host.replay_missed(id)` re-reads candle events after that cursor from the
  event log into the plugin queue (bounded, at-least-once: dedupe on `event_id`; call again until
  `complete`). Signals are not replayed from here: a gap containing them keeps the slot degraded.
* A call that never returns (infinite loop) cannot be pre-empted in-process: the slot reports `stalled`
  (running > max(1 s, 10 x budget)), its queue fills and critical drops are labelled as above; the producer
  is unaffected. Only process mode kills such a plugin.
* `host.health()` returns state (`ok`, `degraded`, `open`, `stalled`, `refused`), `isolation`, `sandboxed`,
  `delivery`, `critical_gap`, queue, counters, call p95 and, in process mode, pid/starts/kills/limits.

## Writing a plugin

1. Create `plugins/builtin/<id>/` with `__init__.py`, `plugin.json`, `plugin.py`.
2. Implement `create(ctx)` returning an object with `handle(kind, payload)`; payloads are
   `candle.*` events (`series_key`, `candle{open_ms,open,high,low,close,volume,index}`, ...) or
   `signal` entries (`key`, `received_ms`, `record`).
3. Examples: `jsonl_export` (storage_export, filesystem scope), `example_webhook` (output_channel,
   injected fetch, reserved `.invalid` host, secret `WEBHOOK_TOKEN`), `sma_overlay` (chart_overlay,
   `snapshot()` for presentation), `provider_template` (provider_adapter mapped on `Provider`:
   REST klines, clock sampled before rows, optional `ws_*` hooks documented in the file).
4. Add a fixture-based test in `tests/test_v7_plugins.py`.

## Enabling and rollback

Everything is OFF by default (`plugins.enabled: []`, also in the desktop config). `example_webhook` additionally has
no network transport: the server wiring passes no `fetch`, so even an enabled webhook plugin cannot send.
External delivery (Telegram/APNs/webhook) stays frozen. The desktop builds bundle ONLY the built-in plugins (`plugins/builtin`, staged without `__pycache__`); third-party plugins are never bundled, and an enabled plugin that is not present fails closed at start-up.

```json
{"plugins": {"enabled": ["jsonl_export@1.0.0"], "data_dir": "data/plugins",
             "config": {"jsonl_export": {"dir": "export"}}}}
```

Wiring (integrator): `host = PluginHost(Registry().discover(), enabled=..., config=..., data_dir=..., event_log=...)`;
`mgr.signal_listeners.append(host.on_signal)`; call `host.on_event(ev)` for candle events;
`host.stop()` on shutdown. Rollback: remove the `id@version` entry and restart; each manifest's
`rollback` field states what stays on disk.

## Diagnostics

`market_gateway.diagnostics.metrics(mgr, plugin_host=None) -> str` (Prometheus text exposition,
content type `text/plain; version=0.0.4`), `snapshot(mgr, plugin_host=None) -> dict` (JSON),
`Profiler(out_dir, cpu=False, mem=False)` context manager (off by default). All are local only and
never raise; missing parts are skipped.
