# Privacy and Authorization Review Gates

Status: **read-only findings; no feature removal or behavior change in this document.**

Reviewed source:
- `MR_SIAVASH_EL_IR_BOT` (extensionless main file), current branch base snapshot.
- `self_core.py`
- Existing `docs/PRIVACY_AUTHORIZATION_BOUNDARIES.md`
- Existing open repository issue #1.

The protected source files were not edited by this review. No feature was deleted, disabled, or renamed. The observations below are release gates for owner review, not a conclusion that data was actually collected or that an unsafe path is currently running.

## Observed data and processing paths

### Local breach-database lookup

The monolithic source defines `breach_dbs()` and `breach_search()`. The latter scans SQLite database files under the configured breach-data directory, queries a `people` table, and supports exact matching on fields including `national_code`, `card_no`, `mobile`, and `account_number`. The `_exec_breach` executor formats returned name, national identifier, mobile, and card fields for a Telegram response.

This path can expose highly sensitive personal and financial information. Before it is enabled or exposed to any non-owner context, the owner must confirm the dataset's lawful provenance, the affected persons' authorization/consent where required, access restrictions, and retention/deletion rules.

### File inspection and sensitive-value detection

The `deepeye()` path can extract text from documents and spreadsheets, inspect selected image metadata, and search extracted text for patterns associated with national identifiers, payment cards, phone numbers, email addresses, API tokens, JWTs, and private-key headers. It then calls `ai_ask()` with an excerpt of the extracted text when text is available.

This creates a possible data-egress boundary: the destination and provider behavior depend on the active AI configuration. Before use on private files, document the provider, data location, retention, training/processing terms, and whether the user explicitly approved remote processing. Default behavior should remain local or disabled until that decision is made.

### Text profiling

The `whisper_analyze()` function calculates basic writing statistics and passes a text excerpt to an AI prompt requesting inferences about personality, probable gender, and psychological state.

This is sensitive personal inference. It must not be applied to third-party messages or uploaded text without an appropriate lawful basis and explicit, informed authorization. The current review does not authorize such profiling or any expansion of this capability.

### Self Core chat scope and AI fallback

In `SelfEngine.on_incoming()`, the default for `ai_fallback` is `true`. The handler checks that a message is private, but the inspected path does not consult the `self_saved_chats` table before running rules, AFK responses, or the optional `ai_fn`. If this engine is started with an AI callback, private messages outside a separately enforced allowlist could be sent to that callback.

This behavior was not changed because it is an existing feature in the protected Self Core file. Before connecting the engine to a real account or remote AI provider, the owner must decide whether an explicit per-chat allowlist and an explicit AI-fallback opt-in are required. No default or feature was changed by this review.

### Network and security utilities

The source contains network reconnaissance and security-analysis executors, including DNS, GeoIP, subdomain, port, directory, header, SSL, CVE, and credential-pattern utilities. Their presence alone does not establish misuse. Before enabling them, restrict operation to systems the owner controls or is explicitly authorized to assess, add target-scope validation, and preserve auditable operation logs without sensitive payloads.

## Required gates before public release or broader automation

1. Inventory every data source, field, destination, external provider, and subprocess/network boundary.
2. Separate owner-only tools from Business Bot/public-chat features. Business messages must not reach breach lookup, profiling, credential extraction, or privileged Hub commands.
3. Require explicit per-feature and per-chat authorization for any processing of third-party messages or files.
4. Establish data minimization, encryption, retention, deletion, access control, and audit requirements.
5. Add tests proving that unauthorized users, chats, files, and targets cannot reach restricted handlers.
6. Verify that secrets, tokens, session strings, private documents, identifiers, and message bodies do not enter logs or public responses.
7. Reopen and resolve issue #1 only after the source-level review, privacy policy, and isolated synthetic acceptance evidence are complete.

## Explicit preservation statement

This review does **not** request or perform deletion of any existing feature. The owner explicitly marked `MR_SIAVASH_EL_IR_BOT` and `self_core.py` as protected work. Any non-bug feature removal or permanent disabling requires the owner's separate approval. Until then, this document records the risk and the required decision without modifying those files.

## Verification limits

This was a source-level review of repository files. It did not inspect local databases, actual user records, private files, Cloudflare secret values, live message contents, or third-party systems. It did not prove whether each executor is wired into the current running process. It did not perform a production deployment or live Telegram test.
