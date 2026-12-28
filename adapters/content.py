"""Safe bounded adapters for common text and archive inputs."""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from html.parser import HTMLParser
from pathlib import PurePosixPath

from .toolkit import MAX_EXTRACTED_CHARS, MAX_FILE_BYTES, MAX_TEXT_CHARS, AdapterError

MAX_ARCHIVE_ENTRIES = 500
MAX_ARCHIVE_EXPANDED_BYTES = 25 * 1024 * 1024
MAX_ARCHIVE_MEMBER_BYTES = 10 * 1024 * 1024
MAX_ARCHIVE_RATIO = 100
MAX_TABULAR_ROWS = 5_000
MAX_TABULAR_COLUMNS = 200


class _VisibleTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._hidden_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"script", "style", "svg", "noscript", "iframe", "object", "template"}:
            self._hidden_depth += 1
        elif tag.lower() in {"p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4", "section"} and not self._hidden_depth:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style", "svg", "noscript", "iframe", "object", "template"}:
            self._hidden_depth = max(0, self._hidden_depth - 1)
        elif tag.lower() in {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "section"} and not self._hidden_depth:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._hidden_depth and data.strip():
            self.parts.append(data)


def html_to_text(source: str) -> str:
    if not isinstance(source, str) or len(source) > MAX_TEXT_CHARS:
        raise AdapterError("HTML input must be a string no larger than the text limit")
    parser = _VisibleTextParser()
    try:
        parser.feed(source)
        parser.close()
    except Exception:  # noqa: BLE001 - HTMLParser implementation exceptions vary by Python version
        raise AdapterError("HTML document could not be parsed") from None
    lines = [re.sub(r"\s+", " ", part).strip() for part in parser.parts]
    return "\n".join(line for line in lines if line)[:MAX_TEXT_CHARS]


def _decode_text(data: bytes) -> str:
    if not isinstance(data, bytes) or len(data) > MAX_FILE_BYTES:
        raise AdapterError("Input must be bytes no larger than 10 MiB")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise AdapterError("Text file must use UTF-8 encoding") from None


def extract_text_file(filename: str, data: bytes) -> str:
    """Extract text from UTF-8 TXT, Markdown, HTML, JSON and CSV files."""
    if not isinstance(filename, str) or len(filename) > 255 or "/" in filename or "\\" in filename:
        raise AdapterError("Provide a plain file name, not a path")
    suffix = PurePosixPath(filename).suffix.lower()
    text = _decode_text(data)
    if suffix in {".txt", ".md", ".markdown"}:
        return text[:MAX_TEXT_CHARS]
    if suffix in {".html", ".htm"}:
        return html_to_text(text)
    if suffix == ".json":
        try:
            return json.dumps(json.loads(text), ensure_ascii=False, indent=2)[:MAX_TEXT_CHARS]
        except json.JSONDecodeError:
            raise AdapterError("JSON file is invalid") from None
    if suffix == ".csv":
        try:
            rows = list(csv.reader(io.StringIO(text), strict=True))
        except csv.Error:
            raise AdapterError("CSV file is invalid") from None
        if len(rows) > MAX_TABULAR_ROWS or any(len(row) > MAX_TABULAR_COLUMNS for row in rows):
            raise AdapterError("CSV exceeds the row or column limit")
        return "\n".join(" | ".join(cell[:1000] for cell in row) for row in rows)[:MAX_TEXT_CHARS]
    raise AdapterError("Unsupported text format")


