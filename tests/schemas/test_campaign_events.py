import json
from typing import Any

import pytest

from arf.schemas.campaign_events import CampaignEvent
from arf.schemas.violations import SchemaViolation, to_validated_model

ROUTING = {"harness": "claude_code", "model_tier": "strong", "effort": "high"}
ACTUAL = {"harness": "claude_code", "model": "claude-opus-5-5"}
EVIDENCE = [{"kind": "run", "run_id": "run-1"}]
KILLED = {"level": "direction", "from_state": "probe", "to_state": "killed"}
PAUSED = {"level": "direction", "from_state": "full", "to_state": "paused", "paused_at": "full"}
RESUMED = {"level": "direction", "from_state": "paused", "to_state": "full"}
APPROVED = {"level": "campaign", "from_state": "awaiting_g0", "to_state": "explore"}
OPENED = {"level": "direction", "from_state": None, "to_state": "proposed"}


def build_event(**fields: Any) -> dict[str, Any]:
    event: dict[str, Any] = {
        "event_id": 2,
        "timestamp": "2026-12-02T05:00:00Z",
        "campaign_id": "camp-1",
        "event_type": "decision",
        "step_sha256": "a" * 64,
        "reason": "duplicate of an earlier idea",
    }
    event.update(fields)
    return {key: value for key, value in event.items() if value is not ...}


def check_event(**fields: Any) -> CampaignEvent:
    return to_validated_model(CampaignEvent, json.dumps(build_event(**fields)))


def test_event_round_trips_through_one_json_line() -> None:
    event = check_event(
        event_type="result_accepted",
        reason=...,
        task_id="t-1",
        result_status="success",
        requested=ROUTING,
        actual=ACTUAL,
        outputs=[{"path": "paper/a.tex", "sha256": "b" * 64}],
    )
    line = event.model_dump_json()
    assert "\n" not in line
    assert to_validated_model(CampaignEvent, line) == event


def test_parent_must_come_before_the_event() -> None:
    assert check_event(parent_id=1).parent_id == 1
    with pytest.raises(SchemaViolation, match="parent_id"):
        check_event(parent_id=2)


def test_outputs_that_are_one_file_on_disk_are_rejected() -> None:
    outputs = [
        {"path": "Paper/a.tex", "sha256": "b" * 64},
        {"path": "paper/a.tex", "sha256": "b" * 64},
    ]
    with pytest.raises(SchemaViolation, match="outputs"):
        check_event(outputs=outputs)


@pytest.mark.parametrize("event_type", ["decision", "promotion", "pause", "resume"])
def test_decisions_need_a_reason(event_type: str) -> None:
    with pytest.raises(SchemaViolation, match="reason"):
        check_event(event_type=event_type, reason=...)


def test_kill_needs_evidence() -> None:
    kill = {"event_type": "kill", "direction_id": "d001", "transition": KILLED}
    assert check_event(**kill, evidence=EVIDENCE).evidence
    with pytest.raises(SchemaViolation, match="evidence"):
        check_event(**kill)


def test_result_events_need_a_task_and_a_status() -> None:
    with pytest.raises(SchemaViolation, match="result_status"):
        check_event(event_type="result_accepted", reason=..., task_id="t-1")
    with pytest.raises(SchemaViolation, match="task_id"):
        check_event(event_type="result_accepted", reason=..., result_status="success")
    with pytest.raises(SchemaViolation, match="result_status"):
        check_event(result_status="success")


def test_a_result_that_broke_its_schema_is_never_accepted() -> None:
    with pytest.raises(SchemaViolation, match="rejected"):
        check_event(
            event_type="result_accepted", reason=..., task_id="t-1", result_status="schema_mismatch"
        )


def test_a_success_whose_files_were_refused_is_a_rejection() -> None:
    event = check_event(event_type="result_rejected", task_id="t-1", result_status="success")
    assert event.result_status == "success"


def test_quarantine_pointer_only_on_a_rejection() -> None:
    rejected = check_event(
        event_type="result_rejected",
        task_id="t-1",
        result_status="schema_mismatch",
        quarantine_sha256="c" * 64,
    )
    assert rejected.quarantine_sha256 == "c" * 64
    with pytest.raises(SchemaViolation, match="quarantine_sha256"):
        check_event(quarantine_sha256="c" * 64)


