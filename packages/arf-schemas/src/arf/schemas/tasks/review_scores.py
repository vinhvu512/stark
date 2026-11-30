"""Scores the internal and the holdout reviewer both return."""

from typing import Annotated, Self

from pydantic import Field, model_validator

from arf.schemas.base import (
    NonEmptyText,
    NonNegativeNumber,
    PositiveNumber,
    SchemaModel,
    assert_unique,
)


class CriterionScore(SchemaModel):
    criterion: NonEmptyText
    score: NonNegativeNumber


class ReviewScores(SchemaModel):
    """Scores from 0 to the top of the venue's scale."""

    score: NonNegativeNumber
    score_scale_max: PositiveNumber
    criterion_scores: Annotated[tuple[CriterionScore, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def assert_scores_within_scale(self) -> Self:
        assert_unique(
            (scored.criterion for scored in self.criterion_scores), field_name="criterion_scores"
        )
        highest_score = max(self.score, *(scored.score for scored in self.criterion_scores))
        if highest_score > self.score_scale_max:
            raise ValueError(f"score: {highest_score} is above score_scale_max")
        return self
