-- MSAS V7 durable store, schema 0001 (see docs/v7/DATABASE_ERD.md).
-- Applied once inside one transaction by market_gateway.db.sqlite_store.open_db;
-- its sha256 is recorded in schema_migrations. NEVER edit this file after
-- release: add 0002_*.sql instead (an edited file is refused as schema drift).
-- Times are integer UTC milliseconds. No plaintext secrets: token columns hold
-- only hashes or references to an external secret store.

CREATE TABLE providers (
    provider_id   TEXT PRIMARY KEY,
    name          TEXT,
    created_ms    INTEGER NOT NULL
);

CREATE TABLE instruments (
    provider_id   TEXT NOT NULL REFERENCES providers(provider_id),
    symbol        TEXT NOT NULL,
    venue         TEXT,
    market_type   TEXT,
    price_basis   TEXT,
    created_ms    INTEGER NOT NULL,
    PRIMARY KEY (provider_id, symbol)
);

-- One row per physical series = CSV folder live/<provider>/<SYMBOL>/<TF>.
-- series_key here is the storage key 'provider|SYMBOL|TF' (unique per
-- DATA_CONTRACT section 1); the long contract key and lineage come from
-- write_meta() and are kept as lineage metadata.
CREATE TABLE series (
    series_key          TEXT PRIMARY KEY,
    provider_id         TEXT NOT NULL,
    symbol              TEXT NOT NULL,
    timeframe           TEXT NOT NULL,
    contract_series_key TEXT,
    lineage_id          TEXT,
    meta_json           TEXT,
    truncated           INTEGER NOT NULL DEFAULT 0 CHECK (truncated IN (0, 1)),
    created_ms          INTEGER NOT NULL,
    updated_ms          INTEGER NOT NULL,
    UNIQUE (provider_id, symbol, timeframe),
    FOREIGN KEY (provider_id, symbol) REFERENCES instruments(provider_id, symbol)
);

-- Append-only audit trail: a changed observation of a stored candle is a new
-- revision; identical duplicates never add a row.
CREATE TABLE candle_revisions (
    series_key   TEXT NOT NULL REFERENCES series(series_key),
    open_ms      INTEGER NOT NULL,
    revision     INTEGER NOT NULL CHECK (revision >= 1),
    open         REAL NOT NULL,
    high         REAL NOT NULL,
    low          REAL NOT NULL,
    close        REAL NOT NULL,
    volume       REAL,
    finality     TEXT CHECK (finality IS NULL OR finality IN ('final_native', 'final_settled', 'corrected')),
    received_ms  INTEGER NOT NULL,
    source       TEXT NOT NULL,
    PRIMARY KEY (series_key, open_ms, revision)
) WITHOUT ROWID;

CREATE VIEW candles_current AS
SELECT c.series_key, c.open_ms, c.revision, c.open, c.high, c.low, c.close, c.volume,
       c.finality, c.received_ms, c.source
FROM candle_revisions AS c
WHERE c.revision = (SELECT MAX(m.revision) FROM candle_revisions AS m
                    WHERE m.series_key = c.series_key AND m.open_ms = c.open_ms);

-- through_open_ms commits with the candle revisions (transaction 1);
-- processed_cursor commits with derived events + outbox (transaction 2).
CREATE TABLE ingestion_offsets (
    series_key        TEXT PRIMARY KEY REFERENCES series(series_key),
    through_open_ms   INTEGER,
    processed_cursor  INTEGER,
    updated_ms        INTEGER NOT NULL
);

CREATE TABLE gaps (
    series_key        TEXT NOT NULL REFERENCES series(series_key),
    first_missing_ms  INTEGER NOT NULL,
    last_missing_ms   INTEGER NOT NULL,
    detected_ms       INTEGER NOT NULL,
    resolved_ms       INTEGER,
    PRIMARY KEY (series_key, first_missing_ms)
);

