-- Extend update processing with a durable sending/quarantine state.
CREATE TABLE telegram_processed_updates_new (
    update_id INTEGER PRIMARY KEY,
    state TEXT NOT NULL CHECK (state IN ('processing', 'retry', 'sending', 'delivery_unknown', 'done')),
    lease_until INTEGER NOT NULL,
    processed_at INTEGER
);

INSERT INTO telegram_processed_updates_new (update_id, state, lease_until, processed_at)
SELECT update_id, state, lease_until, processed_at
FROM telegram_processed_updates;

DROP TABLE telegram_processed_updates;
ALTER TABLE telegram_processed_updates_new RENAME TO telegram_processed_updates;

CREATE INDEX IF NOT EXISTS idx_telegram_processed_updates_processed_at
    ON telegram_processed_updates (processed_at);

-- Rebuild telegram_jobs to add a durable quarantine state for uncertain
-- Telegram send outcomes. Existing jobs and lease metadata are preserved.
CREATE TABLE telegram_jobs_new (
    job_id TEXT PRIMARY KEY,
    update_id INTEGER NOT NULL UNIQUE,
    chat_id INTEGER NOT NULL,
    telegram_user_id INTEGER NOT NULL,
    payload_ciphertext TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('pending', 'leased', 'sending', 'delivery_unknown', 'done')),
    lease_until INTEGER NOT NULL DEFAULT 0,
    lease_token_hash TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

INSERT INTO telegram_jobs_new (
    job_id, update_id, chat_id, telegram_user_id, payload_ciphertext,
    state, lease_until, lease_token_hash, attempts, created_at, updated_at
)
SELECT
    job_id, update_id, chat_id, telegram_user_id, payload_ciphertext,
    state, lease_until, lease_token_hash, attempts, created_at, updated_at
FROM telegram_jobs;

DROP TABLE telegram_jobs;
ALTER TABLE telegram_jobs_new RENAME TO telegram_jobs;

CREATE INDEX IF NOT EXISTS idx_telegram_jobs_pending
    ON telegram_jobs (state, lease_until, created_at);

CREATE INDEX IF NOT EXISTS idx_telegram_jobs_updated_at
    ON telegram_jobs (updated_at);
