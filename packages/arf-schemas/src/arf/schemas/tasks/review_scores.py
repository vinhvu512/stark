"""The scale a review task sets and the scores both reviewers return on it."""

from typing import Annotated, Self

from pydantic import Field, model_validator

from arf.schemas.base import (
    NonEmptyText,
    NonNegativeNumber,
    PositiveNumber,
    SchemaModel,
    assert_unique,
)
from arf.schemas.references import RepoPath


class CriterionScore(SchemaModel):
    criterion: NonEmptyText
    score: NonNegativeNumber


class ReviewInput(SchemaModel):
    """`paper_path` is the one compiled paper.

    The task sets the scale, so scores compare across rounds and reviewers.
    """

    paper_path: RepoPath
    rubric_path: RepoPath
    score_scale_max: PositiveNumber
    criteria: Annotated[tuple[NonEmptyText, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def assert_criteria_unique(self) -> Self:
        assert_unique(self.criteria, field_name="criteria")
        return self


class ReviewScores(SchemaModel):
    """Scores from 0 to the task's `score_scale_max`, one per criterion and one overall."""

    score: NonNegativeNumber
    criterion_scores: Annotated[tuple[CriterionScore, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def assert_criteria_unique(self) -> Self:
        assert_unique(
            (scored.criterion for scored in self.criterion_scores), field_name="criterion_scores"
        )
        return self


def find_review_mismatches(task_input: ReviewInput, output: ReviewScores) -> tuple[str, ...]:
    """Every criterion the task named is scored, within the task's scale."""
    mismatches: list[str] = []
    if {scored.criterion for scored in output.criterion_scores} != set(task_input.criteria):
        mismatches.append("output.criterion_scores: differs from the criteria the task named")
    highest_score = max(output.score, *(scored.score for scored in output.criterion_scores))
    if highest_score > task_input.score_scale_max:
        mismatches.append(f"output.score: {highest_score} is above score_scale_max")
    return tuple(mismatches)
