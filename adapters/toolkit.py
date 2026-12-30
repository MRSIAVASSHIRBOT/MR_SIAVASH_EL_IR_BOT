"""Deterministic local adapters shared with the canonical EL_AI runtime.

No Telegram client, scheduler, network scanner, subprocess execution, or
ambient filesystem access is provided. Callers pass bounded text or bytes.
"""

from __future__ import annotations

import ast
import base64
import binascii
import difflib
import hashlib
import io
import ipaddress
import json
import math
import operator
import re
import secrets
import string
import uuid
import zipfile
from xml.etree import ElementTree

MAX_TEXT_CHARS = 100_000
MAX_BASE64_INPUT_CHARS = 1_400_000
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_DOCX_UNCOMPRESSED_BYTES = 24 * 1024 * 1024
MAX_DOCX_ENTRIES = 2_000
MAX_PDF_PAGES = 100
MAX_EXTRACTED_CHARS = 200_000
MAX_IMAGE_PIXELS = 25_000_000
MAX_CALC_NODES = 64
MAX_CALC_ABS_RESULT = 1e100


class AdapterError(ValueError):
    """An invalid or unsupported adapter request."""


def _bounded_text(value: str, *, name: str = "text") -> str:
    if not isinstance(value, str):
        raise AdapterError(f"{name} must be a string")
    if len(value) > MAX_TEXT_CHARS:
        raise AdapterError(f"{name} exceeds {MAX_TEXT_CHARS} characters")
    return value


def text_statistics(text: str) -> dict[str, int | float]:
    text = _bounded_text(text)
    words = re.findall(r"\w+", text, flags=re.UNICODE)
    sentences = [part for part in re.split(r"[.!?؟…]+", text) if part.strip()]
    return {
        "characters": len(text),
        "characters_without_spaces": sum(not char.isspace() for char in text),
        "words": len(words),
        "unique_words": len({word.casefold() for word in words}),
        "sentences": len(sentences),
        "average_words_per_sentence": round(len(words) / len(sentences), 2) if sentences else 0.0,
    }


def base64_encode(text: str) -> str:
    return base64.b64encode(_bounded_text(text).encode("utf-8")).decode("ascii")


def base64_decode(encoded: str) -> str:
    if not isinstance(encoded, str) or len(encoded) > MAX_BASE64_INPUT_CHARS:
        raise AdapterError("Base64 input is invalid or too large")
    try:
        raw = base64.b64decode(encoded.encode("ascii"), validate=True)
        if len(raw) > MAX_FILE_BYTES:
            raise AdapterError("Decoded content exceeds the 10 MiB limit")
        return raw.decode("utf-8")
    except (UnicodeEncodeError, binascii.Error, UnicodeDecodeError):
        raise AdapterError("Input is not valid UTF-8 Base64") from None


def hash_text(text: str, algorithm: str = "sha256") -> str:
    text = _bounded_text(text)
    allowed = {"sha256", "sha384", "sha512", "sha3_256", "blake2b"}
    if not isinstance(algorithm, str) or algorithm not in allowed:
        raise AdapterError("Unsupported hash algorithm")
    return hashlib.new(algorithm, text.encode("utf-8")).hexdigest()


def format_json(text: str, *, compact: bool = False) -> str:
    try:
        value = json.loads(_bounded_text(text))
    except json.JSONDecodeError as error:
        raise AdapterError(f"Invalid JSON at line {error.lineno}, column {error.colno}") from None
    return json.dumps(value, ensure_ascii=False, separators=(",", ":") if compact else None,
                      indent=None if compact else 2)


def unified_diff(before: str, after: str, *, fromfile: str = "before", tofile: str = "after") -> str:
    before = _bounded_text(before, name="before")
    after = _bounded_text(after, name="after")
    if not isinstance(fromfile, str) or not isinstance(tofile, str) or len(fromfile) > 120 or len(tofile) > 120:
        raise AdapterError("Diff labels must be strings of at most 120 characters")
    return "".join(difflib.unified_diff(
        before.splitlines(keepends=True), after.splitlines(keepends=True),
        fromfile=fromfile, tofile=tofile,
    ))


