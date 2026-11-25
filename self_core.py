"""Disabled compatibility boundary for the unreviewed Telegram user-session engine.

The retired implementation used a Telegram user-account session, persisted the
session string in a local SQLite database, inspected account authorizations,
and automated incoming-message actions. That functionality is outside the
supported owner-scoped Bot API + Cloudflare Worker + Bridge architecture.

This module intentionally has no third-party imports, filesystem effects,
network effects, database initialization, or background tasks. Keep historical
source only in Git history; do not restore or enable it before a separate
privacy, authorization, and secret-storage review.
"""

from __future__ import annotations


class SelfCoreDisabledError(RuntimeError):
    """Raised when an application attempts to activate the retired userbot."""


_ENGINE = None


def build_engine(*_args: object, **_kwargs: object) -> None:
    """Fail closed instead of creating a Telegram user-account session."""
    raise SelfCoreDisabledError(
        "The Telegram user-session engine is disabled. "
        "Use the owner-scoped Bot API and Cloudflare Bridge runtime."
    )


def get_engine() -> None:
    """Return no engine; the legacy user-session runtime is not available."""
    return None
