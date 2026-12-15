-- MSAS V7.1 schema 0002 (lane G4): durable replay ledger, derived offsets, validated checkpoints.
-- Forward compatible with 0001: no column or row of 0001 is removed or rewritten, every candle
-- revision is kept. NEVER edit this file after release: add 0003_*.sql instead.
--
-- revision_ledger: one row per stored candle revision, numbered by a global AUTOINCREMENT
-- sequence in COMMIT order. A trigger fills it inside the SAME transaction as the candle
-- insert, so a revision can never exist without its sequence number, whichever code wrote it.
-- derived_offsets.processed_seq is the high-water mark of revisions whose derived events
-- were committed (transaction 2). Recovery = every ledger row above that mark; it does not
-- depend on the event_log being non-empty.

CREATE TABLE revision_ledger (
    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
    series_key  TEXT NOT NULL,
    open_ms     INTEGER NOT NULL,
    revision    INTEGER NOT NULL,
    UNIQUE (series_key, open_ms, revision)
);
CREATE INDEX revision_ledger_series_seq ON revision_ledger(series_key, seq);

-- Rows stored by schema 0001 get sequence numbers in a deterministic order.
INSERT INTO revision_ledger(series_key, open_ms, revision)
SELECT series_key, open_ms, revision FROM candle_revisions ORDER BY series_key, open_ms, revision;

CREATE TRIGGER candle_revisions_ledger_ins AFTER INSERT ON candle_revisions
BEGIN
    INSERT INTO revision_ledger(series_key, open_ms, revision) VALUES (new.series_key, new.open_ms, new.revision);
END;

-- Retention (or an operator) removing a revision removes its ledger row; the sequence never repeats.
CREATE TRIGGER candle_revisions_ledger_del AFTER DELETE ON candle_revisions
BEGIN
    DELETE FROM revision_ledger WHERE series_key = old.series_key AND open_ms = old.open_ms AND revision = old.revision;
END;

-- A series takes part in derived replay once it has a row here (explicit attach). Series that
-- already existed under 0001 start at their current head ('legacy_baseline'): their history is
-- context, exactly as the first-logged-row rule treated it.
CREATE TABLE derived_offsets (
    series_key     TEXT PRIMARY KEY REFERENCES series(series_key),
    processed_seq  INTEGER NOT NULL CHECK (processed_seq >= 0),
    attach_mode    TEXT NOT NULL CHECK (attach_mode IN ('legacy_baseline', 'baseline', 'replay_all')),
    attached_ms    INTEGER NOT NULL,
    updated_ms     INTEGER NOT NULL
);

INSERT INTO derived_offsets(series_key, processed_seq, attach_mode, attached_ms, updated_ms)
SELECT series_key, MAX(seq), 'legacy_baseline', 0, 0 FROM revision_ledger GROUP BY series_key;

-- Checkpoint validation data. engine_checkpoints.series_key is the STORAGE key
-- ('provider|SYMBOL|TF'). A restore is accepted only when engine_version, lineage_id,
-- format_version, the state hash and the recomputed prefix hash all match.
ALTER TABLE engine_checkpoints ADD COLUMN lineage_id TEXT NOT NULL DEFAULT '';
ALTER TABLE engine_checkpoints ADD COLUMN state_sha256 TEXT;
ALTER TABLE engine_checkpoints ADD COLUMN format_version INTEGER NOT NULL DEFAULT 0;
