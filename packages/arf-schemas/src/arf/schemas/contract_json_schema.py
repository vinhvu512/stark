"""The JSON Schema file of the contract, for readers that do not install `arf`.

Regenerate it with `uv run python -m arf.schemas.contract_json_schema`.
"""

from pathlib import Path

from arf.schemas.contract import Contract
from arf.schemas.tasks.json_schema import to_json_schema

SCHEMA_PATH = Path(__file__).parent / "generated" / "contract.schema.json"


def save_contract_schema(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(to_json_schema(Contract), encoding="utf-8")


if __name__ == "__main__":
    save_contract_schema(SCHEMA_PATH)
