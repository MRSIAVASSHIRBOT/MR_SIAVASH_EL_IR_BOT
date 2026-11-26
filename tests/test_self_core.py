from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from self_core import FloodGate, RuleEngine, SelfConfig, SelfDB, SelfEngine, safe_calc


class SelfCoreBaselineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp_dir.name) / "self.db")
        self.db = SelfDB(self.db_path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_database_configuration_and_flags_persist(self) -> None:
        self.assertEqual(self.db.get("owner"), None)
        self.assertTrue(self.db.flag("enabled", True))

        self.db.set("owner", "test-owner")
        self.db.set_flag("enabled", False)

        self.assertEqual(self.db.get("owner"), "test-owner")
        self.assertFalse(self.db.flag("enabled", True))

    def test_rule_engine_supports_match_modes(self) -> None:
        rules = RuleEngine(self.db)
        rules.add("hello", "contains reply", match_type="contains")
        rules.add("start", "prefix reply", match_type="startswith")
        rules.add("exact phrase", "exact reply", match_type="exact")
        rules.add(r"order\s+\d+", "regex reply", match_type="regex")

        self.assertEqual(rules.match("say HELLO", 1)["reply"], "contains reply")
        self.assertEqual(rules.match("starting here", 2)["reply"], "prefix reply")
        self.assertEqual(
            rules.match(" exact phrase ", 3)["reply"],
            "exact reply",
        )
        self.assertEqual(rules.match("order 42", 4)["reply"], "regex reply")

    def test_rule_priority_and_per_user_cooldown(self) -> None:
        rules = RuleEngine(self.db)
        rules.add("hello", "lower priority", priority=1, cooldown=60)
        rules.add("hello", "higher priority", priority=10, cooldown=60)

        first = rules.match("hello", 100)
        repeated = rules.match("hello", 100)
        exhausted = rules.match("hello", 100)
        other_user = rules.match("hello", 200)

        self.assertEqual(first["reply"], "higher priority")
        self.assertEqual(repeated["reply"], "lower priority")
        self.assertIsNone(exhausted)
        self.assertEqual(other_user["reply"], "higher priority")

    def test_invalid_regex_does_not_stop_later_rule_matching(self) -> None:
        rules = RuleEngine(self.db)
        rules.add("(", "invalid", match_type="regex", priority=10)
        rules.add("hello", "valid", match_type="contains", priority=5)

        result = rules.match("hello", 55)

        self.assertEqual(result["reply"], "valid")

    def test_rule_delete_removes_only_selected_rule(self) -> None:
        rules = RuleEngine(self.db)
        first_id = rules.add("one", "first")
        second_id = rules.add("two", "second")

        rules.delete(first_id)
        remaining = rules.list()

        self.assertEqual([item["id"] for item in remaining], [second_id])

    def test_calculator_keeps_arithmetic_behavior(self) -> None:
        self.assertEqual(safe_calc("2 + 3 * 4"), "14")
        self.assertEqual(safe_calc("(10 - 2) / 4"), "2.0")

    def test_calculator_rejects_non_arithmetic_expression(self) -> None:
        self.assertEqual(
            safe_calc("__import__('os')"),
            "❌ فقط عملگر ریاضی",
        )

    def test_engine_construction_does_not_start_telethon(self) -> None:
        config = SelfConfig(db_path=self.db_path)
        engine = SelfEngine(config)

        self.assertFalse(engine.ready)
        self.assertIsInstance(engine.db, SelfDB)
        self.assertIsInstance(engine.rules, RuleEngine)
        self.assertIsInstance(engine.gate, FloodGate)
        self.assertIsNone(engine.client)
        self.assertIsNone(engine.loop)


if __name__ == "__main__":
    unittest.main()
