"""What a session leaves in its folder: the raw transcript and the events read from it."""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from arf.schemas.cost import Cost
from arf.schemas.events import LlmCallEvent, SessionEvent, SignInMode
from arf.schemas.tasks.catalog import Task
from arf.schemas.tasks.result import ActualModel
from arf.workers.harness.claude_code.events import SessionReport
from arf.workers.harness.claude_code.session_result import to_actual_model, to_cost
from arf.workers.harness.session_folder import EVENTS_NAME, TRANSCRIPT_NAME, save_new_file


def build_llm_call_event(task: Task, report: SessionReport, *, sign_in: SignInMode) -> LlmCallEvent:
    """Return the one event that says what the whole session asked for, used and cost."""
    actual_model = to_actual_model(report)
    return LlmCallEvent(
        event_type="llm_call",
        event_id=uuid.uuid4().hex,
        time=datetime.now(UTC),
        task_id=task.task_id,
        campaign_id=task.campaign_id,
        direction_id=task.direction_id,
        sign_in=sign_in,
        requested=task.routing,
        actual_model=None if actual_model is None else ActualModel.model_validate(actual_model),
        cost=Cost.model_validate(to_cost(report)),
    )


def save_session_record(
    session_folder: Path, *, transcript_lines: Sequence[str], events: Sequence[SessionEvent]
) -> None:
    """Write the transcript as the session printed it and the events, one JSON line each."""
    transcript = "".join(f"{line}\n" for line in transcript_lines if line)
    save_new_file(session_folder, TRANSCRIPT_NAME, transcript.encode("utf-8", errors="replace"))
    event_lines = "".join(f"{event.model_dump_json()}\n" for event in events)
    save_new_file(session_folder, EVENTS_NAME, event_lines.encode("utf-8"))
