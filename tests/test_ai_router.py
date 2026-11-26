from __future__ import annotations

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


class AIRouterBaselineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.session = FakeSession()
        self.router = AIRouter(
            config_path=str(root / "ai_providers.json"),
            override_path=str(root / "ai_overrides.json"),
            http_session=self.session,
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
        )

        self.assertTrue(clone.import_config(exported))
        self.assertEqual(clone.get("configured").model, "test-model")
        self.assertEqual(clone.get_override(777), "configured")


if __name__ == "__main__":
    unittest.main()
