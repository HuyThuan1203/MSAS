# MSAS V7 data contract (C0, version `msas.live/7.0`)

Status: **frozen for V7 lanes** at C0. Changes need an integrator decision, a
version bump and an updated fixture in `tests/test_v7_contract.py`.
Machine-readable form: `schemas/live_event.v7.schema.json`.

V7 is a strict superset of the V6 `msas.live.v1` event: every V6 field keeps
its name, type and meaning, so the existing browser client
(`static/live_controller.js`) keeps working unchanged. V7 adds fields; it never
renames or removes one.

## 1. Series identity

```
series_key = provider_id | venue | market_type | symbol | price_basis | timeframe | calendar_id
lineage_id = series_key # boot_id . generation
```

* `provider_id` is the adapter id (`binance`, `binance_usdm`, `okx`, ...); it
  already encodes market type, so the folder key `(provider_id, symbol, tf)` is
  unique.
* A provider replacement (fallback) always starts a **new lineage** with its
  own history. Candles of two lineages are never stitched.
* Changing the *transport* of the same provider (REST <-> WebSocket) keeps the
  lineage: both transports serve the same venue series, and every closed candle
  is still validated against the provider's own REST history (see 3).

## 2. Event envelope

All events (SSE `data:` JSON) carry the V6 fields

| field | type | meaning |
|---|---|---|
| `event_schema` | `"msas.live.v1"` | unchanged V6 marker |
| `id` | int | per-series sequence, monotonic within one boot (`boot`) |
| `boot` | str | server process id; a cursor from another boot forces a snapshot |
| `type` | enum | see 2.1 |
| `subscription_id`, `lineage_id`, `series_key` | str | identity (section 1) |
| `emit_ms` | int | server wall-clock ms when the event was created |
| `received_at_utc` | str | ISO UTC of `emit_ms` (seconds) |
| `source` | object | provider, venue, feed, symbol, timeframe, price_basis, volume_kind |
| `gaps` | int | known gaps in the retained closed history |
| `gaps_pending` | int | gaps still being repaired; for the others the provider answered without the candle |

and the V7 fields

| field | type | meaning |
|---|---|---|
| `contract` | `"msas.live/7.0"` | V7 contract version |
| `event_id` | str | stable id, see 2.2 |
| `cursor` | int or null | durable global cursor (event log row); null until the durable log is enabled |
| `transport` | `"rest"` / `"ws"` | how the information arrived |
| `source_event_ms` | int or null | provider event time of the newest information (WS `E`, trade time); null when the provider publishes none (REST). Never invented |
| `trace` | object | stage stamps in server wall ms: `receive_ms`, `normalize_ms`, `commit_ms` (closed only), `publish_ms` |

### 2.1 Event types

| type | finality | engine input? |
|---|---|---|
| `candle.partial` | `forming` | **never** (presentation only) |
| `candle.closed` | `final_native` (venue final flag, e.g. Binance `k.x`) or `final_settled` (REST: provider clock >= end + settle) | yes, exact next index only |
| `candle.corrected` | `corrected` (a changed observation of a finalized candle; `revision` increments) | yes, recompute from that index |
| `history.reset` | - | client re-loads the snapshot |
| `gap.detected` | - | no |
| `feed.status` | - | no |
| `source.changed` | - | client re-loads; new lineage |
| `resync` (SSE only) | - | client re-loads the snapshot |

Candle events carry `finality` and `revision`. A `candle.closed` with
`final_native` that the REST history later reports differently is followed by
`candle.corrected` (revision + 1); the original revision stays in storage.

### 2.2 `event_id`

Deterministic, so a replayed or recovered event has the same id:

* closed / corrected: `{series_key}|{open_ms}|r{revision}`
* partial: `{lineage_id}|p|{open_ms}|{id}` (replaceable, not deduplicated)
* any other type: `{lineage_id}|{type}|{id}`

Consumers (notification outbox, durable event log) deduplicate on `event_id`.

### 2.3 Feed status values

`connecting`, `backfilling`, `live`, `delayed` (data is flowing but the newest
information is older than the transport budget), `stale` (an expected final
candle is overdue), `gap` (`gaps_pending` > 0, being repaired), `reconnecting`, `market_closed` (the instrument's
calendar has no session; never shown as stale), `offline`, `error`,
`source_changed`. A client never labels data LIVE unless the status is `live`.

Gaps: candles that closed while the app was off are fetched before the history is
published (at most 20 pages or 15 s); anything left is asked for again about every
second. Until then a client keeps the chart visible, frozen, with a notice. Once
the provider has answered without the candle (once for old candles, three times
near the live edge), the gap stays in `gaps`,
nothing is fabricated, and the series continues (`live`, with the count in
`detail`); candles next to the gap are neighbours, as in imported files.

## 3. Two paths (non-negotiable)

