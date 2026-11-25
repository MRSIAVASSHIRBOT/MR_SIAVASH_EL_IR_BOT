# Disabled Telegram user-session engine

## Status

The top-level `self_core.py` module is an inert compatibility guard. It is not
part of the supported runtime and must not be re-enabled without a separate
privacy, authorization, and credential-storage review.

## Reason for disabling

The retired implementation introduced a Telegram user-account session path
separate from the supported Bot API webhook and owner-scoped Bridge. Source
review found that it could:

- persist a Telegram user-session string in a local SQLite configuration row;
- subscribe to incoming messages and perform automated message actions;
- block users or delete group messages based on a locally stored list;
- query account authorization metadata, including device, platform, country,
  and IP address, and relay that data through a bot message.

The previous implementation had no complete, documented consent model,
least-privilege review, or protected session-storage boundary in this repository.
The current supported bot does not require a Telegram user-account session.

## Current behavior

- Importing `self_core` performs no network, filesystem, database, or dependency
  loading side effects.
- `get_engine()` returns `None`.
- `build_engine(...)` raises `SelfCoreDisabledError` before initializing any
  client or storage.
- The former implementation is retained only in Git history.
- The supported runtime remains the private-chat, owner-scoped Telegram Bot API
  path through Cloudflare Worker and the authenticated Bridge.

## Re-enable gate

Do not restore this module based only on a feature request. A separate review
must first establish a clear user-facing purpose, informed consent, minimum
required data, explicit owner authorization, protected credential storage,
access and retention controls, and tests for denial and deletion. Account
session inspection, covert monitoring, biometric processing, credential
collection, and sensitive-trait profiling are out of scope.

No Telegram session, user message, account authorization record, remote D1
database, Worker secret, webhook, or production deployment was accessed or
changed by this source-level remediation.