def test_models_only_on_result_and_llm_events() -> None:
    assert check_event(event_type="llm_call", reason=..., actual=ACTUAL).actual is not None
    with pytest.raises(SchemaViolation, match="requested"):
        check_event(requested=ROUTING)


def test_timestamp_must_be_utc() -> None:
    with pytest.raises(SchemaViolation, match="timestamp"):
        check_event(timestamp="2026-12-02T12:00:00+07:00")


def test_an_event_line_without_a_transition_still_parses() -> None:
    line = json.dumps(build_event())
    assert "transition" not in line
    assert to_validated_model(CampaignEvent, line).transition is None


@pytest.mark.parametrize(
    ("event_type", "transition"),
    [("promotion", RESUMED), ("pause", PAUSED), ("kill", KILLED)],
)
def test_a_direction_move_needs_a_direction_transition_and_direction(
    event_type: str, transition: dict[str, Any]
) -> None:
    fields = {"event_type": event_type, "evidence": EVIDENCE}
    event = check_event(**fields, direction_id="d001", transition=transition)
    assert event.transition is not None and event.transition.to_state == transition["to_state"]
    with pytest.raises(SchemaViolation, match="transition"):
        check_event(**fields, direction_id="d001")
    with pytest.raises(SchemaViolation, match="direction_id"):
        check_event(**fields, transition=transition)
    with pytest.raises(SchemaViolation, match="moves a direction"):
        check_event(**fields, transition=APPROVED)


def test_a_direction_resume_names_its_move_and_a_repo_resume_has_none() -> None:
    assert check_event(event_type="resume").transition is None
    assert check_event(event_type="resume", direction_id="d001", transition=RESUMED).transition
    with pytest.raises(SchemaViolation, match="transition"):
        check_event(event_type="resume", direction_id="d001")
    with pytest.raises(SchemaViolation, match="direction_id"):
        check_event(event_type="resume", transition=RESUMED)


@pytest.mark.parametrize("event_type", ["decision", "gate"])
def test_decisions_and_gates_may_move_the_campaign(event_type: str) -> None:
    assert check_event(event_type=event_type).transition is None
    event = check_event(event_type=event_type, transition=APPROVED)
    assert event.transition is not None and event.transition.to_state == "explore"
    with pytest.raises(SchemaViolation, match="direction_id"):
        check_event(event_type=event_type, direction_id="d001", transition=APPROVED)


def test_a_direction_opens_with_a_decision_naming_it() -> None:
    event = check_event(direction_id="d001", transition=OPENED)
    assert event.transition is not None and event.transition.from_state is None
    with pytest.raises(SchemaViolation, match="direction_id"):
        check_event(transition=OPENED)


@pytest.mark.parametrize("event_type", ["decision", "gate", "kill"])
def test_a_transition_needs_a_reason(event_type: str) -> None:
    with pytest.raises(SchemaViolation, match="reason"):
        check_event(
            event_type=event_type,
            reason=...,
            direction_id="d001",
            evidence=EVIDENCE,
            transition=KILLED,
        )


def test_a_transition_is_refused_on_other_event_types() -> None:
    with pytest.raises(SchemaViolation, match="transition"):
        check_event(event_type="config_reload", transition=APPROVED)


def test_a_score_flag_names_its_task_and_runs() -> None:
    flag = check_event(event_type="score_flagged", task_id="t-1", evidence=EVIDENCE)

    assert flag.evidence[0].kind == "run"


def test_a_score_flag_needs_a_reason_a_task_and_run_evidence() -> None:
    with pytest.raises(SchemaViolation, match="reason"):
        check_event(event_type="score_flagged", task_id="t-1", evidence=EVIDENCE, reason=...)
    with pytest.raises(SchemaViolation, match="task_id"):
        check_event(event_type="score_flagged", evidence=EVIDENCE)
    with pytest.raises(SchemaViolation, match="evidence"):
        check_event(event_type="score_flagged", task_id="t-1")
    paper = [{"kind": "file", "path": "paper/a.tex"}]
    with pytest.raises(SchemaViolation, match="evidence"):
        check_event(event_type="score_flagged", task_id="t-1", evidence=paper)
