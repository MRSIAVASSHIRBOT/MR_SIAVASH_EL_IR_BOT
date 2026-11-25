# ruff: noqa: I001
"""SQLite compatibility tests for ordered Cloudflare D1 migrations."""

import pathlib
import sqlite3
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "cloudflare" / "migrations"


LEGACY_SCHEMA = """
CREATE TABLE telegram_sessions (
    client_id TEXT PRIMARY KEY,
    telegram_user_id INTEGER NOT NULL,
    credential_ciphertext TEXT NOT NULL,
    access_expires_at INTEGER NOT NULL,
    scopes_json TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE TABLE telegram_processed_updates (
    update_id INTEGER PRIMARY KEY,
    state TEXT NOT NULL CHECK (state IN ('processing', 'retry', 'done')),
    lease_until INTEGER NOT NULL,
    processed_at INTEGER
);
CREATE INDEX idx_telegram_processed_updates_processed_at
    ON telegram_processed_updates (processed_at);
CREATE TABLE telegram_jobs (
    job_id TEXT PRIMARY KEY,
    update_id INTEGER NOT NULL UNIQUE,
    chat_id INTEGER NOT NULL,
    telegram_user_id INTEGER NOT NULL,
    payload_ciphertext TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('pending', 'leased', 'sending', 'done')),
    lease_until INTEGER NOT NULL DEFAULT 0,
    lease_token_hash TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX idx_telegram_jobs_pending
    ON telegram_jobs (state, lease_until, created_at);
CREATE INDEX idx_telegram_jobs_updated_at
    ON telegram_jobs (updated_at);
CREATE TABLE bridge_nonces (
    nonce_hash TEXT PRIMARY KEY,
    expires_at INTEGER NOT NULL
);
CREATE INDEX idx_bridge_nonces_expires_at ON bridge_nonces (expires_at);
"""


class DeliveryMigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(LEGACY_SCHEMA)
        self.db.execute(
            "INSERT INTO telegram_sessions VALUES (?, ?, ?, ?, ?, ?)",
            ("client", 123, "encrypted-credential", 9999999999, '["status:read"]', 1),
        )
        self.db.execute(
            "INSERT INTO telegram_processed_updates VALUES (?, ?, ?, ?)",
            (100, "done", 0, 10),
        )
        self.db.execute(
            "INSERT INTO telegram_jobs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("job-done", 100, 123, 123, "ciphertext-done", "done", 0, None, 1, 1, 10),
        )
        self.db.commit()

    def tearDown(self) -> None:
        self.db.close()

    def apply_migration(self, name: str) -> None:
        self.db.executescript((MIGRATIONS / name).read_text(encoding="utf-8"))

    def test_ordered_migrations_preserve_data_and_add_delivery_state(self) -> None:
        self.apply_migration("0002_delivery_unknown.sql")
        self.db.execute(
            "INSERT INTO telegram_processed_updates VALUES (?, ?, ?, ?)",
            (101, "delivery_unknown", 0, None),
        )
        self.db.execute(
            "INSERT INTO telegram_jobs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("job-unknown", 101, 123, 123, "ciphertext-unknown", "delivery_unknown", 0, None, 1, 2, 3),
        )
        self.db.commit()

        self.apply_migration("0003_delivery_retry_policy.sql")
        self.apply_migration("0004_webhook_update_lease_fencing.sql")
        self.apply_migration("0005_delivery_unknown_operator_review.sql")
        self.apply_migration("0006_business_connections.sql")

        session = self.db.execute("SELECT * FROM telegram_sessions WHERE client_id='client'").fetchone()
        self.assertIsNotNone(session)
        self.assertEqual(session["credential_ciphertext"], "encrypted-credential")

        done = self.db.execute("SELECT * FROM telegram_processed_updates WHERE update_id=100").fetchone()
        unknown = self.db.execute("SELECT * FROM telegram_processed_updates WHERE update_id=101").fetchone()
        self.assertEqual(done["state"], "done")
        self.assertIsNone(done["lease_token_hash"])
        self.assertIsNone(unknown["lease_token_hash"])
        self.assertEqual(done["attempts"], 0)
        self.assertGreater(done["expires_at"], 0)
        self.assertEqual(unknown["state"], "delivery_unknown")

        preserved = self.db.execute("SELECT * FROM telegram_jobs WHERE job_id='job-done'").fetchone()
        quarantined = self.db.execute("SELECT * FROM telegram_jobs WHERE job_id='job-unknown'").fetchone()
        self.assertEqual(preserved["payload_ciphertext"], "ciphertext-done")
        self.assertEqual(preserved["state"], "done")
        self.assertGreater(preserved["expires_at"], 0)
        self.assertEqual(quarantined["state"], "delivery_unknown")
        self.assertEqual(quarantined["payload_ciphertext"], "ciphertext-unknown")

        self.db.execute(
            "INSERT INTO telegram_processed_updates (update_id, state, lease_until, attempts, expires_at) VALUES (?, 'failed', 0, 8, 9999999999)",
            (102,),
        )
        self.db.execute(
            "INSERT INTO telegram_processed_updates (update_id, state, lease_until, attempts, expires_at) VALUES (?, 'expired', 0, 1, 1)",
            (103,),
        )
        self.db.execute(
            "INSERT INTO telegram_jobs (job_id, update_id, chat_id, telegram_user_id, payload_ciphertext, state, attempts, created_at, updated_at, available_at, expires_at) VALUES (?, ?, ?, ?, ?, 'pending', 0, 1, 1, 0, 9999999999)",
            ("job-retry", 104, 123, 123, "ciphertext-retry"),
        )
        self.db.execute(
            "INSERT INTO telegram_delivery_attempts (attempt_id, update_id, job_id, channel, outcome, started_at) VALUES (?, ?, ?, 'bridge', 'started', 1)",
            ("attempt-1", 104, "job-retry"),
        )
        self.db.execute(
            "UPDATE telegram_delivery_attempts SET outcome='rejected', http_status=429, telegram_error_code=429, retry_after=7, error_kind='telegram_rejected', completed_at=2 WHERE attempt_id='attempt-1' AND outcome='started'"
        )
        attempt = self.db.execute("SELECT * FROM telegram_delivery_attempts WHERE attempt_id='attempt-1'").fetchone()
        self.assertEqual(attempt["outcome"], "rejected")
        self.assertEqual(attempt["retry_after"], 7)
        self.assertEqual(attempt["telegram_error_code"], 429)

    def test_delivery_attempts_enforce_unique_identity_and_allowed_states(self) -> None:
        self.apply_migration("0002_delivery_unknown.sql")
        self.apply_migration("0003_delivery_retry_policy.sql")
        self.apply_migration("0004_webhook_update_lease_fencing.sql")
        self.apply_migration("0005_delivery_unknown_operator_review.sql")
        self.apply_migration("0006_business_connections.sql")
        insert = ("attempt-x", 1, None, "webhook", "started", 1)
        self.db.execute(
            "INSERT INTO telegram_delivery_attempts (attempt_id, update_id, job_id, channel, outcome, started_at) VALUES (?, ?, ?, ?, ?, ?)",
            insert,
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "INSERT INTO telegram_delivery_attempts (attempt_id, update_id, job_id, channel, outcome, started_at) VALUES (?, ?, ?, ?, ?, ?)",
                insert,
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "INSERT INTO telegram_delivery_attempts (attempt_id, channel, outcome, started_at) VALUES ('bad-channel', 'telegram', 'started', 1)"
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "INSERT INTO telegram_processed_updates (update_id, state, lease_until) VALUES (200, 'unknown-state', 0)"
            )


    def test_delivery_review_audit_is_unique_scoped_and_metadata_only(self) -> None:
        for migration in (
            "0002_delivery_unknown.sql",
            "0003_delivery_retry_policy.sql",
            "0004_webhook_update_lease_fencing.sql",
            "0005_delivery_unknown_operator_review.sql",
            "0006_business_connections.sql",
        ):
            self.apply_migration(migration)

        columns = {
            row["name"]
            for row in self.db.execute("PRAGMA table_info(telegram_delivery_reviews)").fetchall()
        }
        self.assertEqual(
            columns,
            {
                "review_id", "resource_type", "resource_id", "decision",
                "reason_code", "reviewer_fingerprint", "reviewed_at",
            },
        )

        record = (
            "review-1", "job", "job-unknown", "confirmed_not_delivered",
            "telegram_chat_history_checked", "fingerprint-only", 100,
        )
        self.db.execute(
            "INSERT INTO telegram_delivery_reviews VALUES (?, ?, ?, ?, ?, ?, ?)",
            record,
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "INSERT INTO telegram_delivery_reviews VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("review-2", "job", "job-unknown", "confirmed_delivered", "recipient_confirmation", "fingerprint-only", 101),
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "INSERT INTO telegram_delivery_reviews VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("review-3", "update", "101", "replayed", "recipient_confirmation", "fingerprint-only", 102),
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "INSERT INTO telegram_delivery_reviews VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("review-4", "update", "102", "confirmed_delivered", "free_text", "fingerprint-only", 103),
            )


    def test_business_connection_registry_stores_only_hashed_connection_ids(self) -> None:
        for migration in (
            "0002_delivery_unknown.sql",
            "0003_delivery_retry_policy.sql",
            "0004_webhook_update_lease_fencing.sql",
            "0005_delivery_unknown_operator_review.sql",
            "0006_business_connections.sql",
        ):
            self.apply_migration(migration)

        columns = {
            row["name"]
            for row in self.db.execute("PRAGMA table_info(telegram_business_connections)").fetchall()
        }
        self.assertEqual(
            columns,
            {
                "connection_id_hash", "owner_user_id", "is_enabled",
                "can_read_messages", "can_reply", "updated_at",
            },
        )
        self.db.execute(
            "INSERT INTO telegram_business_connections VALUES (?, ?, ?, ?, ?, ?)",
            ("a" * 64, 123456789, 1, 1, 1, 100),
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "INSERT INTO telegram_business_connections VALUES (?, ?, ?, ?, ?, ?)",
                ("a" * 64, 123456789, 1, 1, 1, 101),
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "INSERT INTO telegram_business_connections VALUES (?, ?, ?, ?, ?, ?)",
                ("b" * 64, 123456789, 2, 1, 1, 102),
            )
        self.db.commit()


if __name__ == "__main__":
    unittest.main()