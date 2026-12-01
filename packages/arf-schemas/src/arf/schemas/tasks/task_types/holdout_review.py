"""Holdout review: an independent score of the paper, never used to revise it."""

from typing import Literal, Self

from pydantic import model_validator

from arf.schemas.base import NonEmptyText
from arf.schemas.tasks.result import UnscoredResultEnvelope
from arf.schemas.tasks.review_scores import ReviewInput, ReviewScores
from arf.schemas.tasks.task import DirectionTaskEnvelope, Role, TaskType


class HoldoutReviewInput(ReviewInput):
    """Nothing beyond the shared review input: this reviewer never sees how the paper was made."""


class HoldoutReviewOutput(ReviewScores):
    rationale: NonEmptyText


class HoldoutReviewTask(DirectionTaskEnvelope[HoldoutReviewInput]):
    task_type: Literal[TaskType.HOLDOUT_REVIEW]
    role: Literal[Role.HOLDOUT_REVIEWER]

    @model_validator(mode="after")
    def assert_only_paper_and_rubric_readable(self) -> Self:
        if set(self.input_files) != {self.input.paper_path, self.input.rubric_path}:
            raise ValueError("input_files: must be exactly the paper and the rubric")
        return self


class HoldoutReviewResult(UnscoredResultEnvelope[HoldoutReviewOutput]):
    task_type: Literal[TaskType.HOLDOUT_REVIEW]
