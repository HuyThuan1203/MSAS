# MSAS V7 plugin SDK

Contract: `msas.live/7.0`. Code: `plugins/`. Tests: `tests/test_v7_plugins.py`.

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
`license`, `entrypoint`, `tests`, `rollback`. Unknown manifest fields are rejected. Validation is a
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

Consequence: only bundled, reviewed code may run in-process. Untrusted or heavy plugins must be
rejected, or run out of process (a subprocess speaking JSON lines `{kind, payload}`) behind the same
`handle` interface; that runner is not provided in V7.

## Resource budgets and failure isolation

* Producer side (`PluginHost.dispatch`) snapshots the payload once and does a non-blocking append
  per subscribed plugin. Measured producer cost per event: ~0.3 us with no plugins, ~40 us with
  one, ~350 us with four (see test output; machine dependent).
* Each plugin works on its own deep copy; mutating it never reaches the caller or other plugins.
* Exceptions are caught in the worker. `max_ms_per_call` is measured after the call (a Python
  thread cannot be pre-empted); an overrun counts as a failure. `breaker_failures` consecutive
  failures (default 5) open the circuit for `breaker_cooldown_s` (default 30 s); the first call
  after the cooldown is a trial and success closes it.
* Queue full: replaceable kinds (`candle.partial`, `feed.status`) are dropped and counted
  (`dropped_replaceable`). Non-replaceable kinds (`signal`, `candle.closed`, `candle.corrected`)
  first evict the oldest replaceable item; if none, the item is dropped, `dropped_critical` is
  incremented and the plugin is marked `degraded` (sticky until `host.reset(id)`). The gateway is
  never blocked. Items skipped while the circuit is open or over `max_calls_per_sec` are accounted
  the same way.
* `host.health()` returns state (`ok`, `degraded`, `open`, `refused`), queue, counters and call p95.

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

```json
{"plugins": {"enabled": ["jsonl_export@1.0.0"], "data_dir": "data/plugins",
             "config": {"jsonl_export": {"dir": "export"}}}}
```

Wiring (integrator): `host = PluginHost(Registry().discover(), enabled=..., config=..., data_dir=...)`;
`mgr.signal_listeners.append(host.on_signal)`; call `host.on_event(ev)` for candle events;
`host.stop()` on shutdown. Rollback: remove the `id@version` entry and restart; each manifest's
`rollback` field states what stays on disk.

## Diagnostics

`market_gateway.diagnostics.metrics(mgr, plugin_host=None) -> str` (Prometheus text exposition,
content type `text/plain; version=0.0.4`), `snapshot(mgr, plugin_host=None) -> dict` (JSON),
`Profiler(out_dir, cpu=False, mem=False)` context manager (off by default). All are local only and
never raise; missing parts are skipped.
