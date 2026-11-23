-- Delivery retry and audit state expansion. Apply after 0002_delivery_unknown.sql.
-- This migration preserves all rows and does not replay or resolve delivery_unknown records.
CREATE TABLE telegram_processed_updates_v3 (
    update_id INTEGER PRIMARY KEY,
    state TEXT NOT NULL CHECK (state IN ('processing', 'retry', 'sending', 'delivery_unknown', 'done', 'failed', 'expired')),
    lease_until INTEGER NOT NULL,
    processed_at INTEGER,
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    expires_at INTEGER NOT NULL DEFAULT 0
);
INSERT INTO telegram_processed_updates_v3 (update_id, state, lease_until, processed_at, attempts, expires_at)
SELECT update_id, state, lease_until, processed_at, 0, unixepoch() + 604800
FROM telegram_processed_updates;
DROP TABLE telegram_processed_updates;
ALTER TABLE telegram_processed_updates_v3 RENAME TO telegram_processed_updates;
CREATE INDEX idx_telegram_processed_updates_processed_at
    ON telegram_processed_updates (processed_at);

CREATE TABLE telegram_jobs_v3 (
    job_id TEXT PRIMARY KEY,
    update_id INTEGER NOT NULL UNIQUE,
    chat_id INTEGER NOT NULL,
    telegram_user_id INTEGER NOT NULL,
    payload_ciphertext TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('pending', 'leased', 'sending', 'delivery_unknown', 'done', 'failed', 'expired')),
    lease_until INTEGER NOT NULL DEFAULT 0,
    lease_token_hash TEXT,
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    available_at INTEGER NOT NULL DEFAULT 0,
    expires_at INTEGER NOT NULL DEFAULT 0,
    last_error TEXT
);
INSERT INTO telegram_jobs_v3 (job_id, update_id, chat_id, telegram_user_id, payload_ciphertext, state, lease_until, lease_token_hash, attempts, created_at, updated_at, available_at, expires_at, last_error)
SELECT job_id, update_id, chat_id, telegram_user_id, payload_ciphertext, state, lease_until, lease_token_hash, attempts, created_at, updated_at, unixepoch(), unixepoch() + 604800, NULL
FROM telegram_jobs;
DROP TABLE telegram_jobs;
ALTER TABLE telegram_jobs_v3 RENAME TO telegram_jobs;
CREATE INDEX idx_telegram_jobs_pending
    ON telegram_jobs (state, available_at, lease_until, created_at);
CREATE INDEX idx_telegram_jobs_updated_at
    ON telegram_jobs (updated_at);

CREATE TABLE telegram_delivery_attempts (
    attempt_id TEXT PRIMARY KEY,
    update_id INTEGER,
    job_id TEXT,
    channel TEXT NOT NULL CHECK (channel IN ('webhook', 'bridge')),
    outcome TEXT NOT NULL CHECK (outcome IN ('started', 'delivered', 'rejected', 'ambiguous')),
    http_status INTEGER,
    telegram_error_code INTEGER,
    retry_after INTEGER,
    error_kind TEXT,
    started_at INTEGER NOT NULL,
    completed_at INTEGER
);
CREATE INDEX idx_telegram_delivery_attempts_update
    ON telegram_delivery_attempts (update_id, started_at);
CREATE INDEX idx_telegram_delivery_attempts_job
    ON telegram_delivery_attempts (job_id, started_at);
CREATE INDEX idx_telegram_delivery_attempts_started_at
    ON telegram_delivery_attempts (started_at);