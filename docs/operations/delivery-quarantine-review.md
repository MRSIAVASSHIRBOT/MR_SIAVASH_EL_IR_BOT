# B11 — Delivery quarantine operator review

Status: source and migration proposal; not deployed. No live Telegram traffic or D1 migration was used for this change.

## Purpose

A Telegram send that times out or loses its acknowledgement may have succeeded remotely. The Worker must not resend it automatically because that could create duplicate messages. Such records remain in `delivery_unknown` until an operator checks the destination chat history or obtains direct recipient confirmation.

B11 provides a narrowly scoped, authenticated metadata endpoint and a one-time final disposition. It does not inspect, decrypt, reproduce or resend message payloads.

## Authentication

The two endpoints require a dedicated Cloudflare secret:

- `DELIVERY_REVIEW_SECRET`: 32–128 characters, provisioned only with Cloudflare secret management.
- Request header: `Authorization: Bearer <secret>`.
- Missing/invalid configuration returns 503; a wrong credential returns 401 before any D1 query.
- The secret is not placed in Wrangler `vars`, code, Git, URLs, logs or response bodies.

This credential fingerprint in the audit table is a SHA-256 digest of the configured secret. It identifies the credential configuration, not an individual human reviewer.

## List quarantined records

`GET /admin/delivery-unknown?limit=20`

- `limit` is clamped to 1–50.
- Returns job/update type, opaque resource ID, queue attempts, delivery-attempt count, detection timestamp and safe error code.
- Does not return chat ID, Telegram user ID, message text, ciphertext, credentials, Hub result or other payload data.
- The endpoint is read-only.

## Resolve one record

`POST /admin/delivery-unknown/resolve`

Example shape:

```json
{
  "resource_type": "job",
  "resource_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
  "decision": "confirmed_delivered",
  "reason_code": "telegram_chat_history_checked"
}
```

Allowed resource types are `job` and `update`. Allowed decisions are:

- `confirmed_delivered` → terminal `done`.
- `confirmed_not_delivered` → terminal `failed`.

Allowed reason codes are `telegram_chat_history_checked` and `recipient_confirmation`. Unknown fields, arbitrary notes and unsupported values are rejected.

The Worker applies the terminal state change and inserts one row into `telegram_delivery_reviews` in a single D1 batch. A resource can have only one review; a stale/already-reviewed record returns 409. The request body is limited to 4 KiB.

## No-replay guarantee

Neither decision changes a record to `pending`, `retry` or `leased`. A confirmed non-delivery is marked failed; it is not sent again by the Worker. The owner must submit a new message or command when appropriate. Unverified cases stay quarantined.

No raw message body, chat/user ID, payload ciphertext, Hub data or credentials are stored in the review table. The review audit contains resource type/ID, decision, bounded reason code, reviewer-secret fingerprint and timestamp.

## Rollback and deployment

Migration `0005_delivery_unknown_operator_review.sql` is additive. It creates only the audit table and index. Do not apply it to production without a separate backup, reviewed rollout and issue #18 acceptance gates. Remove or rotate the secret if the operator endpoint is no longer needed; the audit history should be retained under the repository's approved retention policy.

The present PR validates source and migration behavior in CI only. It does not create secrets, change a Cloudflare binding, run a remote migration, deploy a Worker, or send Telegram messages.
