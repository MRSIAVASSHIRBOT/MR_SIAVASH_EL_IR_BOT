# Deterministic toolkit adapters

Status: reusable local adapters; no Telegram transport or autonomous external side effects.

The \`adapters.toolkit\` module implements deterministic utilities intended to be called by the canonical \`MR_SIAVASH_EL_AI\` runtime through an explicit versioned integration boundary. This repository remains a supporting adapter repository; it must not start a competing poller or webhook consumer.

## Available adapters

- Text statistics, Base64 encode/decode, SHA-2/SHA-3/BLAKE2 hashing, JSON formatting, and unified text diff.
- Arithmetic calculator using a bounded AST interpreter (no \`eval\` and no Python builtins).
- Length, mass, and temperature conversions.
- UUID and cryptographically random password generation.
- QR PNG generation.
- Bounded JPEG/PNG/WEBP image information and resizing. Re-encoding intentionally drops EXIF/GPS metadata.
- Bounded PDF text extraction and DOCX text extraction. Encrypted PDFs are rejected; file, page, expanded archive, and extracted-text limits are enforced.
- A strict domain allowlist validator for future authorized diagnostic adapters. It performs no DNS lookup, scan, or network request.

## Safety and integration contract

- Functions accept caller-supplied values/bytes; they do not read arbitrary paths, open network connections, execute subprocesses, or send Telegram messages.
- Default file input limit is 10 MiB; image input is capped at 25 megapixels, PDF extraction at 100 pages, DOCX expansion at 24 MiB, and extracted text at 200,000 characters.
- Callers must enforce owner identity, chat scope, quotas, consent, and audit policy before exposing adapters in Telegram.
- Never pass user-supplied URLs to an HTTP client just because they pass a string check. Any later network adapter must have an explicit allowlist, redirect policy, SSRF protections, timeouts, response-size limits, and a reviewed purpose.
- OCR requires a separate Tesseract runtime and is not included in this adapter module. AI generation, translation, weather, live market prices, search, and other provider-backed capabilities remain owned by EL_AI/HUB integrations rather than hidden network calls here.
- No self-account automation, covert monitoring, bulk unsolicited messaging, credential collection, or unscoped network scanning is enabled by these adapters.

## Local verification

\`\`\`bash
python -m unittest tests.test_toolkit_adapters -v
python -m compileall -q adapters tests
\`\`\`

Runtime dependencies used here are Pillow, \`qrcode[pil]\`, and pypdf. DOCX extraction uses the Python standard library.
