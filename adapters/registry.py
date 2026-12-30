"""Explicit capability registry for the canonical EL_AI adapter consumer."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .artifact_store import EncryptedArtifactStore
from .content import (
    extract_text_file,
    extract_xlsx_text,
    inspect_zip_archive,
    read_zip_member,
)
from .media import (
    image_to_sticker_webp,
    ocr_image,
    synthesize_speech_gtts,
    transcribe_audio,
    validate_attachment_ref,
)
from .telegram_business import normalize_business_connection, normalize_business_message
from .toolkit import (
    AdapterError,
    base64_decode,
    base64_encode,
    convert_units,
    create_uuid,
    extract_docx_text,
    extract_pdf_text,
    format_json,
    generate_password,
    generate_qr_png,
    hash_text,
    image_info,
    resize_image,
    safe_calculate,
    text_statistics,
    unified_diff,
    validate_authorized_domain,
)


@dataclass(frozen=True)
class Capability:
    capability_id: str
    description: str
    required_scopes: frozenset[str]
    handler: Callable[..., Any]
    data_transfer: bool = False


def _extract_document(filename: str, data: bytes, *, max_pages: int = 100) -> str:
    if not isinstance(filename, str):
        raise AdapterError("Filename must be a string")
    suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if suffix == "pdf":
        return extract_pdf_text(data, max_pages=max_pages)
    if suffix == "docx":
        return extract_docx_text(data)
    if suffix == "xlsx":
        return extract_xlsx_text(data)
    return extract_text_file(filename, data)


def _require_client(client: Any, label: str) -> Any:
    if client is None:
        raise AdapterError(f"{label} client is not configured")
    return client


def _validate_argument_budget(arguments: dict[str, Any]) -> None:
    """Bound generic payload shape/size before capability-specific parsing."""
    if len(arguments) > 64:
        raise AdapterError("Capability arguments exceed the 64-key limit")

    pending: list[tuple[Any, int]] = [(value, 1) for value in arguments.values()]
    visited = 0
    text_bytes = 0
    binary_bytes = 0
    while pending:
        value, depth = pending.pop()
        visited += 1
        if visited > 10_000:
            raise AdapterError("Capability arguments exceed the item-count limit")
        if depth > 16:
            raise AdapterError("Capability arguments exceed the nesting limit")
        if isinstance(value, str):
            text_bytes += len(value.encode("utf-8"))
            if text_bytes > 1_048_576:
                raise AdapterError("Capability text arguments exceed the 1 MiB limit")
        elif isinstance(value, (bytes, bytearray, memoryview)):
            binary_bytes += len(value)
            if binary_bytes > 20 * 1024 * 1024:
                raise AdapterError("Capability binary arguments exceed the 20 MiB limit")
        elif isinstance(value, dict):
            if len(value) > 64:
                raise AdapterError("Nested capability object exceeds the 64-key limit")
            pending.extend((key, depth + 1) for key in value)
            pending.extend((item, depth + 1) for item in value.values())
        elif isinstance(value, (list, tuple, set, frozenset)):
            pending.extend((item, depth + 1) for item in value)


class CapabilityRegistry:
    """Named, bounded adapter entry points with caller-supplied scope checks.

    The registry does not authenticate users or invent consent. EL_AI must pass
    trusted scopes derived from its authenticated request context. External data
    transfers additionally require a separate explicit consent flag.
    """

    def __init__(
        self,
        *,
        transcription_client: Any = None,
        tts_factory: Any = None,
        ai_router: Any = None,
        artifact_store: EncryptedArtifactStore | None = None,
    ) -> None:
        self._transcription_client = transcription_client
        self._tts_factory = tts_factory
        self._ai_router = ai_router
        self._artifact_store = artifact_store
        self._capabilities: dict[str, Capability] = {}
        self._register_builtins()

    def _register(self, capability: Capability) -> None:
        if capability.capability_id in self._capabilities:
            raise ValueError(f"duplicate capability: {capability.capability_id}")
        self._capabilities[capability.capability_id] = capability

    def _register_builtins(self) -> None:
        local = (
            Capability("text.statistics", "Unicode-aware text statistics", frozenset({"text:process"}), text_statistics),
            Capability("text.base64.encode", "Encode UTF-8 text as Base64", frozenset({"text:process"}), base64_encode),
            Capability("text.base64.decode", "Decode UTF-8 Base64", frozenset({"text:process"}), base64_decode),
            Capability("text.hash", "Hash text using a supported digest", frozenset({"text:process"}), hash_text),
            Capability("text.json.format", "Validate and format JSON", frozenset({"text:process"}), format_json),
            Capability("text.diff", "Create a unified text diff", frozenset({"text:process"}), unified_diff),
            Capability("math.calculate", "Evaluate bounded arithmetic", frozenset({"math:calculate"}), safe_calculate),
            Capability("units.convert", "Convert length, mass or temperature units", frozenset({"math:convert"}), convert_units),
            Capability("identity.uuid", "Create a random UUID", frozenset({"identity:create"}), create_uuid),
            Capability("security.password.generate", "Generate a random password", frozenset({"security:generate"}), generate_password),
            Capability("qr.generate", "Generate a QR PNG image", frozenset({"media:create"}), generate_qr_png),
            Capability("image.info", "Read bounded image dimensions and format", frozenset({"media:read"}), image_info),
            Capability("image.resize", "Resize and re-encode JPEG, PNG or WebP", frozenset({"media:transform"}), resize_image),
            Capability("image.sticker.webp", "Create a transparent WebP sticker canvas", frozenset({"media:transform"}), image_to_sticker_webp),
            Capability("image.ocr.local", "Extract text using local Tesseract OCR", frozenset({"media:read"}), ocr_image),
            Capability("document.extract_text", "Extract bounded PDF, DOCX or text-family content", frozenset({"documents:read"}), _extract_document),
            Capability("archive.zip.inspect", "Inspect bounded ZIP metadata without extraction", frozenset({"archives:read"}), inspect_zip_archive),
            Capability("archive.zip.read_member", "Read one bounded ZIP member into memory", frozenset({"archives:read"}), read_zip_member),
            Capability("network.domain.validate", "Validate a hostname against an owner-managed allowlist", frozenset({"network:validate"}), validate_authorized_domain),
            Capability("media.attachment.validate", "Validate a private artifact-reference envelope", frozenset({"media:read"}), validate_attachment_ref),
            Capability("telegram.business.connection.normalize", "Normalize an owner-authorized Business connection", frozenset({"telegram.business:read"}), normalize_business_connection),
            Capability("telegram.business.message.normalize", "Normalize an allowlisted private Business message", frozenset({"telegram.business:read"}), normalize_business_message),
        )
        for item in local:
            self._register(item)

        self._register(Capability(
            "audio.transcribe",
            "Transcribe audio through the configured external provider",
            frozenset({"audio:transcribe", "external:audio"}),
            self._transcribe,
            data_transfer=True,
        ))
        self._register(Capability(
            "speech.synthesize",
            "Synthesize speech through the external gTTS service",
            frozenset({"speech:synthesize", "external:text"}),
            self._synthesize,
            data_transfer=True,
        ))
        if self._artifact_store is not None:
            self._register(Capability(
                "media.artifact.create",
                "Encrypt and store a private owner/chat-scoped artifact",
                frozenset({"media:write"}),
                self._create_artifact,
            ))
            self._register(Capability(
                "media.artifact.read",
                "Read a private artifact only within its owner/chat scope",
                frozenset({"media:read"}),
                self._read_artifact,
            ))
            self._register(Capability(
                "media.artifact.delete",
                "Delete a private artifact within its owner/chat scope",
                frozenset({"media:delete"}),
                self._delete_artifact,
            ))
        if self._ai_router is not None:
            self._register(Capability(
                "ai.chat.complete",
                "Generate a response using the configured AI provider chain",
                frozenset({"ai:invoke", "external:ai"}),
                self._complete_ai,
                data_transfer=True,
            ))

    def _transcribe(self, **arguments: Any) -> str:
        client = _require_client(self._transcription_client, "Transcription")
        return transcribe_audio(client=client, **arguments)

    def _synthesize(self, **arguments: Any) -> bytes:
        return synthesize_speech_gtts(tts_factory=self._tts_factory, **arguments)

    def _complete_ai(self, **arguments: Any) -> tuple[str | None, str | None]:
        return self._ai_router.ask(**arguments)

    def _create_artifact(self, **arguments: Any) -> dict[str, Any]:
        return self._artifact_store.create(**arguments)

    def _read_artifact(self, **arguments: Any):
        return self._artifact_store.get(**arguments)

    def _delete_artifact(self, **arguments: Any) -> bool:
        return self._artifact_store.delete(**arguments)

    def describe(self) -> list[dict[str, Any]]:
        return [
            {
                "capability_id": item.capability_id,
                "description": item.description,
                "required_scopes": sorted(item.required_scopes),
                "data_transfer": item.data_transfer,
            }
            for item in sorted(self._capabilities.values(), key=lambda entry: entry.capability_id)
        ]

    def invoke(
        self,
        capability_id: str,
        arguments: dict[str, Any],
        *,
        granted_scopes: set[str] | frozenset[str],
        consented_to_data_transfer: bool = False,
        owner_user_id: int | None = None,
        chat_id: int | None = None,
    ) -> Any:
        capability = self._capabilities.get(capability_id)
        if capability is None:
            raise AdapterError("Unknown capability")
        if not isinstance(arguments, dict):
            raise AdapterError("Capability arguments must be an object")
        _validate_argument_budget(arguments)
        if not isinstance(granted_scopes, (set, frozenset)) or not all(isinstance(scope, str) for scope in granted_scopes):
            raise AdapterError("Granted scopes must be an explicit set of strings")
        missing = capability.required_scopes - granted_scopes
        if missing:
            raise AdapterError("Caller lacks the required capability scopes")
        if capability.data_transfer and consented_to_data_transfer is not True:
            raise AdapterError("Explicit consent is required before external data transfer")
        call_arguments = dict(arguments)
        if capability_id.startswith("media.artifact."):
            if "owner_user_id" in call_arguments or "chat_id" in call_arguments:
                raise AdapterError("Owner and chat scope must come from trusted runtime context")
            if (
                isinstance(owner_user_id, bool) or not isinstance(owner_user_id, int) or owner_user_id <= 0
                or isinstance(chat_id, bool) or not isinstance(chat_id, int) or chat_id <= 0
            ):
                raise AdapterError("Trusted owner and chat context are required for artifact operations")
            call_arguments["owner_user_id"] = owner_user_id
            call_arguments["chat_id"] = chat_id
        try:
            return capability.handler(**call_arguments)
        except AdapterError:
            raise
        except TypeError:
            raise AdapterError("Capability arguments do not match the defined interface") from None
