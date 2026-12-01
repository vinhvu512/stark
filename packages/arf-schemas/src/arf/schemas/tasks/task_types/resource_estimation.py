"""Resource estimation: what a direction or contract will need, per fidelity level."""

from enum import StrEnum
from typing import Literal, Self

from pydantic import model_validator

from arf.schemas.base import Identifier, NonEmptyText, SchemaModel, assert_unique
from arf.schemas.cost import ResourceEstimate
from arf.schemas.references import RepoPath
from arf.schemas.tasks.result import UnscoredResultEnvelope
from arf.schemas.tasks.task import Role, TaskEnvelope, TaskType, assert_paths_readable


class EstimateBasis(StrEnum):
    """Whether real probe runs back the estimate."""

    PREDICTED = "predicted"
    MEASURED = "measured"


class ResourceEstimationInput(SchemaModel):
    """`subject_path` is the idea bundle or contract draft; no probe runs before any probe."""

    subject_path: RepoPath
    probe_run_ids: tuple[Identifier, ...]

    @model_validator(mode="after")
    def assert_run_ids_unique(self) -> Self:
        assert_unique(self.probe_run_ids, field_name="probe_run_ids")
        return self


class ResourceEstimationOutput(SchemaModel):
    """`alternatives` are cheaper options to offer when the user cannot provide the estimate."""

    estimate: ResourceEstimate
    basis: EstimateBasis
    assumptions: tuple[NonEmptyText, ...]
    alternatives: tuple[NonEmptyText, ...]


class ResourceEstimationTask(TaskEnvelope[ResourceEstimationInput]):
    task_type: Literal[TaskType.RESOURCE_ESTIMATION]
    role: Literal[Role.RESOURCE_ESTIMATOR]

    @model_validator(mode="after")
    def assert_inputs_readable(self) -> Self:
        assert_paths_readable([self.input.subject_path], self.input_files)
        return self


class ResourceEstimationResult(UnscoredResultEnvelope[ResourceEstimationOutput]):
    task_type: Literal[TaskType.RESOURCE_ESTIMATION]


def find_resource_estimation_mismatches(
    task_input: ResourceEstimationInput, output: ResourceEstimationOutput
) -> tuple[str, ...]:
    """A measured estimate needs probe runs to measure."""
    if output.basis is EstimateBasis.MEASURED and not task_input.probe_run_ids:
        return ("output.basis: cannot be 'measured' without probe runs in the task",)
    return ()
