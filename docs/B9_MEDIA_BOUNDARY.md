# B9 — Telegram Media Safety Boundary

Status: partial implementation; media processing is not enabled.

## Current behavior

The Cloudflare Worker accepts text commands through the existing owner-scoped webhook and encrypted Bridge queue. For Telegram messages containing a photo, video, document, audio, voice, animation, video note, or sticker, the Worker sends an explicit notice and acknowledges the update without creating a Bridge job.

The Worker does not read or persist `file_id`, caption, file metadata, or file content; it does not download the media, create a public URL, or forward media identifiers to EL_AI or Hub. A command present only in a media caption is not executed.

## Why this is fail-closed

Telegram file identifiers are references used by the Bot API, not a media transport contract for downstream services. Forwarding them would couple EL_AI to the bot token and weaken the Worker boundary. Downloading arbitrary files without explicit size, type, storage, retention, and retrieval controls would also create an unbounded resource and privacy surface.

## Requirements before enabling media

- Publish a versioned media-job schema with an explicit allowlist of Telegram media kinds.
- Enforce attachment count, compressed byte size, decoded size, and processing-time limits before accepting a job.
- Validate actual content type and file signatures; do not trust user-supplied filenames or MIME labels.
- Store media in a private, isolated object store with encryption, owner-scoped access, short retention, and deterministic deletion.
- Give EL_AI a short-lived authenticated retrieval capability, not the Telegram bot token, raw `file_id`, or a public object URL.
- Keep message text/captions and file content out of logs and aggregate metrics.
- Make ingestion idempotent by Telegram update ID and media identity; ambiguous ingestion outcomes must not create duplicate processing.
- Add contract tests across Worker, EL_AI, and Hub before enabling the feature flag.
- Test oversized input, malformed metadata, wrong owner, expired retrieval, replay, storage failure, deletion, and cancellation.

## Acceptance status

The current change only establishes an explicit safe rejection path and regression coverage for the media kinds above. B9 is not complete until bounded media ingestion, private retrieval, downstream handling, retention/deletion, and end-to-end tests are implemented and accepted.

Production Telegram, Cloudflare D1/R2, secrets, webhooks, and deployments were not changed.
