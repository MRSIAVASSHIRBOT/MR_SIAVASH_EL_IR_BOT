from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from ai_router import AIRouter, Provider


class FakeResponse:
    def __init__(
        self,
        payload: Any = None,
        *,
        text: str = "",
        error: Exception | None = None,
    ) -> None:
        self.payload = payload
        self.text = text
        self.error = error

    def raise_for_status(self) -> None:
        if self.error is not None:
            raise self.error

    def json(self) -> Any:
        return self.payload


class FakeSession:
    def __init__(self) -> None:
        self.posts: list[tuple[str, dict[str, Any]]] = []
        self.gets: list[tuple[str, dict[str, Any]]] = []
        self.post_responses: list[FakeResponse] = []
        self.get_responses: list[FakeResponse] = []

    def post(self, url: str, **kwargs: Any) -> FakeResponse:
        self.posts.append((url, kwargs))
        if not self.post_responses:
            raise AssertionError("No fake POST response was configured")
        return self.post_responses.pop(0)

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        self.gets.append((url, kwargs))
        if not self.get_responses:
            raise AssertionError("No fake GET response was configured")
        return self.get_responses.pop(0)


class FakeCredentialStore:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get(self, name: str) -> str | None:
        return self.values.get(name)

    def set(self, name: str, secret: str) -> None:
        self.values[name] = secret

    def delete(self, name: str) -> None:
        self.values.pop(name, None)


class AIRouterBaselineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.session = FakeSession()
        self.credentials = FakeCredentialStore()
        self.router = AIRouter(
            config_path=str(root / "ai_providers.json"),
            override_path=str(root / "ai_overrides.json"),
            http_session=self.session,
            credential_store=self.credentials,
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def provider(
        self,
        name: str,
        *,
        kind: str = "openai",
        priority: int = 50,
        enabled: bool = True,
        base_url: str | None = None,
    ) -> Provider:
        return Provider(
            name=name,
            kind=kind,
            base_url=base_url or f"https://{name}.example/v1",
            model="test-model",
            api_key="test-key-not-a-real-secret",
            enabled=enabled,
            priority=priority,
            timeout=5,
            max_tokens=96,
            temperature=0.25,
        )

    @staticmethod
    def completion(text: str) -> FakeResponse:
        return FakeResponse(
            {"choices": [{"message": {"content": text}}]}
        )

    def test_openai_compatible_adapter_uses_provider_settings(self) -> None:
        provider = self.provider("alpha")
        self.session.post_responses.append(self.completion("ready"))

        result = self.router._call_openai(provider, "hello", "system")

        self.assertEqual(result, "ready")
        url, request = self.session.posts[0]
        self.assertEqual(url, "https://alpha.example/v1/chat/completions")
        self.assertEqual(request["json"]["model"], "test-model")
        self.assertEqual(request["json"]["max_tokens"], 96)
        self.assertEqual(request["json"]["temperature"], 0.25)
        self.assertEqual(
            request["headers"]["Authorization"],
            "Bearer test-key-not-a-real-secret",
        )

    def test_ollama_adapter_uses_chat_endpoint(self) -> None:
        provider = self.provider(
            "local",
            kind="ollama",
            base_url="http://127.0.0.1:11434",
        )
        self.session.post_responses.append(
            FakeResponse({"message": {"content": "local reply"}})
        )

        result = self.router._call_ollama(provider, "hello", None)

        self.assertEqual(result, "local reply")
        url, request = self.session.posts[0]
        self.assertEqual(url, "http://127.0.0.1:11434/api/chat")
        self.assertEqual(request["json"]["options"]["num_predict"], 96)

    def test_huggingface_adapter_parses_generated_text(self) -> None:
        provider = self.provider(
            "hf",
            kind="huggingface",
            base_url="https://huggingface.example",
        )
        self.session.post_responses.append(
            FakeResponse([{"generated_text": "generated"}])
        )

        result = self.router._call_huggingface(provider, "hello", None)

        self.assertEqual(result, "generated")
        self.assertTrue(
            self.session.posts[0][0].endswith("/models/test-model")
        )

    def test_pollinations_adapter_uses_configured_model(self) -> None:
        provider = self.provider(
            "pollinations",
            kind="pollinations",
            base_url="https://pollinations.example",
        )
        self.session.get_responses.append(FakeResponse(text="generated"))

        result = self.router._call_pollinations(provider, "hello", "system")

        self.assertEqual(result, "generated")
        url, request = self.session.gets[0]
        self.assertIn("system", url)
        self.assertEqual(request["params"]["model"], "test-model")

    def test_router_uses_lowest_priority_number_first(self) -> None:
        self.router.providers = [
            self.provider("later", priority=50),
            self.provider("first", priority=10),
        ]
        self.session.post_responses.append(self.completion("first result"))

        result, provider_name = self.router.ask("hello")

        self.assertEqual((result, provider_name), ("first result", "first"))
        self.assertEqual(
            self.session.posts[0][0],
            "https://first.example/v1/chat/completions",
        )

    def test_per_chat_override_selects_the_requested_provider(self) -> None:
        self.router.providers = [
            self.provider("default", priority=10),
            self.provider("selected", priority=90),
        ]
        self.router.set_override(12345, "selected")
        self.session.post_responses.append(self.completion("selected result"))

        result, provider_name = self.router.ask("hello", chat_id=12345)

        self.assertEqual((result, provider_name), ("selected result", "selected"))

    def test_failed_provider_falls_back_and_records_history(self) -> None:
        self.router.providers = [
            self.provider("unavailable", priority=10),
            self.provider("backup", priority=20),
        ]
        self.session.post_responses.extend(
            [
                FakeResponse(error=RuntimeError("simulated provider failure")),
                self.completion("backup result"),
            ]
        )

        result, provider_name = self.router.ask("hello")
        stats = self.router.stats_summary()

        self.assertEqual((result, provider_name), ("backup result", "backup"))
        self.assertEqual(stats["calls"], 2)
        self.assertEqual(stats["success"], 1)
        self.assertEqual(stats["per_provider"]["unavailable"]["fail"], 1)
        self.assertEqual(stats["history"][-1]["reason"], "fallback")

    def test_disabled_provider_is_not_called(self) -> None:
        self.router.providers = [
            self.provider("disabled", priority=1, enabled=False),
            self.provider("enabled", priority=2, enabled=True),
        ]
        self.session.post_responses.append(self.completion("enabled result"))

        result, provider_name = self.router.ask("hello")

        self.assertEqual((result, provider_name), ("enabled result", "enabled"))
        self.assertEqual(len(self.session.posts), 1)
        self.assertIn("enabled.example", self.session.posts[0][0])

    def test_provider_configuration_and_chat_override_round_trip(self) -> None:
        configured = self.provider("configured", priority=7)
        self.router.add(configured)
        self.router.set_override(777, "configured")
        exported = self.router.export_config()

        clone = AIRouter(
            config_path=self.router.config_path,
            override_path=self.router.override_path,
            http_session=FakeSession(),
            credential_store=self.credentials,
        )

        self.assertTrue(clone.import_config(exported))
        self.assertEqual(clone.get("configured").model, "test-model")
        self.assertEqual(clone.get_override(777), "configured")

    def test_generation_settings_are_forwarded_to_provider_without_mutating_config(self) -> None:
        provider = self.provider("alpha")
        self.router.providers = [provider]
        self.session.post_responses.append(self.completion("custom settings"))
        result = self.router.ask("hello", max_tokens=123, temperature=1.2)
        self.assertEqual(result, ("custom settings", "alpha"))
        request_body = self.session.posts[0][1]["json"]
        self.assertEqual(request_body["max_tokens"], 123)
        self.assertEqual(request_body["temperature"], 1.2)
        self.assertEqual(provider.max_tokens, 96)
        self.assertEqual(provider.temperature, 0.25)
        self.assertFalse(self.session.posts[0][1]["allow_redirects"])

    def test_ollama_generation_settings_are_forwarded(self) -> None:
        provider = self.provider("local", kind="ollama", base_url="http://127.0.0.1:11434")
        self.session.post_responses.append(FakeResponse({"message": {"content": "ok"}}))
        self.router._call_ollama(provider, "hello", None, max_tokens=777, temperature=0.4)
        body = self.session.posts[0][1]["json"]
        self.assertEqual(body["options"]["num_predict"], 777)
        self.assertEqual(body["options"]["temperature"], 0.4)
        self.assertFalse(self.session.posts[0][1]["allow_redirects"])

    def test_provider_validation_rejects_plain_http_remote_and_reserved_headers(self) -> None:
        with self.assertRaises(ValueError):
            self.router.add(self.provider("remote", base_url="http://remote.example/v1"))
        unsafe = self.provider("unsafe")
        unsafe.extra_headers = {"Authorization": "attacker-key"}
        with self.assertRaises(ValueError):
            self.router.add(unsafe)
        with self.assertRaises(ValueError):
            self.router.add(self.provider("userinfo", base_url="https://user:pass@example.com/v1"))

    def test_export_never_contains_provider_api_keys(self) -> None:
        provider = self.provider("secret-provider")
        self.router.add(provider)
        exported = self.router.export_config()
        encoded = json.dumps(exported)
        self.assertNotIn(provider.api_key, encoded)
        exported_provider = next(item for item in exported["providers"] if item["name"] == provider.name)
        self.assertNotIn("api_key", exported_provider)
        self.assertTrue(exported_provider["api_key_configured"])

    def test_import_ignores_external_secret_and_preserves_local_credential(self) -> None:
        local = self.provider("configured")
        self.router.add(local)
        exported = self.router.export_config()
        exported["providers"][0]["api_key"] = "attacker-supplied-secret"
        exported["providers"][0].pop("api_key_configured", None)
        self.assertTrue(self.router.import_config(exported))
        self.assertEqual(self.router.get("configured").api_key, local.api_key)

    def test_legacy_plaintext_provider_key_is_scrubbed_from_json_without_migration(self) -> None:
        import os

        with open(self.router.config_path, encoding="utf-8") as file:
            config = json.load(file)
        custom = self.provider("legacy-provider")
        config["providers"].append({
            "name": custom.name,
            "kind": custom.kind,
            "base_url": custom.base_url,
            "model": custom.model,
            "api_key": "old-plaintext-secret",
            "enabled": True,
            "priority": 44,
            "timeout": 5,
            "max_tokens": 96,
            "temperature": 0.25,
            "extra_headers": {},
            "extra_body": {},
        })
        with open(self.router.config_path, "w", encoding="utf-8") as file:
            json.dump(config, file)
        clone = AIRouter(
            config_path=self.router.config_path,
            override_path=self.router.override_path,
            http_session=FakeSession(),
            credential_store=self.credentials,
        )
        self.assertEqual(clone.get("legacy-provider").api_key, "")
        with open(self.router.config_path, encoding="utf-8") as file:
            rewritten = file.read()
        self.assertNotIn("old-plaintext-secret", rewritten)
        self.assertNotIn('"api_key":', rewritten)

    def test_override_requires_existing_enabled_provider_and_removal_clears_it(self) -> None:
        with self.assertRaises(ValueError):
            self.router.set_override(123, "missing")
        provider = self.provider("selected")
        self.router.add(provider)
        self.router.set_override(123, "selected")
        self.assertEqual(self.router.get_override(123), "selected")
        self.router.remove("selected")
        self.assertIsNone(self.router.get_override(123))

    def test_request_limits_are_validated_before_provider_calls(self) -> None:
        self.router.providers = [self.provider("alpha")]
        for kwargs in ({"max_tokens": 0}, {"temperature": 2.1}, {"temperature": float("nan")}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.router.ask("hello", **kwargs)
        self.assertEqual(self.session.posts, [])

    def test_provider_keys_never_enter_the_json_configuration_file(self) -> None:
        provider = self.provider("private-provider")
        self.router.add(provider)
        with open(self.router.config_path, encoding="utf-8") as file:
            persisted = json.load(file)
        serialized = json.dumps(persisted)
        self.assertNotIn(provider.api_key, serialized)
        persisted_provider = next(item for item in persisted["providers"] if item["name"] == provider.name)
        self.assertNotIn("api_key", persisted_provider)
        self.assertTrue(persisted_provider["api_key_configured"])
        self.assertEqual(self.credentials.get("private-provider"), provider.api_key)

    def test_default_provider_environment_keys_survive_restart_without_json_storage(self) -> None:
        from unittest.mock import patch

        with patch.dict("os.environ", {"GROQ_API_KEY": "env-only-provider-key"}, clear=True):
            first = AIRouter(
                config_path=self.router.config_path,
                override_path=self.router.override_path,
                http_session=FakeSession(),
                credential_store=self.credentials,
            )
            second = AIRouter(
                config_path=self.router.config_path,
                override_path=self.router.override_path,
                http_session=FakeSession(),
                credential_store=self.credentials,
            )
            self.assertEqual(first.get("groq").api_key, "env-only-provider-key")
            self.assertEqual(second.get("groq").api_key, "env-only-provider-key")

    def test_explicit_keyring_set_and_remove_api_key(self) -> None:
        provider = self.provider("secure")
        provider.api_key = ""
        self.router.add(provider)
        self.router.set_api_key("secure", "stored-in-fake-keyring")
        self.assertEqual(self.router.get("secure").api_key, "stored-in-fake-keyring")
        self.router.remove_api_key("secure")
        self.assertEqual(self.router.get("secure").api_key, "")
        self.assertIsNone(self.credentials.get("secure"))

    def test_update_provider_validates_and_preserves_existing_secret(self) -> None:
        provider = self.provider("mutable")
        self.router.add(provider)
        original_secret = provider.api_key
        provider.model = "updated-model"
        self.router.update_provider(provider)
        self.assertEqual(self.router.get("mutable").model, "updated-model")
        self.assertEqual(self.router.get("mutable").api_key, original_secret)
        self.assertEqual(self.credentials.get("mutable"), original_secret)

    def test_update_provider_settings_is_atomic_and_keeps_secret(self) -> None:
        provider = self.provider("atomic")
        self.router.add(provider)
        original_secret = provider.api_key
        updated = self.router.update_provider_settings("atomic", model="new-model", enabled=False)
        self.assertEqual(updated.model, "new-model")
        self.assertFalse(updated.enabled)
        self.assertEqual(self.router.get("atomic").api_key, original_secret)
        with self.assertRaises(ValueError):
            self.router.update_provider_settings("atomic", base_url="http://remote.example/v1")
        self.assertEqual(self.router.get("atomic").base_url, "https://atomic.example/v1")
        self.assertTrue(self.router.update_provider_settings("atomic", enabled=True).enabled)

    def test_update_provider_refuses_unknown_provider_and_invalid_url(self) -> None:
        with self.assertRaises(ValueError):
            self.router.update_provider(self.provider("missing"))
        provider = self.provider("mutable")
        self.router.add(provider)
        provider.base_url = "http://remote.example/v1"
        with self.assertRaises(ValueError):
            self.router.update_provider(provider)



if __name__ == "__main__":
    unittest.main()
