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
