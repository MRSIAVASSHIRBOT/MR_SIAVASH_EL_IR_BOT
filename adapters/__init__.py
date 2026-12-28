"""Reusable, side-effect-limited capability adapters for EL_AI."""

from .credentials import ProviderCredentialStore
from .content import extract_text_file, html_to_text, inspect_zip_archive, read_zip_member
from .media import image_to_sticker_webp, ocr_image, synthesize_speech_gtts, transcribe_audio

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

__all__ = [
    "AdapterError",
    "ProviderCredentialStore",
    "extract_text_file",
    "html_to_text",
    "inspect_zip_archive",
    "read_zip_member",
    "image_to_sticker_webp",
    "ocr_image",
    "synthesize_speech_gtts",
    "transcribe_audio",
    "base64_decode",
    "base64_encode",
    "convert_units",
    "create_uuid",
    "extract_docx_text",
    "extract_pdf_text",
    "format_json",
    "generate_password",
    "generate_qr_png",
    "hash_text",
    "image_info",
    "resize_image",
    "safe_calculate",
    "text_statistics",
    "unified_diff",
    "validate_authorized_domain",
]
