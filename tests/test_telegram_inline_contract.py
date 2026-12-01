import json
import unittest
from pathlib import Path

from telegram_inline_contract import (
    TelegramInlineContractError,
    normalize_inline_query_update,
)


class TelegramInlineContractTests(unittest.TestCase):
    def test_normalizes_inline_query_to_versioned_contract_and_drops_extra_fields(self):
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
        self.assertIsNotNone(event)
        self.assertEqual(event.to_contract(), {
            "contract_version": "telegram-inline-query.v1",
            "event_type": "inline_query",
            "update_id": 41,
            "query_id": "inline-41",
            "telegram_user_id": 123456,
            "query": "سلام دنیا",
            "offset": "",
        })

    def test_non_inline_update_returns_none(self):
        self.assertIsNone(normalize_inline_query_update({"update_id": 1, "message": {}}))

    def test_registered_schema_matches_the_versioned_contract(self):
        root = Path(__file__).parents[1]
        manifest = json.loads((root / "capability-contract.json").read_text(encoding="utf-8"))
        schema_path = root / manifest["inline_query_contract"]
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        self.assertEqual(
            schema["properties"]["contract_version"]["const"],
            "telegram-inline-query.v1",
        )
        self.assertEqual(
            schema["properties"]["event_type"]["const"],
            "inline_query",
        )

    def test_rejects_malformed_inline_contract_inputs(self):
        invalid_updates = [
            {},
            {"update_id": True, "inline_query": {}},
            {"update_id": 2, "inline_query": None},
            {"update_id": 2, "inline_query": {"id": "", "from": {"id": 1}, "query": "x"}},
            {"update_id": 2, "inline_query": {"id": "x", "from": {"id": True}, "query": "x"}},
            {"update_id": 2, "inline_query": {"id": "x", "from": {"id": 1}, "query": "x" * 257}},
            {"update_id": 2, "inline_query": {"id": "x", "from": {"id": 1}, "query": "bad\\x00query"}},
            {"update_id": 2, "inline_query": {"id": "x", "from": {"id": 1}, "query": "ok", "offset": "x" * 65}},
        ]
        for update in invalid_updates:
            with self.subTest(update=update):
                with self.assertRaises(TelegramInlineContractError):
                    normalize_inline_query_update(update)


if __name__ == "__main__":
    unittest.main()
