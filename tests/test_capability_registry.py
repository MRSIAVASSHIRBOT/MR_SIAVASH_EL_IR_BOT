from __future__ import annotations

import unittest

from adapters.registry import CapabilityRegistry
from adapters.toolkit import AdapterError


class FakeAIRouter:
    def __init__(self) -> None:
        self.calls = []

    def ask(self, **arguments):
        self.calls.append(arguments)
        return ("ready", "fake")


class CapabilityRegistryTests(unittest.TestCase):
    def test_describe_returns_sorted_metadata_without_secret_values(self) -> None:
        registry = CapabilityRegistry()
        entries = registry.describe()
        ids = [entry["capability_id"] for entry in entries]
        self.assertEqual(ids, sorted(ids))
        self.assertIn("image.ocr.local", ids)
        self.assertIn("telegram.business.message.normalize", ids)
        self.assertNotIn("ai.chat.complete", ids)

    def test_local_capability_requires_granted_scopes(self) -> None:
        registry = CapabilityRegistry()
        with self.assertRaisesRegex(AdapterError, "required capability scopes"):
            registry.invoke("math.calculate", {"expression": "2 + 2"}, granted_scopes=set())
        self.assertEqual(
            registry.invoke("math.calculate", {"expression": "2 + 2"}, granted_scopes={"math:calculate"}),
            4,
        )

    def test_external_transcription_requires_explicit_consent(self) -> None:
        class FakeResponse:
            text = "hello"
        class FakeTranscriptions:
            def create(self, **kwargs):
                return FakeResponse()
        class FakeClient:
            audio = type("Audio", (), {"transcriptions": FakeTranscriptions()})()

        registry = CapabilityRegistry(transcription_client=FakeClient())
        scopes = {"audio:transcribe", "external:audio"}
        args = {"data": b"audio", "filename": "voice.ogg", "language": "en"}
        with self.assertRaisesRegex(AdapterError, "Explicit consent"):
            registry.invoke("audio.transcribe", args, granted_scopes=scopes)
        self.assertEqual(
            registry.invoke(
                "audio.transcribe", args, granted_scopes=scopes,
                consented_to_data_transfer=True,
            ),
            "hello",
        )

    def test_external_ai_is_not_registered_without_router_and_requires_consent(self) -> None:
        router = FakeAIRouter()
        registry = CapabilityRegistry(ai_router=router)
        scopes = {"ai:invoke", "external:ai"}
        with self.assertRaisesRegex(AdapterError, "Explicit consent"):
            registry.invoke("ai.chat.complete", {"prompt": "hello"}, granted_scopes=scopes)
        self.assertEqual(
            registry.invoke(
                "ai.chat.complete", {"prompt": "hello"}, granted_scopes=scopes,
                consented_to_data_transfer=True,
            ),
            ("ready", "fake"),
        )
        self.assertEqual(router.calls, [{"prompt": "hello"}])

    def test_unknown_capability_and_untyped_arguments_are_rejected(self) -> None:
        registry = CapabilityRegistry()
        with self.assertRaisesRegex(AdapterError, "Unknown capability"):
            registry.invoke("system.execute", {}, granted_scopes=set())
        with self.assertRaisesRegex(AdapterError, "arguments must be an object"):
            registry.invoke("math.calculate", [], granted_scopes={"math:calculate"})


if __name__ == "__main__":
    unittest.main()
