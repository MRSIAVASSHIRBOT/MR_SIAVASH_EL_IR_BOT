# Reusable capability adapters

Status: locally implemented and unit-tested adapters for consumption by the canonical `MR_SIAVASH_EL_AI` runtime. This package does not start Telegram polling or webhooks and does not become an independent production bot.

## Local deterministic functions

### Text, format and calculation
- Text statistics with Unicode-aware word counts.
- UTF-8 Base64 encode/decode and SHA-256/SHA-384/SHA-512/SHA3-256/BLAKE2 hashing.
- JSON validation/pretty-print/compact formatting and unified text diffs.
- Bounded arithmetic AST evaluator; no Python `eval`, builtins, function calls or attribute access.
- Length, mass and Celsius/Fahrenheit/Kelvin conversion.
- UUID and cryptographically random password generation.

### Documents and archives
- TXT, Markdown, HTML, JSON and CSV extraction from caller-provided UTF-8 bytes.
- XLSX extraction through `openpyxl` in read-only/data-only mode; formulas are not executed, macro-enabled workbooks are rejected, and sheet/row/column/cell/expanded-archive limits are enforced.
- HTML visible-text extraction excludes script, style, SVG, iframe, object and template content.
- PDF extraction through `pypdf`: rejects encrypted PDFs and bounds bytes, pages and returned text.
- DOCX text extraction: ZIP entry count, expansion size and XML size are bounded.
- ZIP inspection and one-member reads happen in memory; no archive path is written to disk. Traversal, absolute paths, duplicate names, encrypted members and extreme compression ratios are rejected.

### Images, OCR, voice and QR
- QR PNG generation.
- JPEG/PNG/WEBP image metadata and resize; re-encoding drops source EXIF/GPS metadata.
- WebP sticker conversion uses a transparent square canvas and fixed output dimensions.
- OCR uses local Tesseract via `pytesseract`; the Docker image installs Tesseract with English and Persian language data. Other hosts need the native Tesseract engine and requested language pack installed separately. No image is sent to a remote OCR service by this adapter.
- Audio transcription accepts an explicitly injected Groq-compatible client. The caller must disclose that the recording leaves the local machine and obtain consent before calling it.
- gTTS synthesis sends the supplied text to Google's speech service. It is not a private/local operation; caller consent and an appropriate disclosure are required.

### AI provider routing and credentials
- OpenAI-compatible, Ollama, Hugging Face and Pollinations adapters with priority, health observations, fallback and per-chat provider overrides.
- Per-request `max_tokens` and `temperature` are forwarded and validated.
- Remote requests do not follow redirects, preventing provider API keys from being forwarded to redirect destinations.
- Provider URLs must use HTTPS. Plain HTTP is restricted to loopback addresses.
- Provider keys are read from `AI_PROVIDER_<NAME>_API_KEY`, the legacy named environment variables (Groq/OpenRouter/Together/Hugging Face), or a trusted OS Keyring backend.
- Provider JSON configuration and export omit API key values. A legacy plaintext key found in an old JSON file is ignored; the user must configure it again through environment or Keyring. There is intentionally no plaintext fallback.

### Telegram Business compatibility
- Connection updates are normalized only when the connection belongs to the configured owner. The raw Telegram connection ID is reduced to a SHA-256 reference.
- Text-only Business messages are accepted only for an explicitly allowlisted private chat, on a connection with read/reply rights. Customer actor identity remains distinct from owner identity.
- Contract schemas define the normalized connection and message envelopes.
- These adapters do not receive Telegram updates, store Business connections, send replies, or register webhooks. EL_AI must consume the contracts and implement the actual runtime path.

### Private media contract
- The media attachment validator accepts an opaque private `artifact_ref`, media kind, allowlisted MIME, byte count, SHA-256 and owner/chat scope.
- `EncryptedArtifactStore` provides an isolated local backend with AES-256-GCM encryption at rest, opaque refs, owner/chat-bound reads/deletes, signature checks for common media, TTL expiry, a 256 MiB default total quota, a 20 MiB per-file cap, and 0700/0600 permissions on POSIX. On Windows, place the store under a user-private directory with restrictive NTFS ACLs. Its encryption key must be injected from a secret manager; the store never writes the key to disk. This backend is for local development/acceptance only, not a production Cloudflare R2 replacement.
- Raw Telegram `file_id`, public object URLs and filesystem paths are not accepted as attachment references.
- The JSON schema and local encrypted backend define the local interface. A production private object store, short-lived authenticated retrieval grants, deletion lifecycle, and EL_AI consumer still need to be implemented and integration-tested in the canonical runtime.


## Capability registry

`adapters.registry.CapabilityRegistry` exposes a sorted capability description and an explicit `invoke` entry point. Every invocation requires a caller-supplied set of trusted scopes; remote data-transfer operations also require a separate `consented_to_data_transfer=True` flag. The optional AI completion capability is registered only when an AI Router is injected. The registry does not authenticate Telegram users, grant scopes, infer consent, or replace EL_AI policy/approval checks; the canonical runtime must supply scopes from its authenticated request context.


## Versioned capability invocation contract

The canonical EL_AI consumer can serialize a `capability-invocation.v1` request and receive a `capability-result.v1` response. The request contains a UUID request ID, capability ID, bounded arguments object, and the explicit external-data-transfer consent flag. It deliberately has no `granted_scopes` field: the consumer must derive scopes from authenticated server-side actor context and pass them to `CapabilityRegistry.invoke`. Never trust a client-supplied scope list or treat a request boolean as consent evidence without a preceding user-facing disclosure/opt-in step.

Schemas: [invocation request](../contracts/capabilities/v1/invocation-request.schema.json) and [invocation response](../contracts/capabilities/v1/invocation-response.schema.json).

## Safety and integration requirements

- The caller must authenticate Telegram actor and chat, apply owner/customer scopes, rate limits, quota, consent, audit, retention and deletion before exposing a function.
- These local functions accept caller-provided strings or bytes. They do not download arbitrary URLs, open network ports, execute arbitrary shell commands, run port scans, fingerprint people, identify faces, collect credentials, profile people, or message users in bulk.
- Never pass user-supplied URLs to an HTTP client just because they pass a string check. Any later network integration must include purpose-specific allowlists, SSRF protections, a redirect policy, timeouts, response-size limits and reviewed authorization.
- Service-backed AI, transcription and TTS integrations are opt-in and must disclose the destination of user content.
- No production Cloudflare Worker, D1 database, Telegram webhook, secret or deployment was changed.

## Local verification

```bash
python -m compileall -q adapters ai_router.py tests
python -m ruff check adapters ai_router.py bot.py bridge.py scripts tests
python -m unittest discover -s tests -v
npm run test:worker
```