* **Path A, forming**: trades / forming klines -> latest-value cache ->
  coalesced `candle.partial` (at most one per 50 ms per series). Replaceable;
  dropped or coalesced under load. Never enters the engine.
* **Path B, final**: venue final flag (or REST settle rule) -> OHLC validation
  -> continuity check (exact next open, else gap repair through REST first) ->
  durable commit -> `candle.closed`. A final, a correction, a structural event
  or an alert is **never** dropped or coalesced: on listener overflow the
  client gets `resync` and reloads the snapshot.

## 4. Snapshot and resume

`GET /api/live/history?subscription_id=` returns the snapshot `{candles, meta, live}`; its
`live.last_event_id` is the **high-watermark**. The client then opens
`/api/live/events?subscription_id=&after=<high-watermark>`; the server registers the
listener and replays the ring after that id under the series lock, so no event
is lost or duplicated between snapshot and stream. A cursor from another boot,
older than the ring, or beyond the listener queue yields `resync`.

## 5. Storage and offset contract (G2)

Repository interface used by the gateway (implemented by the CSV store and the
SQLite store; selected by `storage.backend`: `csv` (default), `sqlite`,
`shadow` = CSV authoritative + SQLite written and compared):

```
store.append(records) -> list[record]   # durable before return; idempotent on identical rows
store.load(limit=None) -> list[record]  # latest revision per open_ms, ascending
store.committed(keys)  -> {open_ms: record}
store.write_meta(dict); store.lock; store.poll_lock; store.truncated; store.dir
record = {open_ms, open, high, low, close, volume|None, revision}
```

Durable tables (SQLite, see `docs/v7/DATABASE_ERD.md`): `candle_revisions`
(PK series_key, open_ms, revision), `candles_current` (view),
`ingestion_offsets`, `event_log` (cursor INTEGER PRIMARY KEY, `event_id`
UNIQUE), `engine_checkpoints` (series_key, engine_version, through_open_ms,
prefix_hash), `notification_outbox` (UNIQUE destination, event_id),
`schema_migrations`. No automatic cutover from CSV.

Crash rule (at least once, deduplicated by a deterministic id):

* The candle revision is committed first. Its event follows in a second
  transaction (`event_log`, SQLite backends only).
* At every bootstrap the gateway checks the current revision of every candle
  since the first logged one and logs those that are missing. These events reach
  the durable log and the plugins; browser clients get `history.reset` instead.
  A superseded revision that was never logged is not reconstructed.
* The engine is opened with the candles known before the bootstrap, minus the
  last 3, and then rebased onto the full history. Signals of candles that closed
  or were revised while the gateway was down are therefore emitted, and those of
  the last 3 candles may be emitted again; the notification outbox ignores the
  repeat. Older candles fetched for the first time are context and stay silent.
* A late candle that fills a gap also rebases the engine: only the differences
  (new, update, retract) are emitted.
* After a rebase, `new` signals older than the alert age limit
  (`notifications.max_age_timeframes` + 1 candles, at least 3) are not
  published to any listener. Updates and retractions always are.
* An update or retraction finds the message it corrects by record `id`, else by
  `dedupe_key` (the id of an earlier update is not known after a restart).
* If the engine worker dies, it is reopened from the candles it had
  acknowledged, and every unacknowledged request runs again.

V7.1 durable replay (`docs/v7/DATABASE_ERD.md` section 4, `DATABASE_RECOVERY_WIRING.md`):

* Every stored candle revision (superseded ones too) has a sequence number in `revision_ledger`, assigned in
  the candle transaction. `derived_offsets.processed_seq` is the committed offset; the derived transaction
  (events + internal outbox rows + offset) is atomic. Recovery replays every revision above the offset,
  independently of the event log: an empty log, failed log writes or a crash at any commit boundary lose
  nothing, and deterministic ids make repeated restarts exact.
* The engine is rebuilt in the state it had committed (`replay_plan().base`) and then rebased onto the stored
  candles, so a correction stored just before a crash is retracted after the restart (this closes the
  "retraction lost in milliseconds" and "first logged row" limits of V7.0). Engine signals are stored as
  internal `derived.signal` events; no external delivery and no exactly-once claim for an external transport.
* `engine_checkpoints` are versioned and validated (`Checkpoints.save/restore`): engine version, lineage,
  format, state hash and a recomputed hash of the stored prefix must all match, otherwise the checkpoint is
  rejected (older valid one, else cold replay).
* These guarantees need the gateway wiring patch; until it is applied the V7.0 rules above remain what the
  running gateway does.

## 6. Versioning

* `contract` changes minor (`7.x`) for added optional fields, major for any
  change of meaning.
* The browser engine version is `ENGINE_VERSION` in `static/engine.js`;
  checkpoints and caches are keyed by it and invalidated when it changes.
