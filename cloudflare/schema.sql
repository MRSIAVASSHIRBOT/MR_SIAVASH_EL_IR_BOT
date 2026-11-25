CREATE TABLE IF NOT EXISTS telegram_sessions (
    client_id TEXT PRIMARY KEY,
    telegram_user_id INTEGER NOT NULL,
    credential_ciphertext TEXT NOT NULL,
    access_expires_at INTEGER NOT NULL,
    scopes_json TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS telegram_processed_updates (
    update_id INTEGER PRIMARY KEY,
    state TEXT NOT NULL CHECK (state IN ('processing', 'retry', 'sending', 'delivery_unknown', 'done', 'failed', 'expired')),
    lease_until INTEGER NOT NULL,
    processed_at INTEGER,
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    expires_at INTEGER NOT NULL DEFAULT 0,
    lease_token_hash TEXT
);

CREATE INDEX IF NOT EXISTS idx_telegram_processed_updates_processed_at
    ON telegram_processed_updates (processed_at);

CREATE TABLE IF NOT EXISTS telegram_jobs (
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

CREATE INDEX IF NOT EXISTS idx_telegram_jobs_pending
    ON telegram_jobs (state, available_at, lease_until, created_at);

CREATE INDEX IF NOT EXISTS idx_telegram_jobs_updated_at
    ON telegram_jobs (updated_at);

CREATE TABLE IF NOT EXISTS telegram_delivery_attempts (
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

CREATE INDEX IF NOT EXISTS idx_telegram_delivery_attempts_update
    ON telegram_delivery_attempts (update_id, started_at);
CREATE INDEX IF NOT EXISTS idx_telegram_delivery_attempts_job
    ON telegram_delivery_attempts (job_id, started_at);
CREATE INDEX IF NOT EXISTS idx_telegram_delivery_attempts_started_at
    ON telegram_delivery_attempts (started_at);

CREATE TABLE IF NOT EXISTS bridge_nonces (
    nonce_hash TEXT PRIMARY KEY,
    expires_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_bridge_nonces_expires_at
    ON bridge_nonces (expires_at);

-- Record a one-time operator disposition for an ambiguous Telegram send.
-- The review never restores a queue state or replays a message.
CREATE TABLE IF NOT EXISTS telegram_delivery_reviews (
    review_id TEXT PRIMARY KEY,
    resource_type TEXT NOT NULL CHECK (resource_type IN ('job', 'update')),
    resource_id TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('confirmed_delivered', 'confirmed_not_delivered')),
    reason_code TEXT NOT NULL CHECK (reason_code IN ('telegram_chat_history_checked', 'recipient_confirmation')),
    reviewer_fingerprint TEXT NOT NULL,
    reviewed_at INTEGER NOT NULL,
    UNIQUE (resource_type, resource_id)
);

CREATE INDEX IF NOT EXISTS idx_telegram_delivery_reviews_reviewed_at
    ON telegram_delivery_reviews (reviewed_at);

-- Business Bot connection state; identifiers are stored as hashes only.

CREATE TABLE IF NOT EXISTS telegram_business_connections (
    connection_id_hash TEXT PRIMARY KEY,
    owner_user_id INTEGER NOT NULL,
    is_enabled INTEGER NOT NULL CHECK (is_enabled IN (0, 1)),
    can_read_messages INTEGER NOT NULL CHECK (can_read_messages IN (0, 1)),
    can_reply INTEGER NOT NULL CHECK (can_reply IN (0, 1)),
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_telegram_business_connections_owner
    ON telegram_business_connections (owner_user_id, is_enabled);
