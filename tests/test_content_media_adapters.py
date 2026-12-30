from __future__ import annotations

import io
import unittest
import zipfile
from unittest.mock import patch

from adapters.content import (
    extract_text_file,
    extract_xlsx_text,
    html_to_text,
    inspect_zip_archive,
    read_zip_member,
)
from adapters.media import (
    image_to_sticker_webp,
    ocr_image,
    synthesize_speech_gtts,
    transcribe_audio,
    validate_attachment_ref,
)
from adapters.toolkit import AdapterError


class XlsxAdapterTests(unittest.TestCase):
    def test_extracts_values_from_xlsx_without_running_formulas(self) -> None:
        from openpyxl import Workbook

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Orders"
        sheet.append(["Product", "Quantity"])
        sheet.append(["Notebook", 3])
        sheet["C2"] = "=1+1"
        output = io.BytesIO()
        workbook.save(output)
        workbook.close()

        result = extract_xlsx_text(output.getvalue())
        self.assertIn("[Orders]", result)
        self.assertIn("Product | Quantity", result)
        self.assertIn("Notebook | 3", result)
        self.assertEqual(result.splitlines()[1], "Product | Quantity")
        self.assertNotIn("\\\\n", result)
        # data_only mode does not execute spreadsheet formulas.
        self.assertNotIn("=1+1", result)

    def test_xlsx_limits_and_non_xlsx_input_are_rejected(self) -> None:
        with self.assertRaises(AdapterError):
            extract_xlsx_text(b"not an xlsx")
        from openpyxl import Workbook

        workbook = Workbook()
        for index in range(3):
            workbook.active.cell(row=index + 1, column=1, value=str(index))
        output = io.BytesIO()
        workbook.save(output)
        workbook.close()
        with self.assertRaisesRegex(AdapterError, "row limit"):
            extract_xlsx_text(output.getvalue(), max_rows=2)


class ContentAdapterTests(unittest.TestCase):
    def test_html_extraction_ignores_script_and_style(self) -> None:
        self.assertEqual(html_to_text("<p>Hello</p><script>secret()</script><style>x{}</style><p>World</p>"), "Hello\nWorld")

    def test_extract_text_file_formats(self) -> None:
        self.assertEqual(extract_text_file("note.md", b"# Heading"), "# Heading")
        self.assertEqual(extract_text_file("data.json", b'{"a":1}'), '{\n  "a": 1\n}')
        self.assertEqual(extract_text_file("items.csv", b"a,b\n1,2"), "a | b\n1 | 2")
        self.assertEqual(extract_text_file("page.html", b"<p>visible</p>"), "visible")

    def test_reject_unsupported_or_non_utf8_files(self) -> None:
        with self.assertRaises(AdapterError):
            extract_text_file("../secret.txt", b"no")
        with self.assertRaises(AdapterError):
            extract_text_file("photo.exe", b"no")
        with self.assertRaises(AdapterError):
            extract_text_file("note.txt", b"\xff")

    def test_zip_inspection_and_member_read_without_disk_extraction(self) -> None:
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("docs/readme.txt", "hello")
        payload = output.getvalue()
        rows = inspect_zip_archive(payload)
        self.assertEqual(rows[0]["name"], "docs/readme.txt")
        self.assertEqual(read_zip_member(payload, "docs/readme.txt"), b"hello")
        with self.assertRaises(AdapterError):
            read_zip_member(payload, "missing.txt")

    def test_zip_path_traversal_is_rejected(self) -> None:
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr("../outside.txt", "no")
        with self.assertRaises(AdapterError):
            inspect_zip_archive(output.getvalue())


class MediaAdapterTests(unittest.TestCase):
    def _png(self) -> bytes:
        from PIL import Image
        output = io.BytesIO()
        Image.new("RGBA", (40, 20), (255, 0, 0, 255)).save(output, format="PNG")
        return output.getvalue()

    def test_sticker_conversion_produces_webp(self) -> None:
        from PIL import Image
        converted = image_to_sticker_webp(self._png())
        with Image.open(io.BytesIO(converted)) as image:
            self.assertEqual(image.format, "WEBP")
            self.assertEqual(image.size, (512, 512))
        with self.assertRaises(AdapterError):
            image_to_sticker_webp(self._png(), max_dimension=1024)

    def test_ocr_uses_bounded_local_timeout(self) -> None:
        class FakeOCR:
            @staticmethod
            def image_to_string(image, *, lang, timeout):
                return f"{lang}:{timeout}:ok"

        with patch.dict("sys.modules", {"pytesseract": FakeOCR}):
            self.assertEqual(ocr_image(self._png(), language="fas", timeout_seconds=5), "fas:5:ok")
        with self.assertRaises(AdapterError):
            ocr_image(self._png(), language="../bin/sh")

    def test_audio_transcription_requires_explicit_client_and_consent_boundary(self) -> None:
        class Response:
            text = "سلام"

        class Transcriptions:
            def __init__(self):
                self.kwargs = None
            def create(self, **kwargs):
                self.kwargs = kwargs
                return Response()

        transcriptions = Transcriptions()
        class Client:
            audio = type("Audio", (), {"transcriptions": transcriptions})()
        self.assertEqual(transcribe_audio(b"audio", filename="voice.ogg", client=Client()), "سلام")
        self.assertEqual(transcriptions.kwargs["language"], "fa")
        self.assertEqual(transcriptions.kwargs["model"], "whisper-large-v3")
        with self.assertRaises(AdapterError):
            transcribe_audio(b"audio", filename="../../secret.ogg", client=Client())

    def test_attachment_ref_requires_private_opaque_reference_and_valid_mime(self) -> None:
        reference = {
            "contract_version": "media-attachment-ref.v1",
            "artifact_ref": "OpaqueArtifactRef_123456",
            "media_kind": "photo",
            "content_type": "image/png",
            "size_bytes": 2048,
            "sha256": "a" * 64,
            "owner_user_id": 123456789,
            "chat_id": 123456789,
            "width": 100,
            "height": 200,
        }
        self.assertEqual(validate_attachment_ref(reference), reference)

    def test_attachment_ref_rejects_raw_ids_paths_and_mime_mismatch(self) -> None:
        base = {
            "contract_version": "media-attachment-ref.v1",
            "artifact_ref": "OpaqueArtifactRef_123456",
            "media_kind": "photo",
            "content_type": "image/png",
            "size_bytes": 2048,
            "sha256": "b" * 64,
            "owner_user_id": 123456789,
            "chat_id": 123456789,
        }
        for change in (
            {"file_id": "raw-telegram-file-id"},
            {"file_name": "../secret.txt"},
            {"content_type": "application/x-msdownload"},
            {"size_bytes": 25 * 1024 * 1024},
            {"artifact_ref": "short"},
        ):
            with self.subTest(change=change), self.assertRaises(AdapterError):
                validate_attachment_ref({**base, **change})

    def test_gtts_adapter_supports_injected_engine(self) -> None:
        class Engine:
            def __init__(self, *, text, lang, slow):
                self.args = (text, lang, slow)
            def write_to_fp(self, output):
                output.write(b"ID3mock-audio")
        result = synthesize_speech_gtts("سلام", tts_factory=Engine)
        self.assertTrue(result.startswith(b"ID3"))
        with self.assertRaises(AdapterError):
            synthesize_speech_gtts("")

if __name__ == "__main__":
    unittest.main()
