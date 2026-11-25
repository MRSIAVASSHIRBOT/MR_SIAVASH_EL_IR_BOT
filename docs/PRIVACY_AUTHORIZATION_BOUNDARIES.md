# Privacy, authorization, and data-minimization boundaries

This document defines a conservative boundary for the Bridge and its legacy components. It is a policy and review checklist, not authorization to deploy or collect data.

## Prohibited collection and processing
- Do not collect passwords, cookies, session tokens, private credentials, or authentication secrets from users.
- Do not covertly track people, collect location/fingerprints, or identify individuals from images.
- Do not collect, store, or derive biometric identifiers (including face embeddings) from third-party or non-consenting subjects.
- Do not infer sensitive traits, psychological state, or profiles from text or behavior without a valid, explicit, informed, and appropriately scoped consent process.
- Do not activate legacy components with unclear provenance, permissions, or outbound data flows.

## Bridge data minimization
- Accept only the explicitly configured owner and private-chat context; reject other contexts.
- Keep payloads encrypted at rest and avoid message contents, credentials, and identifiers in routine logs.
- Restrict Hub grants to the minimum scopes required; revoke unused pairings and credentials.
- Treat delivery-unknown as quarantine; never resolve it by blind replay.
- Define retention and deletion before any real-data test; use synthetic data for test cases.

## Review gates before any live test
1. Identify the feature, data fields, purpose, and destination.
2. Confirm authorization and informed consent from all test participants; use synthetic data wherever possible.
3. Review source code for data collection, subprocess use, and network egress.
4. Verify secrets are stored only in appropriate secret stores and access is limited.
5. Use an isolated test bot, non-production D1, and test Hub; no real user data.
6. Document retention, deletion, rollback, and the test result.
7. Stop if any boundary cannot be verified.

## Reporting
Record the reviewer, scope, test environment, data categories, approvals, results, and any remaining risks. Do not paste secrets or sensitive data into reports.

These controls do not certify the repository or any deployment as safe; review and testing are still required.


## Targeted source review — 2026-11-25

This is a read-only review of the current `main` source at `a7c810d2ab653147a07ebccfafdffa45b781190d`. It is evidence for the next privacy review, not a security certification or authorization to deploy.

### Observed source behavior

- `bot_server.py` is an inert compatibility entrypoint: it prints that the legacy server is disabled and exits with status 2. The historical implementation is not restored or executed by this entrypoint.
- `bot.py` accepts only text messages in private chats. With a non-empty `ALLOWED_USER_IDS` allowlist it ignores other user IDs. Its current command surface is a small setup/status/help flow; it does not download or process images, video or files. If the allowlist is empty, it stays in onboarding mode and does not expose the full command set.
- `bridge.py` rejects jobs unless both the Telegram user ID and chat ID match the configured owner ID. Hub access tokens are stored through the operating-system credential store; the implementation refuses a plaintext credential-store fallback. Bridge metrics expose bounded aggregate counters and do not include owner IDs, chat IDs, job IDs, payloads or credential data.
- `cloudflare/worker.js` requires a configured owner ID and private chat before handling an update. Telegram media-bearing messages receive a non-processing response; the media object/file ID is not downloaded or forwarded to EL_AI/Hub. The bridge environment requires a 32-byte queue-encryption key (encoded as the defined 43-character base64url form) and a bridge shared secret of at least 32 characters.
- These source checks agree with the existing rule that the retired legacy server must remain inert and that the supported Bridge is owner-scoped.

### What this review does not establish

- It does not verify live Cloudflare Worker secret-binding types, current production values, D1 records/migration state, webhook registration, routes, or actual network egress.
- It does not establish that a real test bot, non-production D1 and isolated Hub were used for a full operational acceptance run.
- It does not close the authorization/consent review or release gates in Issues #1 and #18.
- It does not authorize sensitive collection, biometric identification, covert tracking, profiling, live Telegram traffic, webhook registration, production deployment, or secret changes.

### Remaining review evidence

Before release, independently inspect the complete current source and data-flow destinations, confirm owner-only authorization and minimum Hub scopes, verify the configured secrets without revealing their values, review retention/deletion and audit behavior, and run synthetic end-to-end acceptance using an isolated test bot, non-production D1 and test Hub. Record the reviewer, exact source SHA, environment, tests, and remaining risks. Until that evidence and a separate release authorization exist, Issues #1 and #18 remain open.


## Bridge Job correlation and authority boundary — 2026-11-25

The Cloudflare Worker assigns each queued Bridge job a canonical UUIDv4 and returns it as `job_id` with the leased job. The local Bridge validates that ID as a canonical RFC 4122 UUID before processing and propagates it to Hub requests as `X-Correlation-ID`. The same correlation ID is retained across a single 401 refresh/retry sequence; each outbound HTTP attempt keeps its own request ID.

Correlation metadata is diagnostic only. It does not establish the Telegram owner, authorize a Hub scope, grant a capability, alter policy decisions, or act as an idempotency key. Hub pairing and the authenticated `X-Telegram-User-Id` remain authoritative for identity; the Worker-issued lease token still governs Bridge job completion. The Bridge ignores caller-supplied overrides of reserved Authorization, owner, request-ID and correlation-ID headers.

Malformed or non-canonical job IDs are rejected before any Hub request. Synthetic tests cover propagation, validation, refresh continuity, and reserved-header protection. This source-level contract does not prove live Worker/Hub connectivity or deployed behavior.
