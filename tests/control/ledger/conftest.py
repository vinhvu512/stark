import json
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter

from arf.control.config.merged_file import read_merged_config
from arf.control.repo.campaign import create_campaign_repo
from arf.schemas.ledger import IdeaKey, LedgerEntry

SAMPLES = resources.files("arf.schemas.tasks") / "samples"
IDEA = json.loads((SAMPLES / "idea_generation" / "result.json").read_bytes())["output"]["ideas"][0]
LEDGER_ADAPTER: TypeAdapter[LedgerEntry] = TypeAdapter(LedgerEntry)
MERGED_CONFIG = Path(__file__).resolve().parents[1] / "config" / "merged_config_v1.json"
SAVED_AT = datetime(2026, 12, 2, 6, 0, tzinfo=UTC)
KILL_EVIDENCE = [{"kind": "run", "run_id": "run-003", "note": "Best tuned run."}]


def build_entry(kind: str, **fields: Any) -> LedgerEntry:
    """A Ledger entry; its `event_id` is replaced by the writer, so any value does here."""
    return LEDGER_ADAPTER.validate_json(json.dumps({"kind": kind, "event_id": 1, **fields}))


def build_recorded(source_task_id: str = "task-003", idea_id: str = "idea-01") -> LedgerEntry:
    return build_entry(
        "idea_recorded", source_task_id=source_task_id, idea={**IDEA, "idea_id": idea_id}
    )


def build_opened(direction_id: str = "dir-01", source_task_id: str = "task-003") -> LedgerEntry:
    idea = {"source_task_id": source_task_id, "idea_id": "idea-01"}
    return build_entry("direction_opened", direction_id=direction_id, idea=idea)


def build_verdict(verdict: str, direction_id: str = "dir-01") -> LedgerEntry:
    return build_entry(
        "kill_verdict",
        direction_id=direction_id,
        trigger="not_promoted",
        verdict=verdict,
        reason="Within the leader's interval.",
        evidence=KILL_EVIDENCE,
    )


def to_key(source_task_id: str = "task-003", idea_id: str = "idea-01") -> IdeaKey:
    return IdeaKey(source_task_id=source_task_id, idea_id=idea_id)


@pytest.fixture
def campaign_path(tmp_path: Path) -> Path:
    path = tmp_path / "camp-1"
    create_campaign_repo(
        path, campaign_id="camp-1", config=read_merged_config(MERGED_CONFIG), now=fixed_now
    )
    return path


def fixed_now() -> datetime:
    return SAVED_AT
