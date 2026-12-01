"""Refutation scan: look for prior work that already did the idea."""

from enum import StrEnum
from typing import Literal, Self

from pydantic import model_validator

from arf.schemas.base import Identifier, NonEmptyText, SchemaModel, assert_unique
from arf.schemas.references import PaperRef
from arf.schemas.tasks.result import UnscoredResultEnvelope
from arf.schemas.tasks.task import Role, TaskEnvelope, TaskType


class RefutationVerdict(StrEnum):
    """Whether prior work already did the idea."""

    REFUTED = "refuted"
    NOT_REFUTED = "not_refuted"


class PriorWork(SchemaModel):
    """A paper and how it overlaps the idea."""

    paper: PaperRef
    overlap: NonEmptyText


class RefutationScanInput(SchemaModel):
    idea_id: Identifier
    delta_statement: NonEmptyText


class RefutationScanOutput(SchemaModel):
    verdict: RefutationVerdict
    prior_work: tuple[PriorWork, ...]

    @model_validator(mode="after")
    def assert_prior_work_unique(self) -> Self:
        assert_unique((work.paper.identifier for work in self.prior_work), field_name="prior_work")
        return self

    @model_validator(mode="after")
    def assert_refutation_cites_prior_work(self) -> Self:
        if self.verdict is RefutationVerdict.REFUTED and not self.prior_work:
            raise ValueError("prior_work: required when the verdict is 'refuted'")
        return self


class RefutationScanTask(TaskEnvelope[RefutationScanInput]):
    task_type: Literal[TaskType.REFUTATION_SCAN]
    role: Literal[Role.RED_TEAM]


class RefutationScanResult(UnscoredResultEnvelope[RefutationScanOutput]):
    task_type: Literal[TaskType.REFUTATION_SCAN]
