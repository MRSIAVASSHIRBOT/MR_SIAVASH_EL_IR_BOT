-- Add fencing for direct Telegram webhook update claims.
-- Existing rows remain valid with a NULL token; newly claimed rows store only
-- the SHA-256 hash of a fresh per-claim token.
ALTER TABLE telegram_processed_updates ADD COLUMN lease_token_hash TEXT;
