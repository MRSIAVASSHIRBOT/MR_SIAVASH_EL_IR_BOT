"""Explicitly opt-in local media adapters."""

from __future__ import annotations

import io
import re

from .toolkit import AdapterError, MAX_FILE_BYTES, _image_module, _open_bounded_image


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
    except Exception as error:
        raise AdapterError(f"Speech synthesis failed ({type(error).__name__})") from None
    if not value or len(value) > MAX_FILE_BYTES:
        raise AdapterError("Speech synthesis returned empty or oversized audio")
    return value
