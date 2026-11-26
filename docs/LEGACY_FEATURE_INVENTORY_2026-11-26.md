# Legacy Capability Inventory — MR_SIAVASH_EL_IR_BOT

**Inventory version:** 1  
**Review date:** 2026-11-26  
**Source branch:** `main`  
**Source commit reviewed:** `b74fcbf6b46b5c740668ab58aaa197a489cca67a`  
**Status:** Source-level inventory; runtime behavior and full feature-parity tests remain pending.  
**Purpose:** Preserve existing behavior before migration into PAIOS / MR_SIAVASH_EL_AI.

> This document records what exists in source. It does not claim every feature is operational, tested, or currently deployed. No runtime code, credentials, databases, webhook, D1 resource or secret was changed for this inventory.

## 1. Product and migration role

The repository is a **legacy capability source plus transitional Telegram edge/queue implementation**. It is not intended to become a fifth long-term AI product beside HUB, EL_AI, EL_AGENT and the public Website.

Canonical destination boundaries:
- EL_AI owns Telegram/Business interaction, channel identity, normalized messages, conversation routing and user-facing replies.
- HUB owns durable cross-product tasks/workflows, canonical model/tool routing, shared private memory, permissions, approvals and evidence.
- EL_AGENT owns independent Windows/Android device execution.
- Website owns public UX and public Gateway.
- The Cloudflare Worker/D1 Bridge may remain a transitional edge adapter while its transport and delivery features are needed.

The three protected Python files are feature sources:
- `MR_SIAVASH_EL_IR_BOT.py`
- `self_core.py`
- `ai_router.py`

No non-bug feature from these files may be deleted or silently removed during migration. A replacement must demonstrate behavior parity before an old implementation is retired.

## 2. Source snapshot

| File | Source size | Current role |
|---|---:|---|
| `MR_SIAVASH_EL_IR_BOT.py` | 1,863 lines / 92.8 KB | Main legacy bot application and many inline features |
| `self_core.py` | 432 lines / 16.3 KB | Custom Telethon account engine, rules and local state |
| `ai_router.py` | 260 lines / 11.9 KB | Multi-provider model routing, per-chat overrides and statistics |
| `cloudflare/worker.js` | 1,006 lines / 54.0 KB | Telegram webhook ingress, durable queue, delivery state and signed Bridge |
| `bridge.py` | 682 lines / 27.5 KB | Older local Worker-to-Hub Bridge implementation |
| `bot.py` | 272 lines / 10.4 KB | Separate minimal Bot API application; not the main monolith |
| `bot_server.py` | 29 lines / 0.8 KB | Inert legacy entrypoint guard; README and tests say no server starts |

The main file imports `ai_router.AIRouter` and `Provider`. It defines an additional inline `SelfEngine`; the separate `self_core.py` defines its own `SelfEngine`. The main entrypoint does not import the separate module in the reviewed source. Their relationship and any local usage need a parity review before consolidation.

## 3. Protected feature inventory

### 3.1 Main application: configuration, storage and lifecycle

Source areas: lines 1–177, 1829–1863.

- Reads local `SIA.env` into an internal configuration mapping and overlays process environment variables.
- Configures Bot API token, administrator IDs, owner display name, webhook URL/port/secret and optional proxy.
- Creates `data/` subdirectories for library, breach-related records, logs, plugins and backups.
- Initializes SQLite databases for bot data and the separate inline self engine.
- Uses a rotating log file and shutdown hooks.
- Loads optional plugins from `data/plugins` and invokes their `register(bot, db, ai_ask)` function.
- Supports Bot API long polling and contains webhook configuration code.
- The current `run_polling()` calls `delete_webhook(drop_pending_updates=True)`; the main routine also attempts `set_webhook()` immediately before calling it. This lifecycle conflict must be fixed and tested before choosing the final runtime mode. Do not run it against a live token as part of a code audit.

### 3.2 AI conversation and provider administration

Source areas: lines 178–208 and 703–935; `ai_router.py`.

- AI response cache with five-minute expiry.
- Per-user recent conversation history and a small user memory record in SQLite.
- Configurable system prompt/personality presets.
- FAQ matching with hit counters.
- AI provider dashboard and status display.
- Provider add/remove, enable/disable, priority ordering, model and API-key configuration flows.
- Provider connectivity tests, local model discovery, health state and aggregate statistics.
- Per-chat provider override storage.
- Provider configuration export/import.
- Supported provider families in `ai_router.py`: Ollama, OpenAI-compatible endpoints (including local endpoints), Hugging Face and Pollinations; defaults also include Groq, OpenRouter and Together.
- Routing uses provider priorities and health observations; the current router can fall back across enabled providers.
- The router tracks call/success/failure counts, elapsed time, recent fallback history and normalized status output.

