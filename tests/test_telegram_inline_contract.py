from __future__ import annotations

import pytest

from telegram_inline_contract import (
    TelegramInlineContractError,
    normalize_inline_query_update,
)


def test_normalizes_inline_query_to_versioned_contract_and_drops_extra_fields():
    event = normalize_inline_query_update({
        "update_id": 41,
        "inline_query": {
            "id": "inline-41",
            "from": {"id": 123456, "username": "ignored"},
            "query": "سلام دنیا",
            "offset": "",
            "chat_type": "group",
            "location": {"latitude": 51.0, "longitude": 9.0},
        },
    })
    assert event is not None
    assert event.to_contract() == {
        "contract_version": "telegram-inline-query.v1",
        "event_type": "inline_query",
        "update_id": 41,
        "query_id": "inline-41",
        "telegram_user_id": 123456,
        "query": "سلام دنیا",
        "offset": "",
    }


def test_non_inline_update_returns_none():
    assert normalize_inline_query_update({"update_id": 1, "message": {}}) is None


@pytest.mark.parametrize(
    "update",
    [
        {},
        {"update_id": True, "inline_query": {}},
        {"update_id": 2, "inline_query": None},
        {"update_id": 2, "inline_query": {"id": "", "from": {"id": 1}, "query": "x"}},
        {"update_id": 2, "inline_query": {"id": "x", "from": {"id": True}, "query": "x"}},
        {"update_id": 2, "inline_query": {"id": "x", "from": {"id": 1}, "query": "x" * 257}},
        {"update_id": 2, "inline_query": {"id": "x", "from": {"id": 1}, "query": "bad\\x00query"}},
        {"update_id": 2, "inline_query": {"id": "x", "from": {"id": 1}, "query": "ok", "offset": "x" * 65}},
    ],
)
def test_rejects_malformed_inline_contract_input(update):
    with pytest.raises(TelegramInlineContractError):
        normalize_inline_query_update(update)
