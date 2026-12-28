"""Explicitly opt-in local media adapters."""

from __future__ import annotations

import io
import math
import re

from .toolkit import MAX_FILE_BYTES, AdapterError, _image_module, _open_bounded_image

_ALLOWED_ATTACHMENT_MIME = {
    "photo": {"image/jpeg", "image/png", "image/webp"},
    "video": {"video/mp4", "video/webm"},
    "document": {
        "application/pdf", "application/json", "application/zip", "text/plain", "text/csv",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "text/markdown",
    },
    "audio": {"audio/mpeg", "audio/ogg", "audio/wav", "audio/mp4", "audio/flac", "audio/webm"},
    "voice": {"audio/ogg", "audio/opus", "audio/webm"},
    "animation": {"image/gif", "video/mp4"},
    "sticker": {"image/webp", "video/webm"},
}


def validate_attachment_ref(value: dict) -> dict:
    """Validate a private artifact reference; raw Telegram file IDs are never accepted."""
    if not isinstance(value, dict):
        raise AdapterError("Attachment reference must be an object")
    allowed_fields = {
        "contract_version", "artifact_ref", "media_kind", "content_type",
        "size_bytes", "sha256", "owner_user_id", "chat_id", "file_name",
        "width", "height", "duration_seconds",
    }
    if set(value) - allowed_fields:
        raise AdapterError("Attachment reference contains unsupported fields")
    required = {
        "contract_version", "artifact_ref", "media_kind", "content_type",
        "size_bytes", "sha256", "owner_user_id", "chat_id",
    }
    if not required.issubset(value):
        raise AdapterError("Attachment reference is missing required fields")
    if value["contract_version"] != "media-attachment-ref.v1":
        raise AdapterError("Unsupported media attachment contract version")
    artifact_ref = value["artifact_ref"]
    if not isinstance(artifact_ref, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", artifact_ref):
        raise AdapterError("Artifact reference must be an opaque private identifier")
    kind = value["media_kind"]
    content_type = value["content_type"]
    if not isinstance(kind, str) or kind not in _ALLOWED_ATTACHMENT_MIME:
        raise AdapterError("Unsupported media kind")
    if not isinstance(content_type, str) or content_type.lower() not in _ALLOWED_ATTACHMENT_MIME[kind]:
        raise AdapterError("Media kind and content type are incompatible")
    size = value["size_bytes"]
    if isinstance(size, bool) or not isinstance(size, int) or not 1 <= size <= 20 * 1024 * 1024:
        raise AdapterError("Attachment size must be between 1 byte and 20 MiB")
    digest = value["sha256"]
    if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise AdapterError("Attachment SHA-256 digest is invalid")
    for field in ("owner_user_id", "chat_id"):
        if isinstance(value[field], bool) or not isinstance(value[field], int) or value[field] <= 0:
            raise AdapterError(f"{field} must be a positive integer")
    filename = value.get("file_name")
    if filename is not None and (
        not isinstance(filename, str) or not filename or len(filename) > 255
        or "/" in filename or "\\\\" in filename or filename in {".", ".."}
    ):
        raise AdapterError("Attachment filename must be a plain name")
    width, height = value.get("width"), value.get("height")
    if (width is None) != (height is None):
        raise AdapterError("Image width and height must be provided together")
    if width is not None:
        if any(isinstance(item, bool) or not isinstance(item, int) or not 1 <= item <= 8192 for item in (width, height)):
            raise AdapterError("Attachment dimensions are invalid")
        if width * height > 25_000_000:
            raise AdapterError("Attachment dimensions exceed the 25-megapixel limit")
    duration = value.get("duration_seconds")
    if duration is not None and (
        isinstance(duration, bool) or not isinstance(duration, (int, float))
        or not math.isfinite(float(duration)) or not 0 <= duration <= 1800
    ):
        raise AdapterError("Attachment duration is invalid")
    return {key: value[key] for key in value}


def image_to_sticker_webp(data: bytes, *, max_dimension: int = 512, quality: int = 90) -> bytes:
    """Convert a bounded JPEG/PNG/WEBP image into a 512px transparent WebP canvas."""
    if isinstance(max_dimension, bool) or not isinstance(max_dimension, int) or not 128 <= max_dimension <= 512:
        raise AdapterError("Sticker dimension must be between 128 and 512")
    if isinstance(quality, bool) or not isinstance(quality, int) or not 50 <= quality <= 100:
        raise AdapterError("WebP quality must be between 50 and 100")
    Image, _ = _image_module()
    image = _open_bounded_image(data).convert("RGBA")
    image.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (max_dimension, max_dimension), (0, 0, 0, 0))
    canvas.alpha_composite(image, ((max_dimension - image.width) // 2, (max_dimension - image.height) // 2))
    clean = Image.frombytes("RGBA", canvas.size, canvas.tobytes())
    output = io.BytesIO()
    clean.save(output, format="WEBP", quality=quality, method=6)
    return output.getvalue()


def ocr_image(data: bytes, *, language: str = "eng", timeout_seconds: int = 12) -> str:
    """Run local Tesseract OCR; user content is not uploaded to a remote service."""
    if not isinstance(language, str) or not re.fullmatch(r"[a-z]{3}(?:\+[a-z]{3}){0,3}", language):
        raise AdapterError("OCR language must be a supported three-letter language code")
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, int) or not 1 <= timeout_seconds <= 30:
        raise AdapterError("OCR timeout must be between 1 and 30 seconds")
    image = _open_bounded_image(data)
    try:
        import pytesseract
        result = pytesseract.image_to_string(image, lang=language, timeout=timeout_seconds)
    except ImportError:
        raise AdapterError("Install pytesseract and the Tesseract OCR engine") from None
    except Exception as error:  # noqa: BLE001 - optional local/provider backends expose different exceptions
        # Keep local paths and process details out of user-visible error messages.
        raise AdapterError(f"Local OCR failed ({type(error).__name__})") from None
    if not isinstance(result, str):
        raise AdapterError("OCR engine returned an invalid result")
    return result[:100_000]


def transcribe_audio(
    data: bytes,
    *,
    filename: str,
    client,
    language: str = "fa",
    prompt: str | None = None,
    model: str = "whisper-large-v3",
) -> str:
    """Transcribe bounded audio with an explicitly supplied Groq-compatible client.

    The caller owns provider credentials and must only call this after obtaining
    the user's consent to send the recording to that external provider.
    """
    allowed_extensions = {".ogg", ".mp3", ".wav", ".m4a", ".webm", ".flac", ".mp4"}
    if not isinstance(data, bytes) or not data or len(data) > 20 * 1024 * 1024:
        raise AdapterError("Audio must be non-empty bytes no larger than 20 MiB")
    if not isinstance(filename, str) or len(filename) > 120 or "/" in filename or "\\" in filename:
        raise AdapterError("Provide a plain audio file name")
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if f".{extension}" not in allowed_extensions:
        raise AdapterError("Unsupported audio format")
    if not isinstance(language, str) or not re.fullmatch(r"[a-z]{2,3}", language):
        raise AdapterError("Language must be a two- or three-letter code")
    if not isinstance(prompt, (str, type(None))) or (prompt is not None and len(prompt) > 1000):
        raise AdapterError("Transcription prompt is invalid or too long")
    if not isinstance(model, str) or model not in {"whisper-large-v3", "whisper-large-v3-turbo"}:
        raise AdapterError("Unsupported transcription model")
    if client is None or not hasattr(getattr(getattr(client, "audio", None), "transcriptions", None), "create"):
        raise AdapterError("An explicit compatible transcription client is required")
    try:
        response = client.audio.transcriptions.create(
            file=(filename, data), model=model, language=language, prompt=prompt,
        )
        result = response.text
    except Exception as error:  # noqa: BLE001 - optional external SDK errors differ by provider
        raise AdapterError(f"Audio transcription failed ({type(error).__name__})") from None
    if not isinstance(result, str):
        raise AdapterError("Transcription provider returned an invalid response")
    return result[:100_000]


def synthesize_speech_gtts(
    text: str,
    *,
    language: str = "fa",
    slow: bool = False,
    tts_factory=None,
) -> bytes:
    """Synthesize speech through gTTS; text is sent to Google's external service."""
    if not isinstance(text, str) or not text.strip() or len(text) > 5_000:
        raise AdapterError("Speech text must contain 1-5000 characters")
    if not isinstance(language, str) or not re.fullmatch(r"[a-z]{2,3}", language):
        raise AdapterError("Language must be a two- or three-letter code")
    if not isinstance(slow, bool):
        raise AdapterError("slow must be a boolean")
    if tts_factory is None:
        try:
            from gtts import gTTS
        except ImportError:
            raise AdapterError("Install gTTS to enable online speech synthesis") from None
        tts_factory = gTTS
    try:
        output = io.BytesIO()
        engine = tts_factory(text=text, lang=language, slow=slow)
        engine.write_to_fp(output)
        value = output.getvalue()
    except Exception as error:  # noqa: BLE001 - gTTS backend errors vary by release
        raise AdapterError(f"Speech synthesis failed ({type(error).__name__})") from None
    if not value or len(value) > MAX_FILE_BYTES:
        raise AdapterError("Speech synthesis returned empty or oversized audio")
    return value
