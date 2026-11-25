from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from self_core import SelfConfig, SelfDB, SelfEngine, SessionCredentialStore


class FakeBackend:
    priority = 1


class FakeKeyring:
    def __init__(
        self,
        priority: float = 1,
        backend_module: str = "keyring.backends.Windows",
        backend_name: str = "WinVaultKeyring",
    ):
        backend_type = type(
            backend_name,
            (),
            {"priority": priority, "__module__": backend_module},
        )
        self.backend = backend_type()
        self.values: dict[tuple[str, str], str] = {}

    def get_keyring(self):
        return self.backend

    def get_password(self, service: str, account: str):
        return self.values.get((service, account))

    def set_password(self, service: str, account: str, value: str):
        self.values[(service, account)] = value


class SessionCredentialStoreTests(unittest.TestCase):
    def test_session_is_stored_and_retrieved_from_os_keyring_adapter(self):
        keyring = FakeKeyring()
        store = SessionCredentialStore(12345, keyring_api=keyring)

        store.set("telethon-session-secret")

        self.assertEqual(store.get(), "telethon-session-secret")
        self.assertEqual(
            keyring.values,
            {("MR_SIAVASH_EL_IR_BOT", "telethon-user-session:12345"): "telethon-session-secret"},
        )

    def test_session_account_is_scoped_by_api_id(self):
        keyring = FakeKeyring()
        first = SessionCredentialStore(111, keyring_api=keyring)
        second = SessionCredentialStore(222, keyring_api=keyring)

        first.set("first-session")
        second.set("second-session")

        self.assertEqual(first.get(), "first-session")
        self.assertEqual(second.get(), "second-session")

    def test_untrusted_keyring_backend_fails_closed(self):
        store = SessionCredentialStore(12345, keyring_api=FakeKeyring(priority=0))
        with self.assertRaisesRegex(RuntimeError, "No trusted OS credential store"):
            store.set("telethon-session-secret")

    def test_plaintext_keyring_is_rejected_even_with_positive_priority(self):
        store = SessionCredentialStore(
            12345,
            keyring_api=FakeKeyring(
                priority=0.5,
                backend_module="keyrings.alt.file",
                backend_name="PlaintextKeyring",
            ),
        )
        with self.assertRaisesRegex(RuntimeError, "No trusted OS credential store"):
            store.set("telethon-session-secret")

    def test_unknown_custom_backend_is_rejected_even_with_high_priority(self):
        store = SessionCredentialStore(
            12345,
            keyring_api=FakeKeyring(
                priority=10,
                backend_module="custom.keyring",
                backend_name="CustomKeyring",
            ),
        )
        with self.assertRaisesRegex(RuntimeError, "No trusted OS credential store"):
            store.set("telethon-session-secret")

    def test_empty_or_oversized_session_is_rejected(self):
        store = SessionCredentialStore(12345, keyring_api=FakeKeyring())
        for value in ("", "x" * 16385):
            with self.subTest(length=len(value)), self.assertRaises(ValueError):
                store.set(value)


class LegacySessionMigrationTests(unittest.TestCase):
    def test_legacy_sqlite_session_is_moved_only_after_explicit_confirmation(self):
        with tempfile.TemporaryDirectory() as directory:
            db = SelfDB(str(Path(directory) / "self.db"))
            db.x(
                "INSERT INTO self_config (key, value) VALUES (?, ?)",
                ("session_string", "legacy-plaintext-session"),
            )
            keyring = FakeKeyring()
            store = SessionCredentialStore(12345, keyring_api=keyring)
            engine = SelfEngine(
                SelfConfig(api_id=12345, db_path=str(Path(directory) / "self.db")),
                session_store=store,
            )

            with self.assertRaisesRegex(ValueError, "Explicit confirmation"):
                engine.migrate_legacy_session_to_keyring()

            self.assertIsNotNone(db.one("SELECT value FROM self_config WHERE key='session_string'"))
            self.assertTrue(engine.migrate_legacy_session_to_keyring(confirmed=True))
            self.assertEqual(store.get(), "legacy-plaintext-session")
            self.assertIsNone(db.one("SELECT value FROM self_config WHERE key='session_string'"))

    def test_selfdb_refuses_new_plaintext_session_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            db = SelfDB(str(Path(directory) / "self.db"))
            with self.assertRaisesRegex(ValueError, "OS credential store"):
                db.set("session_string", "do-not-store-me")


if __name__ == "__main__":
    unittest.main()
