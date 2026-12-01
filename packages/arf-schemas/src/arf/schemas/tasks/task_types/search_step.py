"""Search step: make and run one new version of a direction's experiment code."""

from collections.abc import Iterable
from enum import StrEnum
from typing import Literal, Self

from pydantic import model_validator

from arf.schemas.base import Identifier, NonEmptyText, SchemaModel
from arf.schemas.references import RepoPath
from arf.schemas.tasks.result import Measurement, ResultEnvelope, assert_code_proposed
from arf.schemas.tasks.task import LadderTaskEnvelope, Role, TaskType


class SearchStepKind(StrEnum):
    """A first draft, a fix for a crashed run, or an improvement."""

    DRAFT = "draft"
    FIX = "fix"
    IMPROVE = "improve"


class SearchStepInput(SchemaModel):
    """`main_metric` ranks the directions.

    `mechanism_metric` is the quantity the idea claims to change, when there is one.
    """

    step_kind: SearchStepKind
    parent_version_id: Identifier | None = None
    main_metric: NonEmptyText
    mechanism_metric: NonEmptyText | None = None

    @model_validator(mode="after")
    def assert_parent_matches_step_kind(self) -> Self:
        is_draft = self.step_kind is SearchStepKind.DRAFT
        if is_draft != (self.parent_version_id is None):
            raise ValueError("parent_version_id: required unless step_kind is 'draft'")
        return self


class SearchStepOutput(SchemaModel):
    """`code_path` is a file or the version's folder; `crash_reason` is null when its run finished.

    A crashed version is still a success of the task: a `fix` step can build on it.
    """

    version_id: Identifier
    parent_version_id: Identifier | None = None
    code_path: RepoPath
    change_summary: NonEmptyText
    crash_reason: NonEmptyText | None

    @model_validator(mode="after")
    def assert_version_is_new(self) -> Self:
        if self.version_id == self.parent_version_id:
            raise ValueError("version_id: must differ from parent_version_id")
        return self


class SearchStepTask(LadderTaskEnvelope[SearchStepInput]):
    task_type: Literal[TaskType.SEARCH_STEP]
    role: Literal[Role.EXECUTION]


class SearchStepResult(ResultEnvelope[SearchStepOutput]):
    task_type: Literal[TaskType.SEARCH_STEP]

    @model_validator(mode="after")
    def assert_version_proposed(self) -> Self:
        if self.output is not None:
            assert_code_proposed(self.output.code_path, self.files)
        return self


def find_search_step_mismatches(
    task_input: SearchStepInput, output: SearchStepOutput, measurements: Iterable[Measurement]
) -> tuple[str, ...]:
    """The version builds on the named parent and, unless it crashed, was measured."""
    mismatches: list[str] = []
    if output.parent_version_id != task_input.parent_version_id:
        mismatches.append("output.parent_version_id: differs from the parent the task named")
    if output.crash_reason is None:
        mismatches.extend(_find_missing_measurements(task_input, measurements))
    return tuple(mismatches)


def _find_missing_measurements(
    task_input: SearchStepInput, measurements: Iterable[Measurement]
) -> tuple[str, ...]:
    measured_metrics = {measured.metric for measured in measurements}
    return tuple(
        f"measurements: {metric!r} was not measured"
        for metric in (task_input.main_metric, task_input.mechanism_metric)
        if metric is not None and metric not in measured_metrics
    )
