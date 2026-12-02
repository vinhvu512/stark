"""Events a harness adapter reports about one session, one JSON line each (SD §7.2).

The control plane adds where in the state machine a session ran (stage, step) when it logs them.
"""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field

from arf.schemas.base import (
    Identifier,
    NonEmptyText,
    PositiveCount,
    RelativePath,
    SchemaModel,
    Sha256,
)
from arf.schemas.cost import Cost
from arf.schemas.tasks.result import ActualModel
from arf.schemas.tasks.task import Routing


class SignInMode(StrEnum):
    """How a session paid for the model; `host_login` is the login of the machine it ran on."""

    SUBSCRIPTION = "subscription"
    GATEWAY = "gateway"
    HOST_LOGIN = "host_login"


class ToolOutcome(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNFINISHED = "unfinished"


class TranscriptLine(SchemaModel):
    """Where the full content is: a line of a transcript file in the session folder."""

    path: RelativePath
    line: PositiveCount


class SessionEventEnvelope(SchemaModel):
    """What every event of a session says."""

    event_id: Identifier
    parent_id: Identifier | None = None
    time: AwareDatetime
    task_id: Identifier
    campaign_id: Identifier
    direction_id: Identifier | None = None
    sign_in: SignInMode
    transcript: TranscriptLine | None = None


class ToolCallEvent(SessionEventEnvelope):
    """One tool call; content stays in the transcript, the event keeps hashes of it.

    `is_recorded` is false when no hook recorded the call. `is_in_transcript` is false when only a
    hook record claims it, which the worker itself could have written.
    """

    event_type: Literal["tool_call"]
    tool_name: NonEmptyText
    tool_use_id: NonEmptyText
    outcome: ToolOutcome
    is_recorded: bool
    is_in_transcript: bool
    input_sha256: Sha256
    output_sha256: Sha256 | None = None


class LlmCallEvent(SessionEventEnvelope):
    """A whole session's use of the model: what was requested, what answered, what it cost."""

    event_type: Literal["llm_call"]
    requested: Routing
    actual_model: ActualModel | None = None
    cost: Cost


SessionEvent = Annotated[ToolCallEvent | LlmCallEvent, Field(discriminator="event_type")]
