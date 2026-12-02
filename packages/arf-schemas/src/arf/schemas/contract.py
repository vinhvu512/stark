"""The Research Contract: what a campaign must deliver, approved by the user at G0."""

from collections.abc import Sequence
from enum import StrEnum
from typing import Annotated, Self

from pydantic import AfterValidator, Field, model_validator

from arf.schemas.base import (
    Identifier,
    IsoDate,
    NonNegativeCount,
    PositiveCount,
    PositiveNumber,
    SchemaModel,
    Share,
    assert_unique,
)
from arf.schemas.contract_text import ContractText
from arf.schemas.cost import RungEstimate
from arf.schemas.levels import (
    AutonomyLevel,
    ContributionLevel,
    FidelityLevel,
    TargetContributionLevel,
    VenueTier,
)
from arf.schemas.references import PaperRef
from arf.schemas.tasks.task import TaskType
from arf.schemas.toml import to_toml_tables, to_validated_tables


def _to_unique_texts(texts: tuple[str, ...]) -> tuple[str, ...]:
    assert_unique(texts, field_name="list")
    return texts


UniqueTexts = Annotated[tuple[ContractText, ...], AfterValidator(_to_unique_texts)]

# The PRD asks L4 of an A* paper, or a strongly general L3.
MINIMUM_LEVEL_BY_TIER = {
    VenueTier.C: ContributionLevel.L1,
    VenueTier.B: ContributionLevel.L2,
    VenueTier.A: ContributionLevel.L3,
    VenueTier.A_STAR: ContributionLevel.L3,
}


class EvaluationMode(StrEnum):
    """Who decides how a direction is scored."""

    FIXED_BY_USER = "fixed_by_user"
    ARF_EXPLORES = "arf_explores"


class CriticalPoint(StrEnum):
    """What makes ARF stop and ask between the gates."""

    RESOURCES = "resources"
    ASSUMPTIONS = "assumptions"


class Problem(SchemaModel):
    question: ContractText
    scope: ContractText
    lifted_problem: ContractText
    hidden_assumptions: UniqueTexts = ()
    assumptions_to_break: UniqueTexts = ()
    intake_assumptions: UniqueTexts = ()


class Target(SchemaModel):
    venue: Identifier
    tier: VenueTier
    deadline: IsoDate | None = None


class ContributionBar(SchemaModel):
    minimum_level: TargetContributionLevel
    required_evidence: UniqueTexts = ()


class ExemplarPaper(PaperRef):
    title: ContractText
    identifier: ContractText


class ContractTaste(SchemaModel):
    profile: Identifier
    ruled_out: UniqueTexts = ()
    preferred: UniqueTexts = ()
    exemplars: tuple[ExemplarPaper, ...] = ()

    @model_validator(mode="after")
    def assert_exemplars_unique(self) -> Self:
        assert_unique((paper.identifier for paper in self.exemplars), field_name="exemplars")
        return self


class Evaluation(SchemaModel):
    mode: EvaluationMode
    benchmarks: UniqueTexts = ()
    datasets: UniqueTexts = ()
    main_metric: ContractText | None = None
    should_maximize: bool | None = None
    holdout_benchmark: ContractText | None = None

    @model_validator(mode="after")
    def assert_metric_has_direction(self) -> Self:
        if (self.main_metric is None) != (self.should_maximize is None):
            raise ValueError("should_maximize: required with main_metric, else not allowed")
        return self

    @model_validator(mode="after")
    def assert_fixed_evaluation_complete(self) -> Self:
        is_complete = bool(self.benchmarks) and self.main_metric is not None
        if self.mode is EvaluationMode.FIXED_BY_USER and not is_complete:
            raise ValueError("mode: 'fixed_by_user' needs benchmarks and main_metric")
        return self


class Gpu(SchemaModel):
    gpu_type: ContractText
    count: PositiveCount


class ContractRung(RungEstimate):
    minimum_gpu_type: ContractText | None = None

    @model_validator(mode="after")
    def assert_gpu_hours_have_a_gpu(self) -> Self:
        if self.gpu_hours > 0 and self.minimum_gpu_type is None:
            raise ValueError("minimum_gpu_type: required when gpu_hours is above 0")
        return self


class ContractEstimate(SchemaModel):
    """Expected needs, at most one entry per fidelity level."""

    rungs: Annotated[tuple[ContractRung, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def assert_one_entry_per_level(self) -> Self:
        assert_unique((rung.fidelity_level for rung in self.rungs), field_name="rungs")
        return self


class Resources(SchemaModel):
    """The GPUs the user has and what ARF expects to need; approved amounts are overrides."""

    gpus: tuple[Gpu, ...] = ()
    estimate: ContractEstimate


class Autonomy(SchemaModel):
    level: AutonomyLevel
    stop_each_phase: bool
    stop_at_critical: tuple[CriticalPoint, ...] = ()
    can_submit: bool

    @model_validator(mode="after")
    def assert_critical_points_unique(self) -> Self:
        assert_unique(self.stop_at_critical, field_name="stop_at_critical")
        return self

    @model_validator(mode="after")
    def assert_can_submit_only_at_a4(self) -> Self:
        if self.can_submit and self.level is not AutonomyLevel.A4:
            raise ValueError("can_submit: only allowed at level A4")
        return self


class StopRules(SchemaModel):
    """`kill_guidance` is read by the kill reviewer; no code applies it."""

    kill_guidance: UniqueTexts = ()
    end_project: ContractText
    escalation_triggers: UniqueTexts = ()


class TaskOverride(SchemaModel):
    max_wall_seconds: PositiveCount | None = None
    max_cost_usd: PositiveNumber | None = None
    max_turns: PositiveCount | None = None
    max_tokens: PositiveCount | None = None


class LevelOverride(SchemaModel):
    data_fraction: Share | None = None
    step_budget: NonNegativeCount | None = None
    seeds: PositiveCount | None = None


class BudgetOverride(SchemaModel):
    """The amounts the user approves by approving the contract."""

    llm_tokens: PositiveCount
    llm_usd: PositiveNumber | None = None
    gpu_hours: PositiveNumber
    exploration_share: Share | None = None
    false_kill_check_share: Share | None = None


class ContractOverrides(SchemaModel):
    """Everything a contract may change in the config; a field missing here is not its to set."""

    budgets: BudgetOverride
    tasks: dict[TaskType, TaskOverride] = Field(default_factory=dict[TaskType, TaskOverride])
    ladder: dict[FidelityLevel, LevelOverride] = Field(
        default_factory=dict[FidelityLevel, LevelOverride]
    )


class Contract(SchemaModel):
    problem: Problem
    target: Target
    contribution_bar: ContributionBar
    taste: ContractTaste
    evaluation: Evaluation
    resources: Resources
    autonomy: Autonomy
    stop_rules: StopRules
    overrides: ContractOverrides

    @model_validator(mode="after")
    def assert_bar_fits_tier(self) -> Self:
        levels: Sequence[ContributionLevel] = tuple(ContributionLevel)
        lowest_level = MINIMUM_LEVEL_BY_TIER[self.target.tier]
        if levels.index(self.contribution_bar.minimum_level) < levels.index(lowest_level):
            raise ValueError(
                f"contribution_bar.minimum_level: tier {self.target.tier} needs {lowest_level}"
            )
        return self


def to_contract(raw_toml: bytes) -> Contract:
    """Return the contract `raw_toml` holds; raise SchemaViolation when it breaks its schema."""
    return to_validated_tables(Contract, to_toml_tables(raw_toml))
