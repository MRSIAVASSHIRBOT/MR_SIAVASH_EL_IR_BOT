# Supporting repository scope — MR_SIAVASH_EL_IR_BOT

Status: owner-requested supporting implementation plan, 2026-11-29.

The owner requested continued development here alongside EL_AI. This repository is not promoted to an independent production Telegram bot. EL_AI remains the canonical Telegram runtime and owns the user-facing bot lifecycle.

## Maintained here
- Compatibility adapters for legacy bot features and provider integrations.
- Reusable, independently tested media/document/format adapters where consumed through versioned contracts.
- Legacy feature behavior fixtures and migration/parity tests.
- Typed integration contracts and test doubles for EL_AI.
- Safe migration/export tooling for legacy data. Never delete source data during import.
- Defensive review of legacy features before reuse. No unreviewed self-account automation is activated.

## Not owned here
- A competing production bot or second polling/webhook consumer for the same token.
- Independent owner identity, private memory, task, policy, approval, quota or audit authority.
- Plaintext credentials, Telegram login codes, passwords, 2FA codes or session strings.
- Unrestricted network fetches, arbitrary subprocess execution, unreviewed scraping or covert monitoring.

## Capability parity
The canonical 58-item catalogue is in EL_AI at docs/roadmap/TELEGRAM_CAPABILITY_CATALOGUE_2026-11-29.md. This repository tracks adapter implementation and compatibility evidence against that catalogue. Duplicate items #46/#13 and #50/#14 are aliases, not separate implementations.

## Work sequence
- P0: contract tests, security fixtures, safe adapter boundaries and capability manifest.
- P1: local deterministic document/image/archive/QR utilities and legacy parity tests.
- P2: media provider adapters and format conversions with mocked external services.
- P3: authorized source adapters for monitors, price/weather/postal/social integrations.
- P4: integration fixtures for agent plans, group moderation, analytics, import/export and dashboard contracts.
- P5: isolated test-bot compatibility acceptance after EL_AI owns the sole Telegram transport.

No live webhook, Cloudflare production resource, D1 production database, secret, paid provider or real external side effect is changed by this plan.
