"""JSON Schema files of event-log and Ledger lines, for readers that do not install `arf`.

Regenerate them with `uv run python -m arf.schemas.repo_json_schema`.
"""

from pathlib import Path

from pydantic import TypeAdapter

from arf.schemas.campaign_events import CampaignEvent
from arf.schemas.ledger import LedgerEntry
from arf.schemas.tasks.json_schema import to_adapter_json_schema, to_json_schema

GENERATED_FOLDER = Path(__file__).parent / "generated"
EVENT_SCHEMA_NAME = "campaign_event.schema.json"
LEDGER_ENTRY_SCHEMA_NAME = "ledger_entry.schema.json"


def build_repo_json_schemas() -> dict[str, str]:
    """Return each schema file's content by its name inside the generated folder."""
    return {
        EVENT_SCHEMA_NAME: to_json_schema(CampaignEvent),
        LEDGER_ENTRY_SCHEMA_NAME: to_adapter_json_schema(TypeAdapter(LedgerEntry)),
    }


def save_repo_json_schemas(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name, content in build_repo_json_schemas().items():
        (folder / name).write_text(content, encoding="utf-8")


if __name__ == "__main__":
    save_repo_json_schemas(GENERATED_FOLDER)
