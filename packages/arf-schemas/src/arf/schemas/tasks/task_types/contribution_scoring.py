"""Contribution scoring: re-rate the contribution level on real results."""

from typing import Annotated, Literal

from pydantic import Field

from arf.schemas.base import Identifier, NonEmptyText, SchemaModel
from arf.schemas.levels import ContributionLevel, TargetContributionLevel
from arf.schemas.references import EvidenceList
from arf.schemas.tasks.result import UnscoredResultEnvelope
from arf.schemas.tasks.task import DirectionTaskEnvelope, Role, TaskType

RunIds = Annotated[tuple[Identifier, ...], Field(min_length=1)]


class ContributionScoringInput(SchemaModel):
    idea_id: Identifier
    claimed_contribution_level: TargetContributionLevel
    ablation_run_ids: RunIds
    baseline_run_ids: RunIds


class ContributionScoringOutput(SchemaModel):
    """`is_holdout_confirmed` is null while no holdout exists."""

    rated_contribution_level: ContributionLevel
    is_mechanism_isolated: bool
    is_gain_kept_after_tuning: bool
    is_holdout_confirmed: bool | None
    rationale: NonEmptyText
    evidence: EvidenceList


class ContributionScoringTask(DirectionTaskEnvelope[ContributionScoringInput]):
    task_type: Literal[TaskType.CONTRIBUTION_SCORING]
    role: Literal[Role.CONTRIBUTION_SCORER]


class ContributionScoringResult(UnscoredResultEnvelope[ContributionScoringOutput]):
    task_type: Literal[TaskType.CONTRIBUTION_SCORING]
