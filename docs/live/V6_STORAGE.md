# V6 live storage and recovery candidate

This supersedes the G0–G2 notes for the V6 branch. Status **PARTIAL**.
Use one server process per private local data directory. Don't edit files while it runs.

## Choice and failure boundary

A Linux scratch-filesystem microprobe timed 100 synthetic batches per case,
including commit but excluding network, UI, Python index and migration costs.
The CSV prototype fsynced a temporary offset journal, renamed it, appended
simplified OHLCV rows, fsynced and removed the journal. The SQLite prototype
used stdlib sqlite3, WAL, synchronous FULL and a primary key on open time and
revision. Mean milliseconds per transaction were respectively 0.039 vs 0.007
for one row and 0.590 vs 0.609 for 500 rows. These are design probes, not
desktop benchmarks. WAL merits a separate migration experiment at scale.
Keeping the existing CSV format avoids two sources of truth and preserves
the daily-file interface, rollback path and original disk-failure test.

Each physical folder is keyed by adapter ID (unique across markets), canonical
symbol and timeframe. The series key includes venue, feed, price basis and
continuous UTC session. A new subscription generation or fallback receives a
distinct lineage. Only Binance/Bybit spot can cross-fallback. Set
`realtime.fallback_providers` to [] to disable this. Storage errors do not
trigger a venue switch.

One in-process poll lock serializes requests to a shared physical series.
The store lock protects daily files and their index. An append stages revisions
in memory, records the initial length of every touched day (null for new files)
in `.pending.json`, flushes and fsyncs the files, then removes the journal.
Only then can cache publication or candle notifications proceed. A surviving
journal causes rollback to those lengths before the next load. If rollback or
validation fails, keep the service stopped for that series and inspect the
local files. Never discard the journal to force a successful boot.
A crash after commit but before notification is resolved by a new snapshot.
Tests exercise immediate process exit before and after journal deletion.
They don't establish power-loss safety, directory-entry durability, network
filesystem behavior, concurrent independent processes or desktop compatibility.

Daily rows preserve the observed numeric OHLCV and revision sequence per open.
Identical duplicates do not advance it. A changed finalized observation is
a new revision. REST observations carry no vendor sequence, so a later stale
response cannot be distinguished from a legitimate correction. Conflicting
duplicates within a parsed provider page fail. Event cursors are in memory,
scoped to boot and subscription. The ring overflows to a fresh snapshot if
replay exceeds the listener queue. A persistent cross-day SSE event ledger,
source decimal strings and a durable global cursor are still missing.

## Context, coverage and operations

The history limit controls bootstrap requests. Restart replays **all retained**
closed rows under the running engines, independent of viewport. No serialized
engine checkpoints are trusted or used. This removes the previous window reset
at four times the bootstrap limit. Cost is linear memory in session length plus
retained data and a sorted full rebuild after restart. Long-lived memory bounds
and compact versioned checkpoints remain open. After expiry a persistent
`.expired` marker sets warmup. Historical levels then have only retained context.
No guarantee of identical results after loss of a predecessor prefix.

The overlap is `realtime.revision_bars` (default 32, minimum 3, capped at the
provider page size). Older corrections outside requested pages may go unseen.
For continuous crypto sessions, each discontinuity tracks its first absent open.
One older hole per poll is queried round-robin with a provider-sized page and
retry backoff up to 64 seconds. Ordinary catch-up is capped at 50 pages.
No synthetic fills. Late insertions force history reset. A missing tail is
STALE once the next bar should have closed. Gaps within the known sequence
remain GAP until resolved. This calendar does not cover FX or holiday sessions.
Candle-event UTC milliseconds denote batch receipt, completion of storage work
and event creation. They are not exchange publication or browser paint times.

On first access existing daily CSV files are copied byte-for-byte into
`legacy/` before indexing, owner-read-only on POSIX. Windows copies retain
normal permissions. `legacy.json` records initial SHA-256, row counts and
latest revisions once validation succeeds. Original daily files stay in
place for append. Malformed rows block use with a storage error. To recover,
stop the server, preserve the entire directory and verify the backup hashes.
Restore a complete known-good copy into a separate data directory before
restarting. To roll back code, finish V6 recovery first, stop the process,
back up the tree and open a copy with the previous version. Legacy snapshots
exclude subsequent observations. Daily retention only runs automatically on
initialized series without pending transactions. Legacy backups and uploads
are excluded. Review their retention separately.

Run from repo root

    python -m unittest discover -s tests -p 'test_live*.py' -v
    python -m unittest discover -s tests -p 'test_v6_live_preflight.py' -v
    python -m unittest discover -s tests -p 'test_v6_storage.py' -v

The migration test compares normalized revisions and raw bytes. Independent
engine snapshot parity across real migrations and actual machine failure
recovery remain unverified.
