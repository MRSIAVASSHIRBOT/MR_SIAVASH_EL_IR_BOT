from __future__ import annotations

import unittest

from adapters.credentials import ProviderCredentialStore


class FakeBackend:
    priority = 1


class FakeKeyring:
    def __init__(self, backend=None):
        self.backend = backend or FakeBackend()
        self.values = {}

    def get_keyring(self):
        return self.backend

    def get_password(self, service, account):
        return self.values.get((service, account))

    def set_password(self, service, account, value):
        self.values[(service, account)] = value

    def delete_password(self, service, account):
        self.values.pop((service, account), None)


class ProviderCredentialStoreTests(unittest.TestCase):
    def test_round_trip_uses_os_credential_api(self):
        backend = type("SecretServiceKeyring", (), {"priority": 1, "__module__": "keyring.backends.SecretService"})()
        keyring = FakeKeyring(backend)
        store = ProviderCredentialStore(keyring)
        store.set("groq", "private-test-key")
        self.assertEqual(store.get("groq"), "private-test-key")
        self.assertIn(("MR_SIAVASH_AI_ROUTER", "provider:groq"), keyring.values)
        store.delete("groq")
        self.assertIsNone(store.get("groq"))

    def test_untrusted_or_missing_backend_rejects_plaintext_fallback(self):
        backend = type("PlaintextKeyring", (), {"priority": 1, "__module__": "keyrings.alt.file"})()
        store = ProviderCredentialStore(FakeKeyring(backend))
        with self.assertRaisesRegex(RuntimeError, "No trusted OS credential store"):
            store.set("groq", "private-test-key")
        self.assertIsNone(store.get("groq"))
        with self.assertRaisesRegex(RuntimeError, "No trusted OS credential store"):
            ProviderCredentialStore(None).set("groq", "private-test-key")

    def test_rejects_invalid_provider_names_and_empty_or_oversized_secrets(self):
        store = ProviderCredentialStore(FakeKeyring(
            type("Keyring", (), {"priority": 1, "__module__": "keyring.backends.Windows"})()
        ))
        for name in ("../groq", "", "provider/name"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                store.set(name, "secret")
        for value in ("", "x" * 4097):
            with self.subTest(length=len(value)), self.assertRaises(ValueError):
                store.set("groq", value)


if __name__ == "__main__":
    unittest.main()