-- Durable global cursor. series_key is the contract key of the event (free
-- text, not a foreign key: derived events may outlive a storage series).
CREATE TABLE event_log (
    cursor      INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id    TEXT UNIQUE NOT NULL,
    series_key  TEXT,
    type        TEXT NOT NULL,
    payload     TEXT NOT NULL CHECK (json_valid(payload)),
    created_ms  INTEGER NOT NULL
);
CREATE INDEX event_log_series_cursor ON event_log(series_key, cursor);

CREATE TABLE engine_checkpoints (
    series_key       TEXT NOT NULL,
    engine_version   TEXT NOT NULL,
    through_open_ms  INTEGER NOT NULL,
    prefix_hash      TEXT NOT NULL,
    state            TEXT NOT NULL CHECK (json_valid(state)),
    created_ms       INTEGER NOT NULL,
    PRIMARY KEY (series_key, engine_version, through_open_ms)
);

CREATE TABLE notification_outbox (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    destination      TEXT NOT NULL,
    event_id         TEXT NOT NULL,
    revision         INTEGER NOT NULL DEFAULT 0,
    payload          TEXT NOT NULL CHECK (json_valid(payload)),
    state            TEXT NOT NULL DEFAULT 'pending'
                     CHECK (state IN ('pending', 'sending', 'sent', 'uncertain', 'dead')),
    attempts         INTEGER NOT NULL DEFAULT 0,
    next_attempt_ms  INTEGER NOT NULL,
    message_ref      TEXT,
    last_error       TEXT,
    created_ms       INTEGER NOT NULL,
    updated_ms       INTEGER NOT NULL,
    UNIQUE (destination, event_id, revision)
);
CREATE INDEX notification_outbox_due ON notification_outbox(state, next_attempt_ms, id);

CREATE TABLE notification_deliveries (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    outbox_id    INTEGER NOT NULL REFERENCES notification_outbox(id),
    attempt      INTEGER NOT NULL,
    outcome      TEXT NOT NULL CHECK (outcome IN ('sent', 'uncertain', 'retry', 'dead')),
    detail       TEXT,
    message_ref  TEXT,
    at_ms        INTEGER NOT NULL
);
CREATE INDEX notification_deliveries_outbox ON notification_deliveries(outbox_id, attempt);

CREATE TABLE users (
    user_id       TEXT PRIMARY KEY,
    display_name  TEXT,
    created_ms    INTEGER NOT NULL
);

-- push_token_hash: sha256 of the device token; token_ref: key in an external
-- secret store. The raw token is never stored here.
CREATE TABLE devices (
    device_id        TEXT PRIMARY KEY,
    user_id          TEXT NOT NULL REFERENCES users(user_id),
    platform         TEXT,
    push_token_hash  TEXT,
    token_ref        TEXT,
    created_ms       INTEGER NOT NULL,
    last_seen_ms     INTEGER
);

CREATE TABLE watchlists (
    watchlist_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       TEXT NOT NULL REFERENCES users(user_id),
    name          TEXT NOT NULL,
    items         TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(items)),
    created_ms    INTEGER NOT NULL,
    UNIQUE (user_id, name)
);

CREATE TABLE user_settings (
    user_id     TEXT NOT NULL REFERENCES users(user_id),
    key         TEXT NOT NULL,
    value       TEXT NOT NULL CHECK (json_valid(value)),
    updated_ms  INTEGER NOT NULL,
    PRIMARY KEY (user_id, key)
);

CREATE TABLE alert_rules (
    rule_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT NOT NULL REFERENCES users(user_id),
    series_key  TEXT NOT NULL,
    rule        TEXT NOT NULL CHECK (json_valid(rule)),
    enabled     INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    created_ms  INTEGER NOT NULL
);
CREATE INDEX alert_rules_series ON alert_rules(series_key, enabled);

CREATE TABLE subscriptions (
    user_id      TEXT NOT NULL REFERENCES users(user_id),
    series_key   TEXT NOT NULL,
    destination  TEXT NOT NULL,
    created_ms   INTEGER NOT NULL,
    PRIMARY KEY (user_id, series_key, destination)
);
