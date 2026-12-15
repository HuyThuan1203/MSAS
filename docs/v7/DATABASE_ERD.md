# MSAS V7 durable database (lane G2)

Status: **candidate, not wired**. The CSV store stays the default and the
authority. The integrator selects a backend with `storage.backend`
(`csv` | `sqlite` | `shadow`). No automatic cutover exists.

Code: `market_gateway/db/sqlite_store.py`, schema
`market_gateway/db/migrations/0001_init.sql`, tests `tests/test_v7_db.py`,
tools `scripts/v7_migrate_csv_to_sqlite.py` and `scripts/v7_db_bench.py`.
Runtime: Python stdlib `sqlite3` only. No package is installed.

## 1. Connection rules

`open_db(path, busy_timeout_ms=5000)` returns a `Database`:

* `journal_mode=WAL` (refused if unavailable), `synchronous=FULL`,
  `foreign_keys=ON` and `busy_timeout`.
* One connection guarded by an `RLock`. Writer threads share it, so statements
  never interleave. Every write is `BEGIN IMMEDIATE ... COMMIT`, and any
  exception rolls it back.
* SQLite errors reach the live path as `StorageError(OSError)`. A write lock
  not obtained within `busy_timeout` raises `DatabaseBusy`. The gateway already
  handles `OSError` from the CSV store, so its "no emit, no switch" behaviour
  does not change.
* Migrations are `migrations/NNNN_name.sql`. Each file is applied in its own
  transaction and recorded in `schema_migrations(version, name, sha256,
  applied_utc)`. The sha256 is taken over the file text with LF line endings,
  so Windows and POSIX checkouts give the same hash. The DB is refused
  (`SchemaDriftError`) when a recorded hash differs from the shipped file, or
  when the DB records a version this code does not know. A failing migration
  is rolled back and is not recorded. Never edit a released migration: add a
  new numbered file instead.
* `Database.info()` reports the sqlite3 library version (3.37.2 on the
  benchmark host), the journal mode, the pragmas and the applied versions.

## 2. Tables and keys

```
providers(provider_id PK)
  └─< instruments(provider_id FK, symbol)  PK(provider_id, symbol)
        └─< series(series_key PK = 'provider|SYMBOL|TF', provider_id, symbol, timeframe,
                   contract_series_key, lineage_id, meta_json, truncated)  UNIQUE(provider_id, symbol, timeframe)
              ├─< candle_revisions  PK(series_key, open_ms, revision) WITHOUT ROWID
              │     open/high/low/close REAL, volume REAL NULL, finality, received_ms, source
              │     view candles_current = MAX(revision) per (series_key, open_ms)
              ├── ingestion_offsets(series_key PK FK, through_open_ms, processed_cursor, updated_ms)
              └─< gaps  PK(series_key, first_missing_ms), last_missing_ms, detected_ms, resolved_ms
event_log(cursor INTEGER PK AUTOINCREMENT, event_id UNIQUE NOT NULL, series_key, type, payload JSON, created_ms)
engine_checkpoints  PK(series_key, engine_version, through_open_ms), prefix_hash, state JSON
notification_outbox(id PK, destination, event_id, revision, payload JSON, state CHECK pending|sending|sent|uncertain|dead,
                    attempts, next_attempt_ms, message_ref, last_error)  UNIQUE(destination, event_id, revision)
  └─< notification_deliveries(outbox_id FK, attempt, outcome sent|uncertain|retry|dead, detail, message_ref, at_ms)
users(user_id PK) ─< devices(push_token_hash, token_ref)   -- never the raw token
                  ─< watchlists, user_settings PK(user_id,key), alert_rules, subscriptions PK(user_id, series_key, destination)
```

Indexes: the candle primary key serves series/time lookups.
`event_log(series_key, cursor)` serves per-series reads.
`notification_outbox(state, next_attempt_ms, id)` serves the pending scan.
`alert_rules(series_key, enabled)` and
`notification_deliveries(outbox_id, attempt)` cover the rest.

`series.series_key` is the **storage key**, i.e. the CSV folder identity
(DATA_CONTRACT section 1 states that `(provider_id, symbol, tf)` is unique).
`ingestion_offsets` and `commit_derived` use the storage key. The long contract
key and the lineage come from `write_meta()`. `event_log.series_key` and the
user tables hold the contract key as free text, with no foreign key.

## 3. Repository semantics (`SqliteSeriesStore`)

The public interface is the same as the CSV `SeriesStore`: `append`, `load`,
`committed`, `write_meta`, `forget`, `lock`, `poll_lock`, `truncated`, `dir`,
`tf`, plus `_latest` (the manager resets it after cleanup). The staging code
is the same as the CSV store's. An identical duplicate adds no row. A changed
observation of a stored candle becomes revision + 1. `append` returns the new
revisions and is durable (COMMIT) before it returns. Floats are IEEE doubles,
and a differential test feeds both stores the same random appends and checks
`load()` bit for bit. `forget(before_ms)` deletes those revisions from the DB
and marks the series truncated. This matches a CSV reload after day files were
deleted. Finality and source are stored when a record carries them; otherwise
finality is NULL and source is `live`. The migrated rows are marked
`csv_migration`.

`ShadowSeriesStore(csv, sqlite)` returns CSV values only. It writes SQLite in
the same call, then compares the returned revisions and `committed()` bit for
bit (and `load()` when `compare_loads=True`; `verify()` runs a full
comparison). A mismatch or an exception increments `mismatches` or `errors`
and stores `last_mismatch`/`last_error`. It is never raised into the live path
and never makes SQLite authoritative.

