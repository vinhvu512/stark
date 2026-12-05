"""One line of a campaign's event log: a step or a decision, and why."""

from enum import StrEnum
from typing import Self

from pydantic import model_validator

from arf.schemas.base import (
    Identifier,
    NonEmptyText,
    PositiveCount,
    SchemaModel,
    Sha256,
    UtcTimestamp,
    assert_unique,
    to_disk_path,
)
from arf.schemas.campaign_state import Transition, TransitionLevel
from arf.schemas.cost import Cost
from arf.schemas.references import EvidenceRef, RepoPath
from arf.schemas.tasks.result import ActualModel, ResultStatus
from arf.schemas.tasks.task import Routing


class CampaignEventType(StrEnum):
    """What happened.

    `scoring` records a score being produced; `score_flagged` marks scores a result reported as
    untrusted: no evaluator locked, another evaluator's hash, or not what the job runner stored.
    """

    LLM_CALL = "llm_call"
    TOOL_CALL = "tool_call"
    JOB = "job"
    SCORING = "scoring"
    DECISION = "decision"
    PROMOTION = "promotion"
    PAUSE = "pause"
    RESUME = "resume"
    KILL = "kill"
    GATE = "gate"
    CONFIG_RELOAD = "config_reload"
    CAMPAIGN_CREATED = "campaign_created"
    RESULT_ACCEPTED = "result_accepted"
    RESULT_REJECTED = "result_rejected"
    SCORE_FLAGGED = "score_flagged"


RESULT_EVENT_TYPES = frozenset(
    {CampaignEventType.RESULT_ACCEPTED, CampaignEventType.RESULT_REJECTED}
)
MODEL_EVENT_TYPES = RESULT_EVENT_TYPES | {CampaignEventType.LLM_CALL}
REASONED_EVENT_TYPES = frozenset(
    {
        CampaignEventType.DECISION,
        CampaignEventType.PROMOTION,
        CampaignEventType.KILL,
        CampaignEventType.PAUSE,
        CampaignEventType.RESUME,
        CampaignEventType.RESULT_REJECTED,
        CampaignEventType.SCORE_FLAGGED,
    }
)
DIRECTION_MOVE_EVENT_TYPES = frozenset(
    {CampaignEventType.PROMOTION, CampaignEventType.PAUSE, CampaignEventType.KILL}
)
DIRECTION_EVENT_TYPES = DIRECTION_MOVE_EVENT_TYPES | {CampaignEventType.RESUME}
TRANSITION_EVENT_TYPES = DIRECTION_EVENT_TYPES | {
    CampaignEventType.DECISION,
    CampaignEventType.GATE,
}


class OutputFile(SchemaModel):
    """A repo file an event wrote, with the hash it had then."""

    path: RepoPath
    sha256: Sha256


class CampaignEvent(SchemaModel):
    """One event; `step_sha256` is shared by every event of one step and makes a rerun a no-op.

    `quarantine_sha256` names a raw payload kept outside the repo, never a repo file.
    """

    event_id: PositiveCount
    parent_id: PositiveCount | None = None
    timestamp: UtcTimestamp
    campaign_id: Identifier
    event_type: CampaignEventType
    step_sha256: Sha256
    stage: Identifier | None = None
    step: Identifier | None = None
    direction_id: Identifier | None = None
    task_id: Identifier | None = None
    result_status: ResultStatus | None = None
    requested: Routing | None = None
    actual: ActualModel | None = None
    input_sha256: Sha256 | None = None
    outputs: tuple[OutputFile, ...] = ()
    quarantine_sha256: Sha256 | None = None
    cost: Cost | None = None
    reason: NonEmptyText | None = None
    evidence: tuple[EvidenceRef, ...] = ()
    transition: Transition | None = None

    @model_validator(mode="after")
    def assert_parent_is_earlier(self) -> Self:
        if self.parent_id is not None and self.parent_id >= self.event_id:
            raise ValueError("parent_id: must be lower than event_id")
        return self

    @model_validator(mode="after")
    def assert_outputs_unique(self) -> Self:
        assert_unique((to_disk_path(output.path) for output in self.outputs), field_name="outputs")
        return self

    @model_validator(mode="after")
    def assert_decisions_explained(self) -> Self:
        if self.event_type in REASONED_EVENT_TYPES and self.reason is None:
            raise ValueError(f"reason: required for {self.event_type}")
        if self.event_type is CampaignEventType.KILL and not self.evidence:
            raise ValueError("evidence: a kill cites the evidence the kill reviewer gave")
        return self

    @model_validator(mode="after")
    def assert_result_fields_match_type(self) -> Self:
        is_result = self.event_type in RESULT_EVENT_TYPES
        if is_result != (self.result_status is not None):
            raise ValueError("result_status: required on result events, not allowed on others")
        if is_result and self.task_id is None:
            raise ValueError("task_id: required on result events")
        if (
            self.event_type is CampaignEventType.RESULT_ACCEPTED
            and self.result_status is ResultStatus.SCHEMA_MISMATCH
        ):
            raise ValueError("result_status: a result that broke its schema is rejected")
        is_rejected = self.event_type is CampaignEventType.RESULT_REJECTED
        if self.quarantine_sha256 is not None and not is_rejected:
            raise ValueError("quarantine_sha256: only on result_rejected")
        return self

    @model_validator(mode="after")
    def assert_flags_name_their_runs(self) -> Self:
        if self.event_type is not CampaignEventType.SCORE_FLAGGED:
            return self
        if self.task_id is None:
            raise ValueError("task_id: required on score_flagged")
        if not self.evidence or any(ref.kind != "run" for ref in self.evidence):
            raise ValueError("evidence: score_flagged names each flagged run, and only runs")
        return self

    @model_validator(mode="after")
    def assert_models_only_on_model_events(self) -> Self:
        has_model = self.requested is not None or self.actual is not None
        if has_model and self.event_type not in MODEL_EVENT_TYPES:
            raise ValueError("requested, actual: only on result and LLM-call events")
        return self

    @model_validator(mode="after")
    def assert_transition_fits_event(self) -> Self:
        if self.transition is None:
            self._assert_transition_not_required()
            return self
        if self.event_type not in TRANSITION_EVENT_TYPES:
            raise ValueError(f"transition: not allowed on {self.event_type}")
        if self.reason is None:
            raise ValueError("reason: required with a transition")
        is_direction = self.transition.level is TransitionLevel.DIRECTION
        if is_direction != (self.direction_id is not None):
            raise ValueError("direction_id: required with a direction transition, not otherwise")
        if self.event_type in DIRECTION_EVENT_TYPES and not is_direction:
            raise ValueError(f"transition: a {self.event_type} moves a direction")
        return self

    def _assert_transition_not_required(self) -> None:
        if self.event_type in DIRECTION_MOVE_EVENT_TYPES:
            raise ValueError(f"transition: a {self.event_type} moves a direction and names how")
        if self.event_type is CampaignEventType.RESUME and self.direction_id is not None:
            raise ValueError("transition: a direction's resume names how it moves")
