from __future__ import annotations

import io
import json
import unittest
import zipfile
from xml.etree import ElementTree

from adapters.toolkit import (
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


class TextAndFormatTests(unittest.TestCase):
    def test_text_statistics_counts_unicode_words_and_sentences(self) -> None:
        result = text_statistics("سلام دنیا. سلام! Hello world?")
        self.assertEqual(result["characters"], 29)
        self.assertEqual(result["words"], 5)
        self.assertEqual(result["unique_words"], 4)
        self.assertEqual(result["sentences"], 3)

    def test_base64_round_trip_and_rejects_bad_input(self) -> None:
        encoded = base64_encode("سلام ✨")
        self.assertEqual(base64_decode(encoded), "سلام ✨")
        with self.assertRaises(AdapterError):
            base64_decode("not base64!")

    def test_hash_and_json_format(self) -> None:
        self.assertEqual(hash_text("abc"), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
        self.assertEqual(json.loads(format_json('{"a":1}'))["a"], 1)
        self.assertEqual(format_json('{"a": 1}', compact=True), '{"a":1}')
        with self.assertRaises(AdapterError):
            format_json("{")

    def test_unified_diff(self) -> None:
        result = unified_diff("old\n", "new\n")
        self.assertIn("-old", result)
        self.assertIn("+new", result)

    def test_safe_calculator_allows_arithmetic_only(self) -> None:
        self.assertEqual(safe_calculate("2 + 3 * 4"), 14)
        self.assertEqual(safe_calculate("(10 - 2) / 4"), 2)
        for expression in ("__import__('os')", "2 ** 100", "True + 1", "1 / 0"):
            with self.subTest(expression=expression), self.assertRaises(AdapterError):
                safe_calculate(expression)

    def test_unit_conversion(self) -> None:
        self.assertEqual(convert_units(1, "km", "m"), 1000)
        self.assertEqual(convert_units(0, "c", "f"), 32)
        with self.assertRaises(AdapterError):
            convert_units(1, "kg", "m")

    def test_uuid_and_password_constraints(self) -> None:
        self.assertEqual(len(create_uuid()), 36)
        password = generate_password(24)
        self.assertEqual(len(password), 24)
        self.assertTrue(any(c.islower() for c in password))
        self.assertTrue(any(c.isupper() for c in password))
        self.assertTrue(any(c.isdigit() for c in password))
        self.assertTrue(any(c in "!@#$%^&*()-_=+" for c in password))
        with self.assertRaises(AdapterError):
            generate_password(8)

    def test_domain_allowlist_requires_exact_domain_or_subdomain_boundary(self) -> None:
        self.assertEqual(validate_authorized_domain("api.example.com", ["example.com"]), "api.example.com")
        for target in ("example.com.evil.test", "192.0.2.1", "https://example.com", "evil.test"):
            with self.subTest(target=target), self.assertRaises(AdapterError):
                validate_authorized_domain(target, ["example.com"])
        with self.assertRaises(AdapterError):
            validate_authorized_domain("192.0.2.1", ["192.0.2.1"])
        with self.assertRaises(AdapterError):
            validate_authorized_domain("example.com", [])


class MediaAdapterTests(unittest.TestCase):
    def test_qr_png_signature_and_size_validation(self) -> None:
        png = generate_qr_png("https://example.com")
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        with self.assertRaises(AdapterError):
            generate_qr_png("")

    def _sample_png(self) -> bytes:
        from PIL import Image
        output = io.BytesIO()
        Image.new("RGB", (40, 20), "white").save(output, format="PNG")
        return output.getvalue()

    def test_image_info_and_resize(self) -> None:
        data = self._sample_png()
        self.assertEqual(image_info(data)["width"], 40)
        resized = resize_image(data, max_width=20, max_height=20)
        self.assertEqual(image_info(resized)["width"], 20)
        with self.assertRaises(AdapterError):
            resize_image(data, max_width=0, max_height=20)

    def test_docx_text_extraction(self) -> None:
        root = ElementTree.Element("{urn:w}document")
        body = ElementTree.SubElement(root, "{urn:w}body")
        paragraph = ElementTree.SubElement(body, "{urn:w}p")
        run = ElementTree.SubElement(paragraph, "{urn:w}r")
        text = ElementTree.SubElement(run, "{urn:w}t")
        text.text = "Adapter test"
        payload = ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("word/document.xml", payload)
        self.assertEqual(extract_docx_text(output.getvalue()), "Adapter test")
        with self.assertRaises(AdapterError):
            extract_docx_text(b"not a zip")

    def test_pdf_rejects_non_pdf_and_reads_valid_empty_document(self) -> None:
        with self.assertRaises(AdapterError):
            extract_pdf_text(b"not a pdf")
        from pypdf import PdfWriter
        output = io.BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(width=72, height=72)
        writer.write(output)
        self.assertEqual(extract_pdf_text(output.getvalue()), "")
        encrypted = io.BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(width=72, height=72)
        writer.encrypt("test-password")
        writer.write(encrypted)
        with self.assertRaisesRegex(AdapterError, "Encrypted"):
            extract_pdf_text(encrypted.getvalue())


if __name__ == "__main__":
    unittest.main()
