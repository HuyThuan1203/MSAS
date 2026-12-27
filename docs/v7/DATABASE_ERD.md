# MSAS V7 durable database (lane G2)

Status: V7.1 (lane G4). The CSV store stays the default and the authority. The
integrator selects a backend with `storage.backend` (`csv` | `sqlite` | `shadow`). No
automatic cutover exists and none is added. The database layer is complete and tested; the
gateway wiring of the durable replay is a patch for the manager lane
(`docs/v7/DATABASE_RECOVERY_WIRING.md`, validated on a scratch copy).

Code: `market_gateway/db/sqlite_store.py` (stores, event log, checkpoints, outbox),
`recovery.py` (durable replay), `local_state.py` (desktop settings/watchlists/gaps), schema
`market_gateway/db/migrations/0001_init.sql` + `0002_derived_ledger.sql`, tests `tests/test_v7_db.py`
and `tests/test_v71_db_*.py`, tools `scripts/v7_migrate_csv_to_sqlite.py`, `scripts/perf/v7_db_bench.py` and
`ops/sqlite_backup.py`.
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
  benchmark host), the journal mode, the pragmas, the applied versions and the
  runtime advisory status (`runtime_advisory()`, section 8).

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

schema 0002 (G4, additive, no 0001 row or column changed):
revision_ledger(seq INTEGER PK AUTOINCREMENT, series_key, open_ms, revision)  UNIQUE(series_key, open_ms, revision)
     filled by a trigger in the SAME transaction as each candle_revisions insert; a delete trigger follows retention
