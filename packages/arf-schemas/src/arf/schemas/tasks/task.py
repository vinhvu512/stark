"""The fields every task shares."""

from collections.abc import Iterable, Mapping, Sequence
from enum import StrEnum
from types import MappingProxyType
from typing import ClassVar, Self

from pydantic import model_validator

from arf.schemas.base import (
    Identifier,
    ModelName,
    NonEmptyText,
    PositiveCount,
    PositiveNumber,
    SchemaModel,
    assert_unique,
)
from arf.schemas.levels import FidelityLevel
from arf.schemas.references import RepoPath


class TaskType(StrEnum):
    """The kinds of work the control plane hands out."""

    INTAKE = "intake"
    FRONTIER_SCAN = "frontier_scan"
    IDEA_GENERATION = "idea_generation"
    REFUTATION_SCAN = "refutation_scan"
    TOURNAMENT = "tournament"
    RESOURCE_ESTIMATION = "resource_estimation"
    SEARCH_STEP = "search_step"
    HYPERPARAMETER_TUNING = "hyperparameter_tuning"
    KILL_REVIEW = "kill_review"
    CONTRIBUTION_SCORING = "contribution_scoring"
    WRITING = "writing"
    INTERNAL_REVIEW = "internal_review"
    HOLDOUT_REVIEW = "holdout_review"
    AUDIT = "audit"


class Role(StrEnum):
    """Who runs a task; the sandbox grants permissions per role."""

    INTAKE = "intake"
    FRONTIER_SCANNER = "frontier_scanner"
    IDEA_GENERATOR = "idea_generator"
    RED_TEAM = "red_team"
    TOURNAMENT_JUDGE = "tournament_judge"
    RESOURCE_ESTIMATOR = "resource_estimator"
    EXECUTION = "execution"
    KILL_REVIEWER = "kill_reviewer"
    CONTRIBUTION_SCORER = "contribution_scorer"
    WRITER = "writer"
    INTERNAL_REVIEWER = "internal_reviewer"
    HOLDOUT_REVIEWER = "holdout_reviewer"
    INTEGRITY_AUDITOR = "integrity_auditor"


class Harness(StrEnum):
    """What runs the task; `none` is a task that calls no LLM."""

    CLAUDE_CODE = "claude_code"
    PI = "pi"
    DIRECT_API = "direct_api"
    NONE = "none"


class ModelTier(StrEnum):
    """Model tiers of the Resource Router; `alt` is a second model family."""

    STRONG = "strong"
    MID = "mid"
    ALT = "alt"


# A harness missing here may serve any family.
HARNESS_FAMILIES: Mapping[Harness, frozenset[str]] = MappingProxyType(
    {Harness.CLAUDE_CODE: frozenset({"anthropic"})}
)


class Effort(StrEnum):
    """How much reasoning the model is asked for."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Limits(SchemaModel):
    """What a task may use; a missing turn or token limit means no limit of that kind.

    `max_tokens` counts input and output tokens, without input read from a cache.
    """

    max_wall_seconds: PositiveCount
    max_cost_usd: PositiveNumber
    max_turns: PositiveCount | None = None
    max_tokens: PositiveCount | None = None
    allowed_tools: tuple[NonEmptyText, ...]

    @model_validator(mode="after")
    def assert_tools_unique(self) -> Self:
        assert_unique(self.allowed_tools, field_name="allowed_tools")
        return self


class Routing(SchemaModel):
    """The Resource Router's choice, recorded as what was requested."""

    harness: Harness
    model_tier: ModelTier | None = None
    effort: Effort | None = None

    @model_validator(mode="after")
    def assert_model_settings_match_harness(self) -> Self:
        needs_model = self.harness is not Harness.NONE
        if needs_model != (self.model_tier is not None):
            raise ValueError("model_tier: required unless harness is 'none', then not allowed")
        if needs_model != (self.effort is not None):
            raise ValueError("effort: required unless harness is 'none', then not allowed")
        return self


class ModelChoice(SchemaModel):
    """The model the Resource Router picked for a task and the family it belongs to."""

    family: Identifier
    model: ModelName


class TaskEnvelope[InputT: SchemaModel](SchemaModel):
    """What every task says; a task type adds `task_type`, its one `role` and `input`."""

    can_skip_llm: ClassVar[bool] = False

    task_id: Identifier
    campaign_id: Identifier
    direction_id: Identifier | None = None
    fidelity_level: FidelityLevel | None = None
    input_files: tuple[RepoPath, ...]
    limits: Limits
    routing: Routing
    model_choice: ModelChoice | None = None
    input: InputT

    @model_validator(mode="after")
    def assert_input_files_unique(self) -> Self:
        assert_unique(self.input_files, field_name="input_files")
        return self

    @model_validator(mode="after")
    def assert_has_llm(self) -> Self:
        if self.routing.harness is Harness.NONE and not self.can_skip_llm:
            raise ValueError("routing.harness: this task type needs an LLM")
        return self

    @model_validator(mode="after")
    def assert_model_choice_matches_harness(self) -> Self:
        needs_model = self.routing.harness is not Harness.NONE
        if needs_model != (self.model_choice is not None):
            raise ValueError("model_choice: required unless harness is 'none', then not allowed")
        return self


def assert_paths_readable(paths: Iterable[str], input_files: Sequence[str]) -> None:
    """Raise ValueError when an input names a file the worker may not read."""
    unreadable_paths = [path for path in paths if path not in input_files]
    if unreadable_paths:
        raise ValueError(f"input_files: input names paths that are missing: {unreadable_paths}")


class DirectionTaskEnvelope[InputT: SchemaModel](TaskEnvelope[InputT]):
    """A task that makes no sense without a direction."""

    @model_validator(mode="after")
    def assert_has_direction(self) -> Self:
        if self.direction_id is None:
            raise ValueError("direction_id: required for this task type")
        return self


class LadderTaskEnvelope[InputT: SchemaModel](DirectionTaskEnvelope[InputT]):
    """A task that runs a direction's experiments at one fidelity level."""

    @model_validator(mode="after")
    def assert_has_fidelity_level(self) -> Self:
        if self.fidelity_level is None:
            raise ValueError("fidelity_level: required for this task type")
        return self