**Observed integration gaps to test/fix:**
- `ai_ask(prompt, system, max_tokens, temp)` currently calls `AI.ask(prompt, system)` without forwarding `max_tokens`, `temp` or `chat_id`. Therefore the public chat path does not apply the full caller-supplied generation settings or the saved per-chat override.
- `ai_router.py` reads provider keys from `os.environ` when creating defaults, while the monolith's `SIA.env` loader populates `CFG` rather than the process environment. The two configuration paths are not unified.
- `AI.export_config()` and its Telegram export handler serialize provider objects including their `api_key` fields. This behavior is recorded for migration and test planning; no secrets were read or exported during this review.

### 3.3 Voice and conversational input

Source areas: lines 209–220, 653–690.

- Voice/audio message handlers download voice/audio and request transcription through Groq Whisper.
- The transcription result is returned to the user and, for private chat, can be passed into the AI chat flow.
- Plain private text messages have FAQ, away-message and AI response paths.
- Rate-limit state is recorded per action.
- Voice transcription checks `os.environ.get("GROQ_API_KEY")` before later falling back to `cfg("GROQ_API_KEY")`; the preliminary check can prevent a key loaded only into `CFG` from being used.

### 3.4 Telegram Business (legacy implementation)

Source areas: lines 384–415 and 1728–1752; polling allowlist at lines 1832–1833.

Existing behavior:
- `biz_on()` reads `business_enabled` with a default of `"1"`, so the default is enabled when the setting has never been stored.
- `biz_conn()` receives connection updates and records the connection's user and `is_enabled` flag in an in-memory `BIZ` dictionary.
- `biz_msg()` accepts text messages with a `business_connection_id`, then tries FAQ, away message and `ai_chat`.
- `biz_send()` replies using the corresponding `business_connection_id`.
- The legacy long-polling request includes `business_connection` and `business_message`.
- A Telegram admin panel exposes Business status, toggle and current connection listing.

Known limits:
- The legacy Business path requires `m.text`; media/caption/file inputs are not handled in this path.
- The `BIZ` connection cache is process-local and is not a durable connection-state store.
- The path is coupled to the old monolithic Telebot application and is not the EL_AI Bridge consumer.
- The current Cloudflare Worker registers only `allowed_updates: ["message"]`, so its webhook route does not currently deliver Business updates to the queue.
- The Worker message parser and EL_AI update parser currently handle regular `message` updates; Business update variants need a versioned normalized envelope and consumer path.
- EL_AI's existing Bridge job handler is owner-command-oriented. A Business customer must not be misclassified as the owner. The future design should reuse command interpretation and the agent runtime while supplying a Business actor context and an explicitly configured Business capability set.

**Acceptance target:** Business connection enable/disable and rights are reconciled; text and media/caption messages enter EL_AI; the correct Business connection is used for replies; and each customer conversation has isolated context. A real Telegram Business account round-trip is required before calling it complete.

### 3.5 Inline self-account functionality in main file

Source areas: lines 223–383, 1644–1727.

- Inline Telethon `SelfEngine` and event loop lifecycle.
- Account login and session status.
- Admin prompt handoff/response mechanism.
- Message send helper and send-rate/flood gate.
- Incoming message rules and account activity.
- Rule/session panel actions.
- This is a separate implementation from `self_core.py` and must be mapped before merging, removing or substituting either engine.

### 3.6 Data, library and user workflows

Source areas: SQLite schema lines 135–169 and handlers from lines 528–640, 1445–1634, 1753–1810.

Observed feature families:
- User registration and basic activity records.
- Owner/admin commands including start, identity, ping, uptime, status, diagnostics and backup.
- Support tickets and admin replies.
- User ban/unban and away/back messages.
- FAQ records, matching and hit counters.
- Searchable content library with uploads, viewing, likes and usage counts.
- Document and image analysis workflows (including the DeepEye-style upload path).
- Text/image utility flows and QR-related functionality.
- Scheduled message capsules with a background dispatch loop.
- Admin dashboard and database/status summary.
- Network and defensive diagnostic menus.
- Optional extensions/plugins.

The source contains additional specialty tools; their full input/output behavior and intended use must be documented by dedicated tests and module-level reviews before migration. This inventory deliberately avoids redefining or removing these features.

### 3.7 `self_core.py` custom engine

Source size: 432 lines.