def extract_xlsx_text(
    data: bytes,
    *,
    max_sheets: int = 20,
    max_rows: int = 5_000,
    max_columns: int = 200,
    max_cells: int = 40_000,
) -> str:
    """Extract cached cell values from a bounded XLSX workbook.

    The workbook is opened read-only and data_only; formulas/macros are never
    executed. External links are not retained, and the archive is not extracted
    to the filesystem.
    """
    if not isinstance(data, bytes) or not data or len(data) > MAX_FILE_BYTES:
        raise AdapterError("XLSX must be non-empty bytes no larger than 10 MiB")
    for value, label, maximum in (
        (max_sheets, "max_sheets", 20),
        (max_rows, "max_rows", 5_000),
        (max_columns, "max_columns", 200),
        (max_cells, "max_cells", 40_000),
    ):
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
            raise AdapterError(f"{label} must be between 1 and {maximum}")
    entries = inspect_zip_archive(data)
    names = {str(item["name"]) for item in entries}
    if "xl/vbaProject.bin" in names:
        raise AdapterError("Macro-enabled workbooks are not processed")
    if "[Content_Types].xml" not in names or not any(name.startswith("xl/worksheets/") for name in names):
        raise AdapterError("Input is not a supported XLSX workbook")
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise AdapterError("Install openpyxl to extract XLSX workbooks") from None
    workbook = None
    try:
        workbook = load_workbook(
            io.BytesIO(data),
            read_only=True,
            data_only=True,
            keep_links=False,
        )
        sheets = workbook.worksheets
        if not sheets or len(sheets) > max_sheets:
            raise AdapterError(f"Workbook must contain 1-{max_sheets} worksheets")
        output = []
        total_cells = 0
        total_chars = 0
        for sheet in sheets:
            output.append(f"[{sheet.title[:100]}]")
            for row_count, row in enumerate(sheet.iter_rows(values_only=True), start=1):
                if row_count > max_rows:
                    raise AdapterError(f"Worksheet exceeds the {max_rows}-row limit")
                if len(row) > max_columns:
                    raise AdapterError(f"Worksheet exceeds the {max_columns}-column limit")
                total_cells += len(row)
                if total_cells > max_cells:
                    raise AdapterError(f"Workbook exceeds the {max_cells}-cell limit")
                values = []
                for value in row:
                    if value is None:
                        values.append("")
                    elif hasattr(value, "isoformat"):
                        values.append(str(value.isoformat())[:2000])
                    else:
                        values.append(str(value)[:2000])
                while values and not values[-1]:
                    values.pop()
                line = " | ".join(values).rstrip()
                if line.strip():
                    output.append(line)
                    total_chars += len(line) + 1
                    if total_chars > MAX_EXTRACTED_CHARS:
                        raise AdapterError("Extracted workbook text exceeds the configured limit")
        return "\n".join(output)
    except AdapterError:
        raise
    except Exception:  # noqa: BLE001 - openpyxl parsing errors differ across versions
        raise AdapterError("XLSX is malformed or extraction failed") from None
    finally:
        if workbook is not None:
            workbook.close()


def inspect_zip_archive(data: bytes) -> list[dict[str, int | str | bool]]:
    """Inspect a ZIP archive without extracting it to disk."""
    if not isinstance(data, bytes) or not data or len(data) > MAX_FILE_BYTES:
        raise AdapterError("ZIP archive must be non-empty bytes no larger than 10 MiB")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_ARCHIVE_ENTRIES:
                raise AdapterError("ZIP archive contains too many entries")
            total = 0
            seen: set[str] = set()
            output = []
            for item in entries:
                name = item.filename
                trimmed_name = name.removesuffix("/")
                raw_parts = trimmed_name.split("/")
                path = PurePosixPath(name)
                if (
                    not trimmed_name
                    or name.startswith(("/", "\\"))
                    or "\\" in name
                    or any(part in {"", ".", ".."} for part in raw_parts)
                    or path.is_absolute()
                    or ":" in raw_parts[0]
                    or name in seen
                ):
                    raise AdapterError("ZIP archive contains an unsafe or duplicate member name")
                seen.add(name)
                if item.flag_bits & 0x1:
                    raise AdapterError("Encrypted ZIP archives are not processed")
                if item.file_size > MAX_ARCHIVE_MEMBER_BYTES:
                    raise AdapterError("ZIP member exceeds the 10 MiB limit")
                total += item.file_size
                if total > MAX_ARCHIVE_EXPANDED_BYTES:
                    raise AdapterError("ZIP archive expands beyond the 25 MiB limit")
                if item.file_size and (item.compress_size == 0 or item.file_size > max(1, item.compress_size) * MAX_ARCHIVE_RATIO):
                    raise AdapterError("ZIP member compression ratio exceeds the safety limit")
                output.append({
                    "name": name, "compressed_bytes": item.compress_size,
                    "uncompressed_bytes": item.file_size, "crc32": item.CRC,
                    "directory": item.is_dir(),
                })
            return output
    except AdapterError:
        raise
    except (zipfile.BadZipFile, OSError, RuntimeError):
        raise AdapterError("ZIP archive is malformed") from None


def read_zip_member(data: bytes, name: str) -> bytes:
    """Read one bounded ZIP member into memory; never writes a file to disk."""
    entries = inspect_zip_archive(data)
    matched = [item for item in entries if item["name"] == name and not item["directory"]]
    if len(matched) != 1:
        raise AdapterError("ZIP member does not exist or is ambiguous")
    if int(matched[0]["uncompressed_bytes"]) > MAX_ARCHIVE_MEMBER_BYTES:
        raise AdapterError("ZIP member is too large")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            with archive.open(name, "r") as source:
                payload = source.read(MAX_ARCHIVE_MEMBER_BYTES + 1)
            if len(payload) > MAX_ARCHIVE_MEMBER_BYTES:
                raise AdapterError("ZIP member exceeded the read limit")
            return payload
    except AdapterError:
        raise
    except (KeyError, OSError, RuntimeError, zipfile.BadZipFile):
        raise AdapterError("ZIP member could not be read") from None
