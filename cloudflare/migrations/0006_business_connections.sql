-- Store only a hash of the Business connection identifier.
-- Chat IDs and message contents are never persisted by this connection registry.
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
