import json
from importlib import resources
from typing import Any

import pytest
from pydantic import TypeAdapter

from arf.schemas.ledger import IdeaKey, IdeaRecorded, LedgerEntry
from arf.schemas.violations import SchemaViolation, to_validated_json

LEDGER_ADAPTER: TypeAdapter[LedgerEntry] = TypeAdapter(LedgerEntry)
SAMPLE_RESULT = resources.files("arf.schemas.tasks") / "samples" / "idea_generation" / "result.json"
IDEA = json.loads(SAMPLE_RESULT.read_text(encoding="utf-8"))["output"]["ideas"][0]
KEY = {"source_task_id": "t-1", "idea_id": "idea-01"}
OTHER_KEY = {"source_task_id": "t-2", "idea_id": "idea-01"}
PRIOR_WORK = [
    {"paper": {"title": "A", "year": 2024, "identifier": "arXiv:2401.00001"}, "overlap": "same"}
]


def check_entry(**fields: Any) -> LedgerEntry:
    return to_validated_json(LEDGER_ADAPTER, json.dumps({"event_id": 3, **fields}))


def test_recorded_idea_keeps_its_bundle_and_key() -> None:
    entry = check_entry(kind="idea_recorded", source_task_id="t-1", idea=IDEA)
    assert isinstance(entry, IdeaRecorded)
    assert entry.to_key() == IdeaKey(source_task_id="t-1", idea_id=IDEA["idea_id"])
    assert to_validated_json(LEDGER_ADAPTER, entry.model_dump_json()) == entry


def test_recorded_idea_rejects_a_broken_bundle() -> None:
    with pytest.raises(SchemaViolation, match="nearest_neighbors"):
        check_entry(
            kind="idea_recorded", source_task_id="t-1", idea={**IDEA, "nearest_neighbors": []}
        )


def test_duplicate_names_another_idea() -> None:
    entry = check_entry(
        kind="idea_dropped", idea=KEY, cause="duplicate", reason="same", duplicate_of=OTHER_KEY
    )
    assert entry.kind == "idea_dropped"
    with pytest.raises(SchemaViolation, match="duplicate_of"):
        check_entry(kind="idea_dropped", idea=KEY, cause="duplicate", reason="same")
    with pytest.raises(SchemaViolation, match="itself"):
        check_entry(
            kind="idea_dropped", idea=KEY, cause="duplicate", reason="same", duplicate_of=KEY
        )


def test_refutation_cites_prior_work() -> None:
    entry = check_entry(
        kind="idea_dropped", idea=KEY, cause="refuted", reason="done before", prior_work=PRIOR_WORK
    )
    assert entry.kind == "idea_dropped"
    with pytest.raises(SchemaViolation, match="prior_work"):
        check_entry(kind="idea_dropped", idea=KEY, cause="refuted", reason="done before")
    with pytest.raises(SchemaViolation, match="prior_work"):
        check_entry(
            kind="idea_dropped",
            idea=KEY,
            cause="duplicate",
            reason="same",
            duplicate_of=OTHER_KEY,
            prior_work=PRIOR_WORK,
        )


def test_malformed_is_not_a_drop_cause() -> None:
    with pytest.raises(SchemaViolation, match="cause"):
        check_entry(kind="idea_dropped", idea=KEY, cause="malformed", reason="bad")


def test_kill_verdict_cites_evidence() -> None:
    fields = {"kind": "kill_verdict", "direction_id": "dir-01", "trigger": "not_promoted"}
    entry = check_entry(
        **fields, verdict="kill", reason="flat", evidence=[{"kind": "run", "run_id": "r-1"}]
    )
    assert entry.kind == "kill_verdict"
    with pytest.raises(SchemaViolation, match="evidence"):
        check_entry(**fields, verdict="kill", reason="flat", evidence=[])


def test_direction_opened_links_a_direction_to_its_idea() -> None:
    entry = check_entry(kind="direction_opened", direction_id="dir-01", idea=KEY)
    assert entry.kind == "direction_opened"
