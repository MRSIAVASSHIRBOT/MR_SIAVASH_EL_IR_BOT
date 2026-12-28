from __future__ import annotations

import json
import unittest

from adapters.telegram_business import (
    BUSINESS_CONNECTION_VERSION,
    normalize_business_connection,
    normalize_business_message,
)
from adapters.toolkit import AdapterError


class TelegramBusinessContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.owner_id = 123456789
        self.customer_id = 222222222
        self.raw_connection_id = "private-business-connection-reference"
        self.connection = normalize_business_connection(
            {
                "business_connection": {
                    "id": self.raw_connection_id,
                    "user": {"id": self.owner_id},
                    "is_enabled": True,
                    "rights": {"can_read_messages": True, "can_reply": True},
                }
            },
            owner_user_id=self.owner_id,
        )

    def update(self, **overrides):
        message = {
            "business_connection_id": self.raw_connection_id,
            "chat": {"id": self.customer_id, "type": "private"},
            "from": {"id": self.customer_id, "is_bot": False},
            "message_id": 41,
            "text": "سلام",
        }
        message.update(overrides)
        return {"update_id": 9001, "business_message": message}

    def test_connection_is_owner_scoped_and_raw_id_is_hashed(self) -> None:
        self.assertEqual(self.connection["contract_version"], BUSINESS_CONNECTION_VERSION)
        self.assertEqual(len(self.connection["connection_ref"]), 64)
        self.assertNotEqual(self.connection["connection_ref"], self.raw_connection_id)
        with self.assertRaises(AdapterError):
            normalize_business_connection(
                {"business_connection": {
                    "id": self.raw_connection_id,
                    "user": {"id": 999},
                    "is_enabled": True,
                    "rights": {"can_read_messages": True, "can_reply": True},
                }},
                owner_user_id=self.owner_id,
            )

    def test_customer_message_uses_distinct_actor_and_owner_fields(self) -> None:
        result = normalize_business_message(
            self.update(),
            owner_user_id=self.owner_id,
            allowed_chat_ids={self.customer_id},
            connection_state=self.connection,
        )
        self.assertEqual(result["owner_user_id"], self.owner_id)
        self.assertEqual(result["actor"]["user_id"], self.customer_id)
        self.assertEqual(result["conversation"]["chat_id"], self.customer_id)
        self.assertNotIn(self.raw_connection_id, json.dumps(result))
        self.assertEqual(result["message"]["text"], "سلام")

    def test_business_message_fails_closed_for_wrong_scope_or_rights(self) -> None:
        for allowed, state, update in (
            ({999}, self.connection, self.update()),
            ({self.customer_id}, {**self.connection, "can_reply": False}, self.update()),
            ({self.customer_id}, self.connection, self.update(chat={"id": self.customer_id, "type": "group"})),
            ({self.customer_id}, self.connection, self.update(**{"from": {"id": self.owner_id, "is_bot": False}})),
            ({self.customer_id}, self.connection, self.update(text=None)),
        ):
            with self.subTest(update=update), self.assertRaises(AdapterError):
                normalize_business_message(
                    update,
                    owner_user_id=self.owner_id,
                    allowed_chat_ids=allowed,
                    connection_state=state,
                )

    def test_connection_mismatch_and_empty_allowlist_are_rejected(self) -> None:
        wrong = self.update(business_connection_id="another-connection")
        with self.assertRaises(AdapterError):
            normalize_business_message(
                wrong,
                owner_user_id=self.owner_id,
                allowed_chat_ids={self.customer_id},
                connection_state=self.connection,
            )
        with self.assertRaises(AdapterError):
            normalize_business_message(
                self.update(),
                owner_user_id=self.owner_id,
                allowed_chat_ids=set(),
                connection_state=self.connection,
            )


if __name__ == "__main__":
    unittest.main()
