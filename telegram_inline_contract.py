"""Versioned compatibility adapter for Telegram Inline Query updates.

EL_AI owns live Telegram transport and answer delivery. This module only converts
an incoming Bot API update into the stable payload consumed by adapter/parity tests.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass


class TelegramInlineContractError(ValueError):
    """Raised when an inline query cannot satisfy the versioned contract."""


@dataclass(frozen=True, slots=True)
class TelegramInlineQuery:
    update_id: int
    query_id: str
    telegram_user_id: int
    query: str
    offset: str

    def to_contract(self) -> dict[str, object]:
        return {
            "contract_version": "telegram-inline-query.v1",
            "event_type": "inline_query",
            **asdict(self),
        }


def normalize_inline_query_update(
    update: Mapping[str, object],
) -> TelegramInlineQuery | None:
    """Normalize one update, returning None when it is not an inline query."""
    if not isinstance(update, Mapping):
        raise TelegramInlineContractError("Telegram update must be a mapping")
    if "inline_query" not in update:
        return None

    update_id = update.get("update_id")
    value = update.get("inline_query")
    if (
        isinstance(update_id, bool)
        or not isinstance(update_id, int)
        or not 0 <= update_id <= (1 << 63) - 1
        or not isinstance(value, Mapping)
    ):
        raise TelegramInlineContractError("Telegram inline update envelope is invalid")

    query_id = value.get("id")
    sender = value.get("from")
    query = value.get("query")
    offset = value.get("offset", "")
    user_id = sender.get("id") if isinstance(sender, Mapping) else None

    if (
        not isinstance(query_id, str)
        or not 1 <= len(query_id) <= 256
        or query_id != query_id.strip()
        or any(character.isspace() for character in query_id)
        or isinstance(user_id, bool)
        or not isinstance(user_id, int)
        or not 1 <= user_id <= (1 << 53) - 1
        or not isinstance(query, str)
        or len(query) > 256
        or any(ord(character) < 32 or ord(character) == 127 for character in query)
        or not isinstance(offset, str)
    ):
        raise TelegramInlineContractError("Telegram inline query fields are invalid")
    try:
        if len(offset.encode("utf-8")) > 64:
            raise TelegramInlineContractError("Telegram inline offset is too long")
    except UnicodeEncodeError as exc:
        raise TelegramInlineContractError("Telegram inline offset is invalid") from exc

    return TelegramInlineQuery(
        update_id=update_id,
        query_id=query_id,
        telegram_user_id=user_id,
        query=query,
        offset=offset,
    )
