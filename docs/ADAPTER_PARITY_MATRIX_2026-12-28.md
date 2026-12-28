# Capability parity and integration matrix — 2026-12-28

## Repository ownership

`MR_SIAVASH_EL_IR_BOT` remains a supporting compatibility/adapters repository. `MR_SIAVASH_EL_AI` is the canonical Telegram runtime. This branch must not add a competing polling/webhook consumer, duplicate Telegram identity/session authority, or a parallel production data plane.

This matrix is evidence-based. “Implemented” means a reusable adapter or contract exists in this repository; it does not mean that the canonical Telegram UI, credentials, production services or full end-to-end user flow are enabled.

## Implemented in this branch

| Area | Status | Evidence / limit |
|---|---|---|
| Text and format tools | Implemented | Text statistics, Base64, hashes, JSON formatting, text diff. |
| Safe calculator | Implemented | Bounded AST arithmetic; no `eval`. |
| Unit conversion | Implemented | Length, mass, temperature. |
| QR | Implemented | PNG generation. |
| Image utilities | Implemented | JPEG/PNG/WEBP info, bounded resize, metadata removal on re-encode. |
| Document extraction | Implemented | TXT/Markdown/HTML/JSON/CSV, PDF, DOCX and bounded XLSX text. |
| Archives | Implemented | Bounded ZIP inspection and in-memory single-member read; no disk extraction. |
| OCR | Implemented as local adapter | Requires native Tesseract executable and language packs on the host. |
| Voice transcription | Implemented as injected provider adapter | Caller supplies client and obtains consent for external audio processing. |
| Text-to-speech | Implemented as injected/optional gTTS adapter | Text is transmitted to Google TTS; consent/disclosure needed. |
| Sticker conversion | Implemented | Bounded image-to-WebP conversion. |
| AI provider routing | Implemented and hardened | Priority/fallback, per-chat override, per-request generation values, validated provider config, no redirects. |
| AI provider secret handling | Implemented | OS Keyring or environment variables only; JSON config/export omits key values. |
| Capability registry | Implemented | Named adapter dispatch, caller-provided scope checks, and explicit consent gate for external data transfer; it does not authenticate callers. |
| Telegram Business | Adapter and schema implemented | Owner-bound connection hash, distinct customer actor, private-chat allowlist, text-only; no live update ingress/reply. |
| Media intake | Local encrypted backend and contract implemented | AES-256-GCM local storage, owner/chat scoped reads/deletes, TTL and signature checks are unit-tested; production R2/private grants, Telegram retrieval and end-to-end transport remain pending. |

## Still pending before user-facing completion

| Area | Remaining work |
|---|---|
| Canonical catalogue parity | Reconcile every non-alias item in the 58-requested / 56-canonical EL_AI catalogue against the current canonical implementation and adapter consumer. The EL_AI repository/catalogue could not be fetched in this work session, so no complete 58-item acceptance claim is made. |
| Runtime registration | Add imports, dependency wiring, actor/chat authorization, command/menu callbacks, quotas, audit and cancellation in the canonical EL_AI repository. |
| Telegram Business end-to-end | EL_AI must consume the versioned envelope, preserve customer-scoped context, and reply via the correct authorized Business connection. Isolated consenting test-account round-trip remains required. |
| Private media service | Local encrypted artifact backend is implemented for isolated tests. Provision an authenticated production object store, short-lived retrieval grants, idempotency, cancellation and deletion; then integrate EL_AI and test synthetic media. |
| Provider-backed capabilities | Live translation, image generation, weather, prices, search and other real-time integrations require explicit provider credentials, API contracts, quotas, consent and provider-side tests. No fake/mock response is described as production-ready. |
| Rich media | Background removal, audio/video transcoding and advanced media pipelines need reviewed runtime binaries/models, resource limits and format-compatibility tests. |
| Legacy personal-account engine | Keep `self_core.py` separate until provenance, session handling, consent, authorization, event lifecycle, cooldown and cancellation have dedicated parity/security tests. Do not activate unreviewed account automation. |
| Legacy monolith parity | Build a command/handler inventory and migrate service-by-service into canonical EL_AI; preserve safe behavior with behavior-parity tests before deprecating legacy handlers. |
| User workflows | Library, FAQ, tickets, admin dashboard, scheduled capsules, import/export and moderation still need canonical data ownership and runtime integration tests. |
| Live acceptance and release gates | Issues #1 and #18 remain open. No live bot, production D1, Cloudflare secrets/webhook or real user data have been exercised in this branch. |

## Explicitly not being implemented

- Credential/password/cookie/session-token capture.
- Covert tracking, user fingerprinting, face identification or non-consensual biometric processing.
- Unconsented sensitive-trait or psychological profiling.
- Unscoped network/port scanning, exploit automation or offensive security workflows.
- Unsolicited bulk messaging or hidden automation on a personal account.
- A second independent Telegram poller/webhook consumer in this repository.

## Acceptance rule

A feature is “complete” only when its adapter, caller authorization, versioned contract, failure handling, privacy/retention, unit tests and consumer integration all pass. External provider-backed features also need synthetic integration tests; Telegram Business and media need an isolated, consenting end-to-end test. CI success for local adapters alone is not production acceptance.
