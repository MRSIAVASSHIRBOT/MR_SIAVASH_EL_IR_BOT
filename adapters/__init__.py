"""Reusable, side-effect-limited capability adapters for EL_AI."""

from .content import (
    extract_text_file,
    html_to_text,
    inspect_zip_archive,
    read_zip_member,
)
from .credentials import ProviderCredentialStore
from .media import (
    image_to_sticker_webp,
    ocr_image,
    synthesize_speech_gtts,
    transcribe_audio,
    validate_attachment_ref,
)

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
    "base64_decode",
    "base64_encode",
    "convert_units",
    "create_uuid",
    "extract_docx_text",
    "extract_pdf_text",
    "extract_text_file",
    "format_json",
    "generate_password",
    "generate_qr_png",
    "hash_text",
    "html_to_text",
    "image_info",
    "image_to_sticker_webp",
    "inspect_zip_archive",
    "ocr_image",
    "read_zip_member",
    "resize_image",
    "safe_calculate",
    "synthesize_speech_gtts",
    "text_statistics",
    "transcribe_audio",
    "unified_diff",
    "validate_attachment_ref",
    "validate_authorized_domain",
]
