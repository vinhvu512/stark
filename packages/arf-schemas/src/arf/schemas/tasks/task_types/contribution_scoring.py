"""Contribution scoring: re-rate the contribution level on real results."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from arf.schemas.base import Identifier, NonEmptyText, SchemaModel, assert_unique
from arf.schemas.levels import ContributionLevel, TargetContributionLevel
from arf.schemas.references import EvidenceList
from arf.schemas.tasks.result import UnscoredResultEnvelope
from arf.schemas.tasks.task import DirectionTaskEnvelope, Role, TaskType

NEW_MECHANISM_LEVELS = frozenset({ContributionLevel.L3, ContributionLevel.L4, ContributionLevel.L5})
RunIds = Annotated[tuple[Identifier, ...], Field(min_length=1)]


class ContributionScoringInput(SchemaModel):
    idea_id: Identifier
    claimed_contribution_level: TargetContributionLevel
    ablation_run_ids: RunIds
    baseline_run_ids: RunIds

    @model_validator(mode="after")
    def assert_run_ids_unique(self) -> Self:
        assert_unique(self.ablation_run_ids, field_name="ablation_run_ids")
        assert_unique(self.baseline_run_ids, field_name="baseline_run_ids")
        return self


class ContributionScoringOutput(SchemaModel):
    """`is_holdout_confirmed` is null while no holdout exists."""

    rated_contribution_level: ContributionLevel
    is_mechanism_isolated: bool
    is_gain_kept_after_tuning: bool
    is_holdout_confirmed: bool | None
    rationale: NonEmptyText
    evidence: EvidenceList

    @model_validator(mode="after")
    def assert_new_mechanism_is_backed(self) -> Self:
        is_backed = (
            self.is_mechanism_isolated
            and self.is_gain_kept_after_tuning
            and self.is_holdout_confirmed is True
        )
        if self.rated_contribution_level in NEW_MECHANISM_LEVELS and not is_backed:
            raise ValueError(
                "rated_contribution_level: L3 and above need an isolated mechanism, "
                "a gain kept after tuning and a confirmed holdout"
            )
        return self


class ContributionScoringTask(DirectionTaskEnvelope[ContributionScoringInput]):
    task_type: Literal[TaskType.CONTRIBUTION_SCORING]
    role: Literal[Role.CONTRIBUTION_SCORER]


class ContributionScoringResult(UnscoredResultEnvelope[ContributionScoringOutput]):
    task_type: Literal[TaskType.CONTRIBUTION_SCORING]