Existing classes and capabilities:
- `SelfConfig`: API identity, Telethon session, DB path, administrator list and send/flood settings.
- `FloodGate`: token-based message pacing and wait handling.
- `SelfDB`: SQLite persistence for self configuration and account rules/state.
- `RuleEngine`: configurable exact, contains, starts-with and regex rules with priority and per-user cooldowns.
- `SelfEngine`: dedicated event loop/thread, Telethon connection/login, status, incoming-message handling and admin prompt handoff.
- Account-level local records: rules, enemies, mutes, saved chats and schedules.
- Incoming message behavior includes self-message suppression, account enable/disable, enemy/mute records, AFK responses, custom rules and AI fallback.
- Panel operations include sending a message and listing Telegram account authorizations/session metadata.

**Preservation rule:** This module is customized. Migration work may extract interfaces and add tests, but must not remove or impose new product-level restrictions on its non-bug behavior without explicit owner approval.

### 3.8 `ai_router.py` provider engine

Source size: 260 lines.

- `Provider` dataclass stores name, kind, endpoint, model, API key, enabled flag, priority, timeout, token and temperature settings, headers and extra body options.
- Provider configuration persistence to `data/ai_providers.json`.
- Per-chat overrides persisted to `data/ai_overrides.json`.
- Local provider discovery, availability/health state and priority ordering.
- Provider-specific request adapters and common `ask()` entrypoint.
- Fallback history, health status, latency and success/failure statistics.
- Test-one-provider and provider-status reporting.
- Import/export of provider configuration.

This is migration input for the canonical HUB Model Gateway. It is not permission to silently discard provider-specific behavior or the admin UX.

## 4. Legacy edge and bridge components

### Cloudflare Worker and D1 queue

The Worker currently owns webhook ingress, encrypted queued payloads, update/job leasing, retry and delivery-attempt accounting, ambiguous delivery outcomes, signed pull/complete Bridge endpoints, scheduled cleanup and operator review flows.

Current Business/media gap in source:
- webhook registration requests only `message`;
- `handleTelegramMessage()` only consumes `update.message`;
- media detection explicitly responds that media processing is not yet active and does not forward the file;
- queue payloads are currently shaped around owner commands/status/tasks.

The edge implementation has significant durable-delivery behavior. It must not be removed merely because the old monolithic Bot API entrypoint is being retired.

### `bridge.py`

This is documented as an older local Worker-to-Hub Bridge compatibility path. It includes URL/configuration handling, request signing, credential storage, Hub pairing/session requests, Worker job pull/complete and metrics. The current recommended EL_AI consumer is `src/el_ai/telegram/bridge.py` in the EL_AI repository. Retire the legacy Bridge only after compatibility and deployment references are checked.

## 5. Entry-point retirement candidates

### `bot_server.py`

- Current file is a short inert guard.
- `tests/test_legacy_entrypoint.py` verifies direct execution exits with status 2 and import has no side effects.
- README states it is disabled and no longer starts a server.
- Candidate for removal once its guard-only behavior and history are no longer required; it is not the main runtime.

### `bot.py`

- Separate 272-line Telegram Bot API mini-application with its own Config, API client, onboarding/identity/status command path and allowlist.
- `tests/test_bot.py` currently tests this separate program.
- Its user-facing onboarding and status behavior overlaps the monolith's commands, but it is not imported by the main monolith.
- Candidate for retirement after the monolith/EL_AI parity matrix proves the required behaviors are already available elsewhere. Preserve the Git history; do not carry two competing entrypoints into the target runtime.

### Main entrypoint

`MR_SIAVASH_EL_IR_BOT.py` is the current legacy monolithic runtime entrypoint. Its behavior should be decomposed into channel adapters, application services and domain modules only after baseline tests exist.

## 6. Dependency and packaging inventory

Current `requirements.txt`:
- `keyring>=25.7.0,<27`

Current `requirementss.txt`:
- `pyTelegramBotAPI>=4.23.0`
- `requests>=2.31.0`
- `httpx>=0.27.0`
- `Pillow>=10.0.0`
- `beautifulsoup4>=4.12.0`
- `numpy>=1.24.0`
- `scipy>=1.11.0`
- `qrcode[pil]>=7.4.0`
- `jdatetime>=4.1.0`
- `flask>=3.0.0`
- `telethon>=1.36.0`
- `groq>=0.9.0`

