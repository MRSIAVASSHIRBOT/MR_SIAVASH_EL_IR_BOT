# ADR-0002: Propagate Worker Job IDs as Hub Correlation IDs

- **Status:** Accepted for the source-level Bridge integration
- **Date:** 2026-11-25
- **Scope:** EL_IR_BOT local Bridge -> HUB_AI Telegram integration

## Context

Cloudflare Worker creates a canonical UUIDv4 for each durable Telegram Bridge job and returns it with the lease. The local Python Bridge previously generated an unrelated request ID for each Hub call, so a Hub trace could not be joined to the originating Telegram job.

## Decision

The Bridge validates the Worker-issued `job_id` as a canonical RFC 4122 UUID and sends that value as `X-Correlation-ID` on each Hub request generated while processing that job. A refresh/retry sequence retains the same correlation ID, while each outbound HTTP attempt retains its own `X-Request-ID`.

The Bridge refuses a job with a malformed or non-canonical identifier before it makes a Hub request. Reserved identity, authorization, request-ID, and correlation-ID headers cannot be overridden through the generic extra-header parameter.

## Security and semantic boundaries

- The correlation ID is diagnostic metadata only; it is not an authentication factor, owner identifier, permission, policy grant, idempotency key, or lease token.
- Hub pairing, token scopes, and the configured Telegram owner remain authoritative for identity and authorization.
- Worker lease-token fencing remains authoritative for Bridge completion.
- No raw Telegram payload or secret is added to logs.
- Hub remains responsible for accepting/rejecting correlation headers under its X7 contract.

## Consequences

- Hub and Bridge traces can be correlated by one durable job identifier.
- Request IDs remain per-attempt and independently useful for debugging transport retries.
- Older/custom job producers that omit a canonical UUID are rejected by the Bridge; the supported Worker always supplies a UUIDv4.
- This ADR does not claim live deployment or end-to-end production acceptance.
