from pathlib import Path

from arf.schemas.contract import Contract
from arf.schemas.contract_json_schema import SCHEMA_PATH, save_contract_schema
from arf.schemas.tasks.json_schema import to_json_schema


def test_committed_schema_file_matches_the_contract() -> None:
    assert SCHEMA_PATH.read_text(encoding="utf-8") == to_json_schema(Contract), (
        "stale schema file; run: uv run python -m arf.schemas.contract_json_schema"
    )


def test_saved_file_holds_the_schema(tmp_path: Path) -> None:
    path = tmp_path / "new" / "contract.schema.json"
    save_contract_schema(path)
    assert path.read_text(encoding="utf-8") == to_json_schema(Contract)
