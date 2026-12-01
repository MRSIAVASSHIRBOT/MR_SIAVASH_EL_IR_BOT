import json
from pathlib import Path


def test_supporting_repository_manifest_declares_single_canonical_runtime():
    manifest_path = Path(__file__).parents[1] / "capability-contract.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["contract_version"] == "telegram-capabilities.v1"
    assert manifest["canonical_runtime"] == "MRSIAVASSHIRBOT/MR_SIAVASH_EL_AI"
    assert manifest["requested_items"] == 58
    assert manifest["canonical_implementations"] == 56
    assert manifest["aliases"] == {"46": 13, "50": 14}
    assert manifest["independent_bot_runtime"] is False


def test_readme_matches_supporting_repository_ownership_contract():
    root = Path(__file__).parents[1]
    manifest = json.loads((root / "capability-contract.json").read_text(encoding="utf-8"))
    readme = (root / "README.md").read_text(encoding="utf-8")

    assert manifest["repository_role"] == "supporting-compatibility-and-adapters"
    assert manifest["canonical_runtime"] in readme
    assert "sole canonical Telegram runtime" in readme
    assert "not an independent production Telegram bot" in readme
    assert "Historical Worker/Bridge implementation (reference only)" in readme


def test_inline_query_contract_is_versioned_and_documented():
    root = Path(__file__).parents[1]
    manifest = json.loads((root / "capability-contract.json").read_text(encoding="utf-8"))
    schema_path = root / manifest["inline_query_contract"]
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert schema["properties"]["contract_version"]["const"] == "telegram-inline-query.v1"
    assert schema["properties"]["event_type"]["const"] == "inline_query"
    assert "normalized by" in readme
    assert "EL_AI remains responsible for answering live inline queries" in readme
