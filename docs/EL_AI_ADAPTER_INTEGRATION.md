# EL_AI adapter integration guide

Status: consumer contract and adapter examples. This document does not claim that the canonical Telegram runtime has integrated or enabled these adapters.

## Ownership

- `MR_SIAVASH_EL_AI` remains the only canonical Telegram update consumer and user-facing runtime.
- HUB remains the authority for durable tasks, policy, approvals, shared memory, integration grants and audit.
- This repository provides local adapter implementations and versioned contracts only.
- Do not add a competing polling/webhook consumer, duplicate Telegram identity/session authority, or independent production policy store here.

## 1. Register adapters in an authenticated runtime context

The consumer creates a registry during application startup and injects only explicitly configured providers and storage backends:

```python
from adapters.registry import CapabilityRegistry

registry = CapabilityRegistry(
    transcription_client=approved_transcription_client,
    tts_factory=approved_tts_factory,
    ai_router=ai_router,
    artifact_store=private_artifact_store,
)
```

All dependencies are optional. If a provider is not configured, its capability is not registered or returns a safe configuration error. Never read credentials from Telegram messages or user-supplied files.

## 2. Derive scopes server-side

Do not accept `granted_scopes`, owner IDs or chat IDs from a Telegram payload or arbitrary JSON request. The runtime must authenticate the actor, resolve the conversation, ask HUB/policy for grants, and pass the resulting scopes as server-side context.

```python
# Pseudocode: these values come from the authenticated runtime, not the user payload.
principal = request_context.authenticated_principal
conversation = request_context.authorized_conversation
grants = hub_policy.allowed_scopes(principal, conversation)

result = registry.invoke(
    "math.calculate",
    {"expression": "2 + 3 * 4"},
    granted_scopes=grants,
)
```

The registry performs a second local scope check; it does not authenticate the actor, issue grants, make approval decisions, or replace HUB policy.

## 3. Keep external data-transfer consent separate from scopes

Audio transcription sends audio to the explicitly configured provider. gTTS sends text to Google's service. Remote AI providers receive prompts and system context. These operations need both their named scopes and a separate explicit opt-in after a user-facing disclosure.

```python
result = registry.invoke(
    "audio.transcribe",
    {"data": audio_bytes, "filename": "voice.ogg", "language": "fa"},
    granted_scopes=grants,
    consented_to_data_transfer=consent_record.confirmed_for("audio.transcribe"),
)
```

The boolean must be derived from a recorded affirmative consent event for this purpose and content category. Do not set it to `True` just because the user sent a voice note. Keep the consent record, purpose, provider destination, retention and revocation path in the canonical runtime/HUB.

## 4. Use private artifact references

Telegram `file_id`, public object URLs and user paths are not cross-product attachment contracts. For local isolated development, inject an `EncryptedArtifactStore` using a 32-byte key obtained from the OS/secret manager:

```python
from adapters.artifact_store import EncryptedArtifactStore

artifact_store = EncryptedArtifactStore(
    root_dir=private_data_dir / "artifacts",
    database_path=private_data_dir / "artifacts" / "metadata.sqlite3",
    encryption_key=secret_manager.get_bytes("ARTIFACT_AES_256_KEY"),
    ttl_seconds=86_400,
    max_artifacts=1_000,
    max_total_bytes=256 * 1024 * 1024,
)
```

The registry adds trusted `owner_user_id` and `chat_id` from the runtime context; a caller cannot override them in the operation arguments:

```python
reference = registry.invoke(
    "media.artifact.create",
    {
        "media_kind": "photo",
        "content_type": "image/png",
        "data": validated_bytes,
        "file_name": "photo.png",
    },
    granted_scopes=grants,
    owner_user_id=principal.telegram_user_id,
    chat_id=conversation.telegram_chat_id,
)
```

This backend is a local acceptance implementation only. Production must use a private object store (for example R2) with server-side encryption, short-lived authenticated retrieval grants, strict owner/chat scope, content signature validation, idempotency, expiry, cancellation and deletion. Never expose a public bucket URL or pass the Telegram token/file ID to HUB/EL_AGENT.

## 5. Telegram Business compatibility

The normalizers in `adapters.telegram_business` accept an owner-authorized connection update and a text Business message from a private chat only when:
- the connection belongs to the configured owner;
- the connection remains enabled and has read/reply rights;
- the customer chat is on an explicit allowlist;
- the sender is not a bot and is distinct from the owner;
- the connection reference hash matches;
- the message is text-only and within Telegram text bounds.

The normalized envelope keeps `owner_user_id` separate from `actor.user_id`. The raw Business connection ID is not included in the envelope. EL_AI still needs to ingest the event, deduplicate update IDs, keep each customer conversation isolated, and send a reply through the same validated Business connection. This repository does not register Business updates or send replies.

## 6. Invocation contract and error mapping

Use:
- `contracts/capabilities/v1/invocation-request.schema.json`
- `contracts/capabilities/v1/invocation-response.schema.json`
- `contracts/telegram-business/v1/business-connection.schema.json`
- `contracts/telegram-business/v1/business-message.schema.json`
- `contracts/media/v1/attachment-ref.schema.json`

The invocation request intentionally contains no client-supplied scope list. Use a UUID request ID, idempotency at the canonical runtime boundary, bounded argument objects (the registry enforces generic limits of 64 top-level keys, 64 keys per nested object, 16 levels, 10,000 visited items, 1 MiB aggregate UTF-8 strings and 20 MiB aggregate binary values), and a response that uses a stable error code. Do not log prompt text, audio bytes, file metadata, credentials, raw connection IDs or private artifact content.

## 7. Required consumer acceptance before enabling

- [ ] Import and pin this adapter package from the reviewed PR commit.
- [ ] Authenticate Telegram actors and chat context in EL_AI; resolve grants through HUB.
- [ ] Prove that users cannot self-assign owner IDs, chat IDs, scopes, provider keys or artifact refs.
- [ ] Test explicit opt-in and consent revocation for external audio/TTS/AI calls.
- [ ] Configure Keyring/secret manager; never store provider or artifact keys in JSON, logs, repo secrets or chat messages.
- [ ] Wire media to a private object store with short-lived retrieval grants, content validation, TTL and deletion.
- [ ] Wire Business messages with customer-isolated context, idempotency and reply-right checks.
- [ ] Run synthetic end-to-end tests with a dedicated test bot, consenting test accounts, non-production D1 and test HUB.
- [ ] Review data minimization, retention, audit, rollback and error recovery.
- [ ] Obtain separate release authorization before production deploy, webhook change or live user traffic.

Until these conditions are met, the adapter CI proves the local component contracts only; it is not production acceptance.
