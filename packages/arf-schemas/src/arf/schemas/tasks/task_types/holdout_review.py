"""Holdout review: an independent score of the paper, never used to revise it."""

from typing import Literal, Self

from pydantic import model_validator

from arf.schemas.base import NonEmptyText, SchemaModel
from arf.schemas.references import RepoPath
from arf.schemas.tasks.result import UnscoredResultEnvelope
from arf.schemas.tasks.review_scores import ReviewScores
from arf.schemas.tasks.task import DirectionTaskEnvelope, Role, TaskType, assert_paths_readable


class HoldoutReviewInput(SchemaModel):
    paper_path: RepoPath
    rubric_path: RepoPath


class HoldoutReviewOutput(ReviewScores):
    rationale: NonEmptyText


class HoldoutReviewTask(DirectionTaskEnvelope[HoldoutReviewInput]):
    task_type: Literal[TaskType.HOLDOUT_REVIEW]
    role: Literal[Role.HOLDOUT_REVIEWER]

    @model_validator(mode="after")
    def assert_inputs_readable(self) -> Self:
        assert_paths_readable([self.input.paper_path, self.input.rubric_path], self.input_files)
        return self


class HoldoutReviewResult(UnscoredResultEnvelope[HoldoutReviewOutput]):
    task_type: Literal[TaskType.HOLDOUT_REVIEW]
