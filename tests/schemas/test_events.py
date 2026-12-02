import json
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from arf.schemas.events import LlmCallEvent, SessionEvent, ToolCallEvent

EVENT_ADAPTER: TypeAdapter[SessionEvent] = TypeAdapter(SessionEvent)
SHARED = {
    "event_id": "event-1",
    "time": "2026-12-02T10:00:00+07:00",
    "task_id": "task-1",
    "campaign_id": "campaign-1",
    "sign_in": "subscription",
    "transcript": {"path": "transcript.jsonl", "line": 3},
}
TOOL_CALL = {
    **SHARED,
    "event_type": "tool_call",
    "tool_name": "Read",
    "tool_use_id": "toolu_01",
    "outcome": "succeeded",
    "is_recorded": True,
    "is_in_transcript": True,
    "input_sha256": "0" * 64,
    "output_sha256": "1" * 64,
}
LLM_CALL = {
    **SHARED,
    "event_type": "llm_call",
    "requested": {"harness": "claude_code", "model_tier": "mid", "effort": "medium"},
    "actual_model": {"harness": "claude_code", "model": "claude-sonnet-5-5"},
    "cost": {
        "input_tokens": 10,
        "cached_input_tokens": 5,
        "output_tokens": 2,
        "usd": 0.01,
        "gpu_hours": 0.0,
    },
}


def to_event(payload: dict[str, Any]) -> SessionEvent:
    return EVENT_ADAPTER.validate_json(json.dumps(payload))


def test_each_event_type_reads_into_its_model() -> None:
    assert isinstance(to_event(TOOL_CALL), ToolCallEvent)
    assert isinstance(to_event(LLM_CALL), LlmCallEvent)


@pytest.mark.parametrize(
    ("edits", "broken_field"),
    [
        ({"time": "2026-12-02T10:00:00"}, "time"),
        ({"event_type": "decision"}, "event_type"),
        ({"outcome": "maybe"}, "outcome"),
        ({"sign_in": "api_key"}, "sign_in"),
        ({"input_sha256": "abc"}, "input_sha256"),
        ({"transcript": {"path": "/etc/passwd", "line": 1}}, "path"),
        ({"transcript": {"path": "transcript.jsonl", "line": 0}}, "line"),
        ({"surprise": 1}, "surprise"),
    ],
)
def test_broken_tool_call_event_is_rejected(edits: dict[str, Any], broken_field: str) -> None:
    with pytest.raises(ValidationError, match=broken_field):
        to_event({**TOOL_CALL, **edits})


def test_event_round_trips_through_json() -> None:
    event = to_event(LLM_CALL)
    assert to_event(json.loads(event.model_dump_json())) == event
