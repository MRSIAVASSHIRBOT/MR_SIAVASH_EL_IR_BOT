from __future__ import annotations

import json
import unittest
from pathlib import Path


class CapabilityInvocationContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(__file__).parents[1] / "contracts" / "capabilities" / "v1"

    def test_request_schema_does_not_allow_client_supplied_scopes(self) -> None:
        schema = json.loads((self.root / "invocation-request.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["properties"]["contract_version"]["const"], "capability-invocation.v1")
        self.assertNotIn("granted_scopes", schema["properties"])
        self.assertNotIn("required_scopes", schema["properties"])
        self.assertIn("consented_to_data_transfer", schema["required"])

    def test_response_schema_has_explicit_terminal_status_and_error_code(self) -> None:
        schema = json.loads((self.root / "invocation-response.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["properties"]["status"]["enum"], ["success", "rejected", "failed"])
        self.assertIn("error_code", schema["properties"])
        self.assertEqual(schema["properties"]["contract_version"]["const"], "capability-result.v1")


if __name__ == "__main__":
    unittest.main()
