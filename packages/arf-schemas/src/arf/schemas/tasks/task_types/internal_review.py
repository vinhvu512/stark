"""Internal review: feedback used to revise the paper."""

from enum import StrEnum
from typing import Literal, Self

from pydantic import model_validator

from arf.schemas.base import NonEmptyText, NonNegativeCount, SchemaModel
from arf.schemas.references import RepoPath
from arf.schemas.tasks.result import UnscoredResultEnvelope
from arf.schemas.tasks.review_scores import ReviewScores
from arf.schemas.tasks.task import DirectionTaskEnvelope, Role, TaskType, assert_paths_readable


class CommentSeverity(StrEnum):
    """How much a comment matters for the revision."""

    MAJOR = "major"
    MINOR = "minor"


class ReviewComment(SchemaModel):
    location: NonEmptyText
    comment: NonEmptyText
    severity: CommentSeverity


class InternalReviewInput(SchemaModel):
    paper_path: RepoPath
    rubric_path: RepoPath
    revision_round: NonNegativeCount


class InternalReviewOutput(ReviewScores):
    comments: tuple[ReviewComment, ...]


class InternalReviewTask(DirectionTaskEnvelope[InternalReviewInput]):
    task_type: Literal[TaskType.INTERNAL_REVIEW]
    role: Literal[Role.INTERNAL_REVIEWER]

    @model_validator(mode="after")
    def assert_inputs_readable(self) -> Self:
        assert_paths_readable([self.input.paper_path, self.input.rubric_path], self.input_files)
        return self


class InternalReviewResult(UnscoredResultEnvelope[InternalReviewOutput]):
    task_type: Literal[TaskType.INTERNAL_REVIEW]
