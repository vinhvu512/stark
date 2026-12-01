"""Kill review: decide whether to drop a direction for good."""

from enum import StrEnum
from typing import Literal

from arf.schemas.base import NonEmptyText, SchemaModel
from arf.schemas.references import EvidenceList
from arf.schemas.tasks.result import UnscoredResultEnvelope
from arf.schemas.tasks.task import DirectionTaskEnvelope, Role, TaskType


class KillReviewTrigger(StrEnum):
    """Why the direction is under review."""

    NOT_PROMOTED = "not_promoted"
    REFUTATION_FOUND = "refutation_found"
    CONFIRMATION_FAILED = "confirmation_failed"
    AUDIT_FAILED = "audit_failed"


class KillVerdict(StrEnum):
    """Drop the direction for good, or keep it paused."""

    KILL = "kill"
    KEEP = "keep"


class KillReviewInput(SchemaModel):
    trigger: KillReviewTrigger


class KillReviewOutput(SchemaModel):
    verdict: KillVerdict
    reason: NonEmptyText
    evidence: EvidenceList


class KillReviewTask(DirectionTaskEnvelope[KillReviewInput]):
    task_type: Literal[TaskType.KILL_REVIEW]
    role: Literal[Role.KILL_REVIEWER]


class KillReviewResult(UnscoredResultEnvelope[KillReviewOutput]):
    task_type: Literal[TaskType.KILL_REVIEW]
