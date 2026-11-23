# ADR-0001: Fence direct Telegram webhook update leases

- **Status:** Accepted
- **Date:** 2026-11-23
- **Owners:** EL_IR_BOT
- **Related phases:** B2 (Message Delivery), B4 (Retry & Recovery), B5 (D1 Persistence)

## Context

The direct Telegram webhook path claimed a `telegram_processed_updates` row using a time-bounded lease, but did not bind state transitions to the individual claimant. If a request exceeded its lease and a duplicate delivery reclaimed the same row, the original request could still attempt a `processing → sending` transition. A state-only predicate cannot distinguish the stale claimant from the current owner, creating a duplicate-side-effect race.

## Decision

- Generate a cryptographically random 32-byte token for every successful webhook claim.
- Persist only the SHA-256 hash of the token in the nullable `lease_token_hash` column. Never persist or log the raw token.
- Require the matching hash, expected prior state and an unexpired lease for every pre-send, completion, release, retry and terminal state transition.
- Before calling Telegram, require a compare-and-set from `processing` to `sending` that reports exactly one affected row in D1. A stale worker fails closed and does not call Telegram.
- Keep ambiguous send outcomes quarantined as `delivery_unknown`; never automatically replay them solely because a lease expires.
- Clear the token hash when a claim is released or reaches a terminal/quarantined state.
- Add `0004_webhook_update_lease_fencing.sql` as an additive migration. Existing rows retain their delivery state with a NULL hash; newly claimed rows receive a hash.

## Consequences

**Positive**
- A stale claimant cannot overwrite a newer claimant's state or initiate the Telegram side effect after losing ownership.
- Only a one-way hash is persisted; raw claim tokens remain request-local.
- The D1 schema change is additive and the previous Worker can ignore the extra nullable column during code rollback.

**Trade-offs**
- The new Worker requires migration 0004 to be applied before deployment to an existing D1 database.
- D1 affected-row metadata is part of the fencing proof and must be retained by integration adapters and tests.
- This protects the Worker-side webhook claim. It does not create exactly-once delivery guarantees in Telegram; ambiguous provider outcomes remain quarantined.

## Validation and rollout

- The race regression test pauses a stale worker, reclaims the expired update, confirms the new owner sends once, and confirms the stale worker exits without a Telegram call.
- Ordered SQLite migration tests verify existing records remain present and NULL-tokened after migration 0004.
- Exact-head Worker, Python 3.11/3.12 and security workflow checks must pass before merge.
- Before production rollout, back up the target D1 database, apply migration 0004 in the intended environment, verify row counts and representative states, deploy the Worker, and run a controlled Telegram test-bot smoke test.
- No production migration or deployment is authorized by this ADR or by merging the source PR.