Packaging observations:
- Dockerfile installs `requirements.txt`, so the mandatory Telebot/requests/Telethon dependencies listed only in `requirementss.txt` are not installed by the current container build.
- Dockerfile command now points to `MR_SIAVASH_EL_IR_BOT.py`, matching the renamed main file.
- Dockerfile health check and Compose port mapping target port 8080. The reviewed main entrypoint does not call `Flask.run()` or create a local HTTP listener; this health check needs to be removed or replaced after the final runtime shape is chosen.
- Optional imports in the monolith include PDF, DOCX, XLSX, DNS, WHOIS, QR decode and PDF creation packages. The final dependency manifest must classify each as core or an optional feature extra, based on feature parity rather than arbitrary minimization.

The owner authorized consolidating `requirementss.txt` into `requirements.txt` and deleting the duplicate file after validation. This inventory records the inputs; it does not perform that mutation.

## 7. Existing automated-test coverage and gaps

Current CI workflow `.github/workflows/tests.yml`:
- Python matrix 3.11/3.12.
- Compiles `bot.py`, `bot_server.py`, `bridge.py`, scripts and tests.
- Ruff checks `bot.py`, `bridge.py`, scripts and tests.
- Runs unit tests in `tests/`.
- Runs dependency audit against `requirements.txt`.
- Runs Cloudflare Worker tests with Node.js 22.

Important gap:
- The workflow does not currently compile/lint the protected monolithic `MR_SIAVASH_EL_IR_BOT.py`, `self_core.py` or `ai_router.py`.
- The current tests include a mini-bot suite, inert-entrypoint tests, Bridge/Worker and D1 migration tests, but no dedicated behavior-parity suite was found for the 1,863-line monolith, `self_core.py` or `ai_router.py`.

This is a test-coverage statement, not a claim that the existing code fails.

## 8. Migration map

| Existing capability | Target owner | Migration direction |
|---|---|---|
| Telegram normal/Business transport and update lifecycle | EL_AI + transitional edge adapter | Normalize updates and attachments; keep edge delivery separate |
| Business connection registry and customer context | EL_AI | Durable connection lifecycle and distinct Business conversation context |
| AI provider/model inventory and routing | HUB Model Gateway; EL_AI adapter | Preserve legacy provider semantics and map them into capability-based routing |
| Conversation/command interpretation | EL_AI | Shared interpreter with actor-specific capability context |
| Durable tasks, tool registry, memory and approvals | HUB | Reuse existing HUB services; do not duplicate in legacy bot |
| Local Telethon/self-account features | EL_AI or dedicated adapter after parity review | Preserve `self_core.py` behavior and account-specific workflows |
| Media intake/transcription/document analysis | EL_AI channel adapter + HUB capability workers | Normalize AttachmentRef/ArtifactRef and route to existing processors |
| Library, scheduled capsules and support/admin workflows | HUB/EL_AI based on ownership | Map each workflow individually; do not delete silently |
| Device capabilities | EL_AGENT | Invoke through a versioned device capability contract when integrated |
| Old SQLite conversation state | Export/migration service | Preview → portable export → integrity verification → user-confirmed deletion |
| Cloudflare webhook/delivery state | Transitional Telegram edge | Keep until replacement demonstrates delivery parity |
| `bot.py` / `bot_server.py` | Retired after parity | Deactivate/remove only when references and required features are verified |

## 9. First verification backlog

1. Add non-invasive tests for the existing `ai_router.py` public behavior: provider inventory, priority, overrides, fallback and statistics.
2. Add tests for the customized `self_core.py`: DB schema behavior, rule matching, cooldowns, status and engine lifecycle with mocked Telethon boundaries.
3. Create a feature/command matrix for the monolith and extract testable application services without importing or starting the entire Bot API runtime.
4. Extend CI to compile/lint the three protected source files and run their dedicated tests.
5. Reconcile the `SIA.env` configuration source so components receive the same configuration object; keep the local secret file outside Git.
6. Correct the conflicting webhook/polling lifecycle and test it using a mock Bot API; do not perform a live webhook operation during tests.
7. Define the Business connection/update envelope and EL_AI consumer contract before changing the Worker or production D1.
8. Merge dependency inputs into the canonical manifest only after clean-install checks and optional-feature classification.
9. Run feature-parity tests before deactivating or deleting `bot.py` and `bot_server.py`.
10. Design SQLite export and authentication re-link separately; no database deletion is part of this inventory.

## 10. Definition of inventory completion

This v1 document is the source-level capability map. P0 is complete only after:
- every protected command/feature has a traceable behavior test or explicit manual acceptance procedure;
- the monolith's remaining feature handlers have been mapped to target module owners;
- local/runtime assumptions are verified or marked unknown;
- the old entrypoints and edge components have explicit retirement/retention decisions;
- no unclassified feature is removed during migration.
