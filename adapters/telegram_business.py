"""Strict Telegram Business update normalizers for EL_AI integration."""

from __future__ import annotations

import hashlib
from typing import Any

from .toolkit import AdapterError

BUSINESS_CONNECTION_VERSION = "telegram-business-connection.v1"
BUSINESS_MESSAGE_VERSION = "telegram-business-message.v1"


def _positive_id(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise AdapterError(f"{label} must be a positive integer")
    return value


def normalize_business_connection(update: dict[str, Any], *, owner_user_id: int) -> dict[str, Any]:
    """Normalize an owner-authorized Business connection without returning its raw ID."""
    owner_user_id = _positive_id(owner_user_id, "owner_user_id")
    connection = update.get("business_connection") if isinstance(update, dict) else None
    if not isinstance(connection, dict):
        raise AdapterError("Business connection update is missing")
    raw_id = connection.get("id")
    if not isinstance(raw_id, str) or not raw_id or len(raw_id) > 256:
        raise AdapterError("Business connection ID is invalid")
    actor = connection.get("user")
    if not isinstance(actor, dict) or actor.get("id") != owner_user_id:
        raise AdapterError("Business connection does not belong to the configured owner")
    rights = connection.get("rights")
    if not isinstance(rights, dict):
        rights = {}
    enabled = connection.get("is_enabled")
    if not isinstance(enabled, bool):
        raise AdapterError("Business connection enabled state is invalid")
    return {
        "contract_version": BUSINESS_CONNECTION_VERSION,
        "connection_ref": hashlib.sha256(raw_id.encode("utf-8")).hexdigest(),
        "owner_user_id": owner_user_id,
        "is_enabled": enabled,
        "can_read_messages": rights.get("can_read_messages") is True,
        "can_reply": rights.get("can_reply") is True,
    }


def normalize_business_message(
    update: dict[str, Any],
    *,
    owner_user_id: int,
    allowed_chat_ids: set[int] | frozenset[int],
    connection_state: dict[str, Any],
) -> dict[str, Any]:
    """Create a minimal, customer-scoped Business event for the canonical runtime."""
    owner_user_id = _positive_id(owner_user_id, "owner_user_id")
    if not isinstance(allowed_chat_ids, (set, frozenset)) or not allowed_chat_ids:
        raise AdapterError("An explicit Business chat allowlist is required")
    if any(isinstance(item, bool) or not isinstance(item, int) or item <= 0 for item in allowed_chat_ids):
        raise AdapterError("Business chat allowlist contains an invalid ID")
    if not isinstance(connection_state, dict) or connection_state.get("contract_version") != BUSINESS_CONNECTION_VERSION:
        raise AdapterError("A trusted normalized Business connection is required")
    if (
        connection_state.get("owner_user_id") != owner_user_id
        or connection_state.get("is_enabled") is not True
        or connection_state.get("can_read_messages") is not True
        or connection_state.get("can_reply") is not True
    ):
        raise AdapterError("Business connection is disabled or lacks required rights")

    message = update.get("business_message") if isinstance(update, dict) else None
    if not isinstance(message, dict):
        raise AdapterError("Business message update is missing")
    connection_id = message.get("business_connection_id")
    if not isinstance(connection_id, str) or not connection_id or len(connection_id) > 256:
        raise AdapterError("Business message connection reference is invalid")
    connection_ref = hashlib.sha256(connection_id.encode("utf-8")).hexdigest()
    if connection_ref != connection_state.get("connection_ref"):
        raise AdapterError("Business message connection does not match the authorized connection")

    chat = message.get("chat")
    actor = message.get("from")
    if not isinstance(chat, dict) or chat.get("type") != "private":
        raise AdapterError("Only private Business conversations are supported")
    if not isinstance(actor, dict) or actor.get("is_bot") is True:
        raise AdapterError("Business sender is invalid")
    chat_id = _positive_id(chat.get("id"), "chat_id")
    actor_id = _positive_id(actor.get("id"), "actor_user_id")
    if chat_id != actor_id or actor_id == owner_user_id or chat_id not in allowed_chat_ids:
        raise AdapterError("Business customer is outside the configured chat scope")

    text = message.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > 4096:
        raise AdapterError("Only non-empty text Business messages up to 4096 characters are supported")
    update_id = _positive_id(update.get("update_id"), "update_id")
    message_id = _positive_id(message.get("message_id"), "message_id")

    return {
        "contract_version": BUSINESS_MESSAGE_VERSION,
        "event_type": "business_message",
        "update_id": update_id,
        "owner_user_id": owner_user_id,
        "actor": {"user_id": actor_id, "is_bot": False},
        "conversation": {
            "chat_id": chat_id,
            "chat_type": "private",
            "connection_ref": connection_ref,
        },
        "message": {"message_id": message_id, "text": text},
    }
