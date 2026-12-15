-- V7 notifications (applied idempotently by notifications.pairing.Destinations; NOT a numbered migration because
-- tests/test_v7_db.py pins migrations == [1]; the integrator may promote this to 0002_notify.sql): per-destination state/rules and one-time pairing codes.
CREATE TABLE IF NOT EXISTS notify_destinations (
    destination  TEXT PRIMARY KEY,
    user_id      TEXT REFERENCES users(user_id),
    channel      TEXT NOT NULL DEFAULT 'telegram',
    chat_id      TEXT,
    rules        TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(rules)),
    paused       INTEGER NOT NULL DEFAULT 0 CHECK (paused IN (0, 1)),
    state        TEXT NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'unlinked')),
    created_ms   INTEGER NOT NULL,
    updated_ms   INTEGER NOT NULL
);

-- Only the sha256 of the code is stored. used_ms IS NULL AND expires_ms > now => redeemable once.
CREATE TABLE IF NOT EXISTS notify_pairing (
    code_hash   TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL REFERENCES users(user_id),
    expires_ms  INTEGER NOT NULL,
    used_ms     INTEGER,
    created_ms  INTEGER NOT NULL
);

-- Finds the earlier messages about one signal without scanning the outbox (Notifier._latest).
CREATE INDEX IF NOT EXISTS notification_outbox_signal
    ON notification_outbox(destination, json_extract(payload, '$.record.dedupe_key'), id);