_BINARY_OPERATORS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod, ast.Pow: operator.pow,
}
_UNARY_OPERATORS = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def _eval_calculation(node: ast.AST) -> int | float:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        value = node.value
    elif isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPERATORS:
        value = _UNARY_OPERATORS[type(node.op)](_eval_calculation(node.operand))
    elif isinstance(node, ast.BinOp) and type(node.op) in _BINARY_OPERATORS:
        left, right = _eval_calculation(node.left), _eval_calculation(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 10:
            raise AdapterError("Exponent magnitude is limited to 10")
        value = _BINARY_OPERATORS[type(node.op)](left, right)
    else:
        raise AdapterError("Only numeric arithmetic is supported")
    if not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise AdapterError("Calculation result is not finite")
    if abs(value) > MAX_CALC_ABS_RESULT:
        raise AdapterError("Calculation result is too large")
    return value


def safe_calculate(expression: str) -> int | float:
    if not isinstance(expression, str) or not expression.strip() or len(expression) > 256:
        raise AdapterError("Expression is empty or too long")
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError:
        raise AdapterError("Invalid arithmetic expression") from None
    if sum(1 for _ in ast.walk(tree)) > MAX_CALC_NODES:
        raise AdapterError("Expression is too complex")
    try:
        return _eval_calculation(tree.body)
    except (ArithmeticError, OverflowError, TypeError):
        raise AdapterError("Calculation failed") from None


_LENGTH_TO_METERS = {
    "mm": 0.001, "cm": 0.01, "m": 1.0, "km": 1000.0,
    "in": 0.0254, "ft": 0.3048, "mi": 1609.344,
}
_MASS_TO_KG = {
    "mg": 0.000001, "g": 0.001, "kg": 1.0,
    "oz": 0.028349523125, "lb": 0.45359237,
}


def convert_units(value: float, source: str, target: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise AdapterError("Value must be a finite number")
    if not isinstance(source, str) or not isinstance(target, str):
        raise AdapterError("Source and target units must be strings")
    source, target = source.strip().lower(), target.strip().lower()
    if source in _LENGTH_TO_METERS and target in _LENGTH_TO_METERS:
        result = float(value) * _LENGTH_TO_METERS[source] / _LENGTH_TO_METERS[target]
    elif source in _MASS_TO_KG and target in _MASS_TO_KG:
        result = float(value) * _MASS_TO_KG[source] / _MASS_TO_KG[target]
    elif source in {"c", "f", "k"} and target in {"c", "f", "k"}:
        celsius = {"c": float(value), "f": (float(value) - 32) * 5 / 9,
                   "k": float(value) - 273.15}[source]
        if source == "k" and value < 0:
            raise AdapterError("Kelvin cannot be negative")
        result = {"c": celsius, "f": celsius * 9 / 5 + 32, "k": celsius + 273.15}[target]
    else:
        raise AdapterError("Unsupported or incompatible units")
    if not math.isfinite(result):
        raise AdapterError("Converted value is not finite")
    if target == "k" and result < 0:
        raise AdapterError("Temperature cannot be below absolute zero")
    return round(result, 10)


def create_uuid() -> str:
    return str(uuid.uuid4())


def generate_password(length: int = 20) -> str:
    if isinstance(length, bool) or not isinstance(length, int) or not 12 <= length <= 64:
        raise AdapterError("Password length must be between 12 and 64")
    alphabet = string.ascii_letters + string.digits + "!@#$%^&*()-_=+"
    chars = [
        secrets.choice(string.ascii_lowercase), secrets.choice(string.ascii_uppercase),
        secrets.choice(string.digits), secrets.choice("!@#$%^&*()-_=+"),
    ]
    chars.extend(secrets.choice(alphabet) for _ in range(length - len(chars)))
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def generate_qr_png(data: str, *, box_size: int = 8, border: int = 4) -> bytes:
    data = _bounded_text(data, name="QR data")
    if not data or len(data) > 2048:
        raise AdapterError("QR data must contain 1–2048 characters")
    if not 2 <= box_size <= 12 or not 2 <= border <= 8:
        raise AdapterError("QR rendering dimensions are outside the allowed range")
    try:
        import qrcode
        from qrcode.constants import ERROR_CORRECT_M
    except ImportError:
        raise AdapterError("Install the qrcode[pil] dependency to generate QR images") from None
    qr = qrcode.QRCode(version=None, error_correction=ERROR_CORRECT_M, box_size=box_size, border=border)
    qr.add_data(data)
    try:
        qr.make(fit=True)
        image = qr.make_image(fill_color="black", back_color="white")
    except (ValueError, OverflowError):
        raise AdapterError("QR data cannot be encoded within the supported image size") from None
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def _image_module():
    try:
        from PIL import Image, UnidentifiedImageError
    except ImportError:
        raise AdapterError("Install Pillow to use image adapters") from None
    return Image, UnidentifiedImageError


def _open_bounded_image(data: bytes):
    if not isinstance(data, bytes) or not data or len(data) > MAX_FILE_BYTES:
        raise AdapterError("Image must be non-empty bytes no larger than 10 MiB")
    Image, UnidentifiedImageError = _image_module()
    try:
        image = Image.open(io.BytesIO(data))
        if image.format not in {"JPEG", "PNG", "WEBP"}:
            raise AdapterError("Only JPEG, PNG and WEBP images are supported")
        if image.width <= 0 or image.height <= 0 or image.width * image.height > MAX_IMAGE_PIXELS:
            raise AdapterError("Image dimensions exceed the 25-megapixel limit")
        image.load()
        return image
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise AdapterError("Image is malformed or cannot be decoded safely") from None


def image_info(data: bytes) -> dict[str, int | str]:
    image = _open_bounded_image(data)
    return {"format": str(image.format), "width": int(image.width), "height": int(image.height),
            "mode": str(image.mode), "bytes": len(data)}


def resize_image(data: bytes, *, max_width: int, max_height: int, output_format: str = "PNG") -> bytes:
    if any(isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 4096 for v in (max_width, max_height)):
        raise AdapterError("Target dimensions must be integers between 1 and 4096")
    if not isinstance(output_format, str):
        raise AdapterError("Output format must be JPEG, PNG or WEBP")
    output_format = output_format.upper()
    if output_format not in {"JPEG", "PNG", "WEBP"}:
        raise AdapterError("Output format must be JPEG, PNG or WEBP")
    Image, _ = _image_module()
    image = _open_bounded_image(data)
    image.thumbnail((max_width, max_height))
    pixels = image.convert("RGBA" if "A" in image.getbands() else "RGB")
    clean = Image.frombytes(pixels.mode, pixels.size, pixels.tobytes())
    if output_format == "JPEG" and clean.mode != "RGB":
        background = Image.new("RGB", clean.size, "white")
        background.paste(clean, mask=clean.getchannel("A"))
        clean = background
    output = io.BytesIO()
    clean.save(output, format=output_format, optimize=True)
    return output.getvalue()


def extract_pdf_text(data: bytes, *, max_pages: int = MAX_PDF_PAGES) -> str:
    if not isinstance(data, bytes) or not data or len(data) > MAX_FILE_BYTES:
        raise AdapterError("PDF must be non-empty bytes no larger than 10 MiB")
    if isinstance(max_pages, bool) or not isinstance(max_pages, int) or not 1 <= max_pages <= MAX_PDF_PAGES:
        raise AdapterError(f"max_pages must be between 1 and {MAX_PDF_PAGES}")
    if not data.startswith(b"%PDF-"):
        raise AdapterError("Input does not have a PDF signature")
    try:
        from pypdf import PdfReader
    except ImportError:
        raise AdapterError("Install pypdf to extract PDF text") from None
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise AdapterError("Encrypted PDFs are not processed")
        if len(reader.pages) > max_pages:
            raise AdapterError(f"PDF page count exceeds the {max_pages}-page limit")
        parts, total = [], 0
        for page in reader.pages:
            page_text = page.extract_text() or ""
            remaining = MAX_EXTRACTED_CHARS - total
            if remaining <= 0:
                break
            parts.append(page_text[:remaining])
            total += min(len(page_text), remaining)
        return "\n".join(parts)
    except AdapterError:
        raise
    except Exception:  # noqa: BLE001 - pypdf parser exceptions vary across supported releases
        raise AdapterError("PDF is malformed or text extraction failed") from None


def extract_docx_text(data: bytes) -> str:
    if not isinstance(data, bytes) or not data or len(data) > MAX_FILE_BYTES:
        raise AdapterError("DOCX must be non-empty bytes no larger than 10 MiB")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_DOCX_ENTRIES:
                raise AdapterError("DOCX archive contains too many entries")
            if sum(item.file_size for item in entries) > MAX_DOCX_UNCOMPRESSED_BYTES:
                raise AdapterError("DOCX expands beyond the 24 MiB safety limit")
            document = archive.read("word/document.xml")
        if len(document) > MAX_EXTRACTED_CHARS * 4:
            raise AdapterError("DOCX document XML is too large")
        root = ElementTree.fromstring(document)
        paragraphs = []
        for paragraph in root.iter():
            if paragraph.tag.endswith("}p"):
                value = "".join(child.text or "" for child in paragraph.iter() if child.tag.endswith("}t"))
                if value:
                    paragraphs.append(value)
        return "\n".join(paragraphs)[:MAX_EXTRACTED_CHARS]
    except AdapterError:
        raise
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError, OSError, RuntimeError):
        raise AdapterError("DOCX is malformed or missing its document body") from None


def validate_authorized_domain(target: str, allowed_domains: list[str] | tuple[str, ...]) -> str:
    """Normalize a hostname only if it matches an owner-maintained allowlist.

    This policy helper makes no DNS lookup, scan, or network request.
    """
    if not isinstance(allowed_domains, (list, tuple)):
        raise AdapterError("An explicit list of authorized domains is required")
    if not isinstance(target, str) or not target or len(target) > 253:
        raise AdapterError("Target host is invalid")
    candidate = target.strip().rstrip(".").lower()
    if any(char in candidate for char in "/\\@:#?%\x00") or ".." in candidate:
        raise AdapterError("Provide a hostname only, without URL, port, or credentials")
    try:
        ipaddress.ip_address(candidate)
    except ValueError:
        pass
    else:
        raise AdapterError("IP literals are not accepted by the domain allowlist")
    try:
        candidate = candidate.encode("idna").decode("ascii")
    except UnicodeError:
        raise AdapterError("Target hostname is invalid") from None
    labels = candidate.split(".")
    if len(labels) < 2 or any(
        not label or len(label) > 63 or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label)
        for label in labels
    ):
        raise AdapterError("Target hostname is invalid")
    normalized_allowlist = []
    for item in allowed_domains:
        if not isinstance(item, str):
            continue
        domain = item.strip().rstrip(".").lower()
        if not domain or any(char in domain for char in "/\\@:#?%\x00"):
            continue
        try:
            ipaddress.ip_address(domain)
        except ValueError:
            pass
        else:
            continue
        try:
            ascii_domain = domain.encode("idna").decode("ascii")
            domain_labels = ascii_domain.split(".")
            if len(domain_labels) >= 2 and all(
                label and len(label) <= 63 and re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label)
                for label in domain_labels
            ):
                normalized_allowlist.append(ascii_domain)
        except UnicodeError:
            continue
    if not any(candidate == domain or candidate.endswith("." + domain) for domain in normalized_allowlist):
        raise AdapterError("Target is outside the configured authorized-domain allowlist")
    return candidate