derived_offsets(series_key PK FK, processed_seq, attach_mode legacy_baseline|baseline|replay_all, attached_ms, updated_ms)
engine_checkpoints + lineage_id, state_sha256, format_version   (1 = validated by Checkpoints.save)
```

Desktop scope (I15). `users('local')`, `user_settings`, `watchlists` and `gaps` are the single-user
desktop contract (section 9). `devices`, `alert_rules` and `subscriptions` are **frozen / deferred**:
they stay in the schema because the notification lane already reads `devices`, but nothing in the desktop
path writes them and no new repository code is added for them.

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

## 4. Two-transaction crash rule and durable replay (I11, I12)

1. **Candle transaction** (`append`): candle revisions plus
   `ingestion_offsets.through_open_ms`. A trigger gives every new revision a sequence number in
   `revision_ledger` inside the same transaction, so a stored revision always has a sequence number.
2. **Derived transaction** (`Derived.commit` = `commit_derived(..., handled_seqs=...)`): `event_log` rows,
   outbox rows and `derived_offsets.processed_seq`, all or nothing. `processed_seq` advances only over the
   contiguous prefix of handled revisions: a revision that was not handled keeps everything above it pending.

Recovery does not look at the event log. Every `revision_ledger` row above `processed_seq` is pending,
superseded revisions included (`Derived.pending` returns each one with its `prior`), and `Derived.replay_plan`
returns the state the consumer had committed (`state_at(processed_seq)`) plus the pending revisions in commit
order. Event ids are deterministic, so a replayed commit adds nothing (`event_log.event_id` UNIQUE, outbox
`UNIQUE(destination, event_id, revision)`). An empty log, failed log writes, a full disk, or a crash at any
point leave the revisions pending, never lost. `Derived.lag` reports the backlog and its age.

A series takes part once it is attached (`Derived.attach(key, 'baseline'|'replay_all')`). Series that existed
under schema 0001, and series copied by the migration tool, start at their current head
(`legacy_baseline` / `baseline`): their history is context. An unattached series is an explicit
`LookupError`, not a silent skip.

Internal derived events (engine signals including retractions) are ordinary `event_log` rows of type
`derived.signal` (`signal_event`). Nothing here delivers anything: outbox rows are queue entries and no
claim of exactly-once delivery to an external transport is made; the notification lane keeps the dedupe by id.

Crash injection (`tests/test_v71_db_recovery.py`, `CrashInjectionTests`): the workload is run in a child
process that is killed (`os._exit`) at EVERY commit boundary (each `*.before_commit` and `*.after_commit`
hook of every transaction: migration, attach, candles, derived, events, checkpoint, meta, settings,
retention); the same workload is then restarted without a fault and its final state (revisions, event ids,
offsets, pending = 0, integrity_check) must equal the state of an uninterrupted run. The test also asserts
that the retraction events exist in that state.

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
   clean shadow soak. It is never automatic. Before it: take a backup
   (`python ops/sqlite_backup.py --data-dir <data> --out-dir backups`) and run the restore drill on a copy
   (`--restore <backup> --target-dir <new folder>`; it must report PASS).
6. Rollback from `shadow`: stop MSAS, set `storage.backend=csv`. The CSV tree is still the authority (it
   received every write). The DB file may be kept or removed by the operator; no tool deletes it.
7. Rollback from a period in pure `sqlite`: the CSV tree lacks the newer candles and the provider backfill
   does NOT recover every revision (corrections are gone from the venue). Export first:
   `python scripts/v7_migrate_csv_to_sqlite.py --db <db> --export-csv <new empty folder>`. It writes the V6
   tree with every revision, re-reads it and verifies it against the database (exit 0 = PASS), never
   overwrites, never touches the database. Then point `storage.data_dir` at the exported tree (or copy the
   `live/` folder over a restored backup) and set `storage.backend=csv`.
8. Retention in `sqlite` mode: `SqliteSeriesStore.forget(cutoff)` removes whole candles (all revisions) opened
   before the cutoff, never the newest candle, never a candle that still has a pending (unprocessed) revision,
   and drops the series' checkpoints (their hash covers the deleted rows). Tested against the CSV day cleanup
   (`test_retention_matches_csv_day_cleanup_keeps_all_revisions_of_kept_candles`).
9. Downgrade: a database that has schema 0002 is refused by code that only knows 0001 (unknown migration). To
   go back to V7.0 code restore the pre-upgrade backup; 0002 only adds objects.

Backup/restore (`ops/sqlite_backup.py`, standard library only): backup copies every database with the SQLite
online backup API FIRST and the CSV tree SECOND, writes `manifest.json` (sha256 and size of each file, SQLite
version, schema versions, candle row counts) and verifies it. In shadow mode CSV is written before SQLite, so
every database row of the copy is also in the CSV copy: restore checks "database rows are a subset of the CSV
rows, bit for bit"; CSV-only rows are the tail written between the two copies. Restore refuses a non-empty
target, checks every hash, unpacks the tar with traversal/link checks, runs `integrity_check`, compares the row
count with the manifest and runs the subset check. A backup taken while a writer runs is tested
(`test_backup_while_the_service_keeps_writing_is_consistent_database_subset_of_csv`). The `.pending.json`
journal of a CSV append in flight is kept in the tar on purpose: the V6 store rolls the interrupted append back
on its first load.

## 6. Measured benchmark (this host)

`python scripts/perf/v7_db_bench.py --out <file>`. The data is synthetic M1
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

V7.1 re-run (schema 0002 adds the ledger trigger; same host; one run, `python scripts/perf/v7_db_bench.py --startup 2000 10000 50000`):

| workload | p50 ms | p95 ms | p99 ms | max ms | target |
|---|---|---|---|---|---|
| candle commit, 1 row x 500 (SQLite) | 0.77 | 0.92 | 1.38 | 2.45 | durable commit p95 <= 20 ms |
| candle commit, 500 rows x 50 (SQLite) | 4.44 | 10.56 | 12.39 | 12.39 | p95 <= 20 ms |
| derived commit, 2 events + offset, x 300 | 0.72 | 0.89 | 1.30 | 2.16 | p95 <= 20 ms |

Engine startup, 15-minute candles, tail of 20-200 candles replayed after the checkpoint (real
`static/advanced_engine.js` in Node, state stored through `Checkpoints`; cold = replay of every candle, resume =
validated restore + tail; parity = identical final state and tail results, key order ignored):

| candles | checkpoint size | cold replay ms | resume ms (DB validate + restore + tail) | Node RSS MB cold / resumed | parity |
|---|---|---|---|---|---|
| 2 000 | 3 MB | 24 | 87 | 137 / 138 | identical |
| 10 000 | 16 MB | 84 | 757 | 333 / 304 | identical |
| 50 000 | 84 MB | 335 | 2 079 | 1 013 / 1 005 | identical |

Reading: the engine replays about 150 000 candles per second, so a checkpoint is SLOWER than a cold replay
up to 50 000 candles (it must hash the stored prefix, check the state hash and parse a large JSON state), and
resident memory is dominated by the engine state, not by the replay. The startup strategy is therefore a
bounded cold replay of the stored window (`history_limit`) as the reference path, with validated checkpoints
available for a future engine that is slower. The 50 000-candle RSS (about 1 GB) is a G5 memory finding.

Limitations: this is a single run on a local disk. It is not evidence of
power-loss safety (that depends on drive write caching and was not tested),
and it covers no network filesystem, no antivirus variance and no
multi-process writers. The WAL grows to about 4 MB between auto-checkpoints.

## 7. Open gaps

* Provider decimal strings are not stored, because the adapters parse floats.
  REAL keeps the parsed double exactly, not the venue text.
* `-0.0` loses its sign in SQLite REAL (CSV keeps `-0.0`). Valid candles never
  carry it. If one ever did, the migration verifier would flag the series
  FAIL, because its canonical dump compares sign bits. (The engine checkpoint has a
  related limit: a -0 price comes back from a restore as 0.)
* There is one process per DB. Multi-process writers are only protected by
  `busy_timeout` and the primary key (a stale cache leads to an
  `IntegrityError`, then a re-read); this was not soak-tested.
* `devices`, `alert_rules` and `subscriptions` are deferred (mobile/notification scope), see section 2.
* `event_log` has no retention; it grows with the candles.
* Power-loss safety of `synchronous=FULL` depends on the drive's write cache and was not tested.
* The gateway does not yet call the durable replay: `docs/v7/DATABASE_RECOVERY_WIRING.md`.
* Real venue data was not used; every number above is synthetic.

## 8. Runtime SQLite version (I14)

Measured on this host: Python 3.10.6 with the bundled SQLite library **3.37.2** (module version 2.6.0).
`runtime_advisory()` compares the running library with a table recorded from the vendor's published notices
(recalled offline, no network in this lane: **verify against sqlite.org before release**):

| id | fixed in | relevance for MSAS 3.37.2 |
|---|---|---|
| WAL-reset bug (sqlite.org/wal.html) | 3.51.3, backports 3.50.7, 3.44.6 | corruption needs two or more connections writing/checkpointing the same WAL database at the same time. MSAS uses one connection per process behind an RLock; the backup tool reads from a second connection but never writes or checkpoints while the service holds the file. Mitigated by design, not fixed. |
| CVE-2022-35737 | 3.39.2 | printf-style functions with strings over 2 GB; MSAS binds all values and never forwards user text to such functions. |
| CVE-2025-6965 | 3.50.2 | aggregate-term memory corruption; MSAS runs only its own fixed SQL. |

Verdict: the shipped library is old; the exposures above are mitigated by design, but the release should ship a
Python build whose SQLite is at least the vendor-fixed version (3.51.3 or the 3.50.7 / 3.44.6 backport), for
example a bundled Python 3.12+ in the desktop build. `Database.info()['advisory']` reports `ok` or
`upgrade_recommended` at runtime. The check never blocks opening a database.

## 9. Desktop local state (I15)

`market_gateway/db/local_state.py`, one implicit user `local`, no account or device:

* `LocalState.set_setting / get_setting / settings / delete_setting`: key `[a-z][a-z0-9_.-]{0,63}`, JSON value up
  to 64 KB, at most 200 keys, keys that look like credentials are refused. The V6 `msas.prefs.v1` object is
  copied once by `import_prefs`; after that the database value wins and a later import never overwrites it.
  Single source of truth: the browser keeps at most a cache that the server value replaces.
* `create_watchlist / watchlist / watchlists / update_watchlist / delete_watchlist`: unique name, at most 50
  lists of at most 500 `{provider, symbol[, timeframe]}` items, duplicates and unknown timeframes refused.
* `record_gap / resolve_gap / sync_gaps / gaps`: open gap ranges per series (FK to `series`); resolved history is kept.
* Upgrade: schema 0001 databases open unchanged; other users' rows are never read or changed.
* UI/API wiring (`app/server.py` endpoints, `static/` calls) belongs to other lanes and is not part of this lane.
