"""Hyperparameter tuning with a classic optimizer; no LLM."""

from collections.abc import Sequence
from enum import StrEnum
from typing import Annotated, ClassVar, Literal, Self, assert_never

from pydantic import Field, model_validator

from arf.schemas.base import (
    Identifier,
    NonEmptyText,
    PositiveCount,
    SchemaModel,
    assert_unique,
)
from arf.schemas.tasks.result import Measurement, ResultEnvelope
from arf.schemas.tasks.task import Harness, LadderTaskEnvelope, Role, TaskType

type ParamValue = bool | int | float | str


class TuningOptimizer(StrEnum):
    """Classic optimizers the tuner can use."""

    OPTUNA = "optuna"
    CMA_ES = "cma_es"


class MetricGoal(StrEnum):
    """Whether a higher or a lower score is better."""

    MAXIMIZE = "maximize"
    MINIMIZE = "minimize"


class NumericRange[BoundT: (int, float)](SchemaModel):
    """Shared by the two numeric ranges; a log scale needs positive bounds."""

    name: NonEmptyText
    low: BoundT
    high: BoundT
    is_log_scale: bool

    @model_validator(mode="after")
    def assert_bounds_usable(self) -> Self:
        if self.low >= self.high:
            raise ValueError("low: must be below high")
        if self.is_log_scale and self.low <= 0:
            raise ValueError("low: must be positive on a log scale")
        return self


class FloatRange(NumericRange[float]):
    kind: Literal["float"]


class IntRange(NumericRange[int]):
    kind: Literal["int"]


class ChoiceRange(SchemaModel):
    kind: Literal["choice"]
    name: NonEmptyText
    choices: Annotated[tuple[ParamValue, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def assert_choices_unique(self) -> Self:
        # `repr` keeps 1, 1.0 and True apart; they compare equal.
        assert_unique((repr(choice) for choice in self.choices), field_name="choices")
        return self


ParamRange = Annotated[FloatRange | IntRange | ChoiceRange, Field(discriminator="kind")]


class ParamSetting(SchemaModel):
    name: NonEmptyText
    setting: ParamValue


class HyperparameterTuningInput(SchemaModel):
    version_id: Identifier
    search_space: Annotated[tuple[ParamRange, ...], Field(min_length=1)]
    trial_budget: PositiveCount
    metric: NonEmptyText
    metric_goal: MetricGoal
    optimizer: TuningOptimizer

    @model_validator(mode="after")
    def assert_param_names_unique(self) -> Self:
        assert_unique((param.name for param in self.search_space), field_name="search_space")
        return self

    @model_validator(mode="after")
    def assert_optimizer_handles_search_space(self) -> Self:
        has_choice = any(isinstance(param, ChoiceRange) for param in self.search_space)
        if self.optimizer is TuningOptimizer.CMA_ES and has_choice:
            raise ValueError("search_space: cma_es cannot search a choice")
        return self


class HyperparameterTuningOutput(SchemaModel):
    best_params: Annotated[tuple[ParamSetting, ...], Field(min_length=1)]
    best_run_id: Identifier
    best_score: float
    trial_count: PositiveCount

    @model_validator(mode="after")
    def assert_param_names_unique(self) -> Self:
        assert_unique((param.name for param in self.best_params), field_name="best_params")
        return self


class HyperparameterTuningTask(LadderTaskEnvelope[HyperparameterTuningInput]):
    task_type: Literal[TaskType.HYPERPARAMETER_TUNING]
    role: Literal[Role.EXECUTION]
    can_skip_llm: ClassVar[bool] = True

    @model_validator(mode="after")
    def assert_routed_to_no_llm(self) -> Self:
        if self.routing.harness is not Harness.NONE:
            raise ValueError("routing.harness: must be 'none', tuning uses no LLM")
        return self


class HyperparameterTuningResult(ResultEnvelope[HyperparameterTuningOutput]):
    task_type: Literal[TaskType.HYPERPARAMETER_TUNING]


def find_hyperparameter_tuning_mismatches(
    task_input: HyperparameterTuningInput,
    output: HyperparameterTuningOutput,
    measurements: Sequence[Measurement],
) -> tuple[str, ...]:
    """Tuning covers its search space within the budget, so every direction is tuned equally."""
    mismatches: list[str] = []
    if output.trial_count > task_input.trial_budget:
        mismatches.append(f"output.trial_count: above trial_budget ({task_input.trial_budget})")
    searched_names = {param.name for param in task_input.search_space}
    if {param.name for param in output.best_params} != searched_names:
        mismatches.append("output.best_params: differs from the search space's parameters")
    mismatches.extend(_find_best_run_mismatches(task_input, output, measurements))
    return tuple(mismatches)


def _find_best_run_mismatches(
    task_input: HyperparameterTuningInput,
    output: HyperparameterTuningOutput,
    measurements: Sequence[Measurement],
) -> tuple[str, ...]:
    """Scores compare only within one evaluator version."""
    candidates = [measured for measured in measurements if measured.metric == task_input.metric]
    best_run = _find_measurement(candidates, output.best_run_id, output.best_score)
    if best_run is None:
        return (f"output.best_run_id: did not measure best_score for {task_input.metric!r}",)
    comparable_scores = [
        measured.score
        for measured in candidates
        if measured.evaluator_hash == best_run.evaluator_hash
    ]
    if best_run.score != _calculate_best_score(comparable_scores, task_input.metric_goal):
        return (f"output.best_score: another run is better, the goal is {task_input.metric_goal}",)
    return ()


def _find_measurement(
    measurements: Sequence[Measurement], run_id: str, score: float
) -> Measurement | None:
    for measured in measurements:
        if measured.run_id == run_id and measured.score == score:
            return measured
    return None


def _calculate_best_score(scores: Sequence[float], metric_goal: MetricGoal) -> float:
    match metric_goal:
        case MetricGoal.MAXIMIZE:
            return max(scores)
        case MetricGoal.MINIMIZE:
            return min(scores)
        case _:
            assert_never(metric_goal)