## 4. Two-transaction crash rule

1. **Candle transaction** (`append`): candle revisions plus
   `ingestion_offsets.through_open_ms`.
2. **Derived transaction** (`commit_derived(db, series_key, events,
   outbox_items, processed_cursor)`): `event_log` rows, outbox rows and
   `processed_cursor`, all or nothing. `processed_cursor` never moves
   backwards.

Recovery re-runs the engine from the last `processed_cursor`. Replayed events
keep their deterministic `event_id` (the existing cursor is returned), and
replayed outbox items hit `UNIQUE(destination, event_id, revision)`, so
nothing is duplicated. The tests kill a child process with `os._exit(1)`
before the candle commit, after the candle commit, between the two
transactions, and before and after the derived commit. After each kill the
test reopens the DB and checks the integrity, the revision set, the offsets
and the event/outbox counts. A replay without a fault then reaches the
complete state with no duplicates.

Outbox states: `pending -> sending` (`claim_due`, atomic, attempts + 1). From
`sending`, an item can go to `sent`, `uncertain`, `pending` (via `mark_retry`)
or `dead`. From `uncertain` it can go to `sent`, `pending` or `dead`; this is
an operator decision, because the message may already have been delivered. A `pending` item can also be marked `dead`.
Every transition appends a row to `notification_deliveries`. An illegal
transition raises `ValueError`.

## 5. Runbook: migrate, shadow, cutover, rollback

1. **Stop the V6 server**, or at least make sure no series has a
   `.pending.json` file. The tool refuses such a series and does not recover
   it.
2. Dry run: `python scripts/v7_migrate_csv_to_sqlite.py --data-dir market_data --db market_data/msas.sqlite3`
   This parses every series and writes `<db>.migration-report.json`. If the DB
   already exists, it is verified read-only.
3. Apply: add `--apply`. This copies each series in one transaction, then
   verifies the row count, the `(open_ms, revision)` set, the exact OHLCV bits
   and the sha256 of a canonical dump. Every series must report PASS and
   `integrity_check` must be `ok`. A non-empty DB is refused (exit 2) unless
   `--resume` is given; with `--resume`, copied series are only re-verified.
   The CSV tree is never written: the test compares every byte before and
   after.
4. Shadow: set `storage.backend=shadow` (integrator). Watch
   `ShadowSeriesStore.status()`: `mismatches` and `errors` must stay 0 over a
   soak run. Rerun the dry-run verify at the end.
5. Cutover to `sqlite` is a **manual** integrator decision, taken after a
   clean shadow soak. It is never automatic.
6. Rollback: stop MSAS, set `storage.backend=csv`, then delete the new DB file
   together with its `-wal` and `-shm` files. The CSV tree is still the
   authority (in shadow mode it received every write). No tool deletes the DB
   automatically. After a period in pure `sqlite` mode the CSV files lack the
   newer candles: the provider backfill refills them.

## 6. Measured benchmark (this host)

`python scripts/v7_db_bench.py --out <file>`. The data is synthetic M1
candles in a temp folder on the local system disk. Every append is
durable: CSV fsyncs the journal and the day files; SQLite runs WAL with
`synchronous=FULL`.

Host: Windows 11 Pro (build 26200), Intel64 Family 6 Model 170 (22 logical
CPUs), Python 3.10.6, SQLite 3.37.2.

| workload | store | p50 ms | p95 ms | p99 ms | max ms | size |
|---|---|---|---|---|---|---|
| 1 row x 500 commits | CSV | 4.541 | 5.724 | 6.548 | 9.409 | 55.6 KB |
| 1 row x 500 commits | SQLite | 0.801 | 1.146 | 1.438 | 2.748 | 0.20 MB db + 4.1 MB WAL (0.21 MB after checkpoint) |
| 500 rows x 50 commits | CSV | 11.945 | 15.605 | 19.291 | 19.291 | 2.82 MB |
| 500 rows x 50 commits | SQLite | 3.679 | 4.508 | 12.539 | 12.539 | 2.47 MB db + 4.1 MB WAL |

Limitations: this is a single run on a local disk. It is not evidence of
power-loss safety (that depends on drive write caching and was not tested),
and it covers no network filesystem, no antivirus variance and no
multi-process writers. The WAL grows to about 4 MB between auto-checkpoints.

## 7. Open gaps

* Provider decimal strings are not stored, because the adapters parse floats.
  REAL keeps the parsed double exactly, not the venue text.
* `-0.0` loses its sign in SQLite REAL (CSV keeps `-0.0`). Valid candles never
  carry it. If one ever did, the migration verifier would flag the series
  FAIL, because its canonical dump compares sign bits.
* There is one process per DB. Multi-process writers are only protected by
  `busy_timeout` and the primary key (a stale cache leads to an
  `IntegrityError`, then a re-read); this was not soak-tested.
* `gaps`, `users`, `devices`, `watchlists`, `user_settings`, `alert_rules` and
  `subscriptions` are schema only: no repository API yet.
* The retention cleanup in `manager.run_cleanup` works on CSV day files. In a
  pure `sqlite` backend the integrator must call `forget(cutoff)` itself.
* Engine checkpoints are stored but not yet trusted by any reader. The
  invalidation key is `engine_version` together with `prefix_hash`.
