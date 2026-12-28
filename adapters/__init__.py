"""Reusable, side-effect-limited capability adapters for EL_AI."""

from .toolkit import (
    AdapterError, base64_decode, base64_encode, convert_units, create_uuid,
    extract_docx_text, extract_pdf_text, format_json, generate_password,
    generate_qr_png, hash_text, image_info, resize_image, safe_calculate,
    text_statistics, unified_diff, validate_authorized_domain,
)

__all__ = [
    "AdapterError", "base64_decode", "base64_encode", "convert_units",
    "create_uuid", "extract_docx_text", "extract_pdf_text", "format_json",
    "generate_password", "generate_qr_png", "hash_text", "image_info",
    "resize_image", "safe_calculate", "text_statistics", "unified_diff",
    "validate_authorized_domain",
]
