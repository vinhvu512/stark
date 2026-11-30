"""Hyperparameter tuning with a classic optimizer; no LLM."""

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from arf.schemas.base import (
    Identifier,
    NonEmptyText,
    PositiveCount,
    SchemaModel,
    assert_unique,
)
from arf.schemas.tasks.result import ResultEnvelope
from arf.schemas.tasks.task import Harness, LadderTaskEnvelope, Role, TaskType

type ParamValue = bool | int | float | str


class TuningOptimizer(StrEnum):
    """Classic optimizers the tuner can use."""

    OPTUNA = "optuna"
    CMA_ES = "cma_es"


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


ParamRange = Annotated[FloatRange | IntRange | ChoiceRange, Field(discriminator="kind")]


class ParamSetting(SchemaModel):
    name: NonEmptyText
    value: ParamValue


class HyperparameterTuningInput(SchemaModel):
    version_id: Identifier
    search_space: Annotated[tuple[ParamRange, ...], Field(min_length=1)]
    trial_budget: PositiveCount
    metric: NonEmptyText
    optimizer: TuningOptimizer

    @model_validator(mode="after")
    def assert_param_names_unique(self) -> Self:
        assert_unique((param.name for param in self.search_space), field_name="search_space")
        return self


class HyperparameterTuningOutput(SchemaModel):
    best_params: Annotated[tuple[ParamSetting, ...], Field(min_length=1)]
    best_score: float
    trial_count: PositiveCount

    @model_validator(mode="after")
    def assert_param_names_unique(self) -> Self:
        assert_unique((param.name for param in self.best_params), field_name="best_params")
        return self


class HyperparameterTuningTask(LadderTaskEnvelope[HyperparameterTuningInput]):
    task_type: Literal[TaskType.HYPERPARAMETER_TUNING]
    role: Literal[Role.EXECUTION]

    @model_validator(mode="after")
    def assert_routed_to_no_llm(self) -> Self:
        if self.routing.harness is not Harness.NONE:
            raise ValueError("routing.harness: must be 'none', tuning uses no LLM")
        return self


class HyperparameterTuningResult(ResultEnvelope[HyperparameterTuningOutput]):
    task_type: Literal[TaskType.HYPERPARAMETER_TUNING]


def find_hyperparameter_tuning_mismatches(
    task_input: HyperparameterTuningInput, output: HyperparameterTuningOutput
) -> tuple[str, ...]:
    """Tuning covers its search space within the budget, so every direction is tuned equally."""
    mismatches: list[str] = []
    if output.trial_count > task_input.trial_budget:
        mismatches.append(f"output.trial_count: above trial_budget ({task_input.trial_budget})")
    searched_names = {param.name for param in task_input.search_space}
    if {param.name for param in output.best_params} != searched_names:
        mismatches.append("output.best_params: differs from the search space's parameters")
    return tuple(mismatches)
