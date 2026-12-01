"""Frontier scan in survey mode: what exists and which assumptions nobody has broken."""

from typing import Literal, Self

from pydantic import model_validator

from arf.schemas.base import IsoDate, NonEmptyText, PositiveCount, SchemaModel, assert_unique
from arf.schemas.references import PaperRef, RepoPath
from arf.schemas.tasks.result import UnscoredResultEnvelope, assert_files_proposed
from arf.schemas.tasks.task import Role, TaskEnvelope, TaskType


class FrontierScanInput(SchemaModel):
    topic: NonEmptyText
    published_after: IsoDate
    max_papers: PositiveCount


class FrontierScanOutput(SchemaModel):
    papers: tuple[PaperRef, ...]
    open_assumptions: tuple[NonEmptyText, ...]
    summary_path: RepoPath

    @model_validator(mode="after")
    def assert_papers_unique(self) -> Self:
        assert_unique((paper.identifier for paper in self.papers), field_name="papers")
        return self


class FrontierScanTask(TaskEnvelope[FrontierScanInput]):
    task_type: Literal[TaskType.FRONTIER_SCAN]
    role: Literal[Role.FRONTIER_SCANNER]


class FrontierScanResult(UnscoredResultEnvelope[FrontierScanOutput]):
    task_type: Literal[TaskType.FRONTIER_SCAN]

    @model_validator(mode="after")
    def assert_summary_proposed(self) -> Self:
        if self.output is not None:
            assert_files_proposed([self.output.summary_path], self.files)
        return self


def find_frontier_scan_mismatches(
    task_input: FrontierScanInput, output: FrontierScanOutput
) -> tuple[str, ...]:
    """The scan returns at most the number of papers asked for."""
    if len(output.papers) > task_input.max_papers:
        return (f"output.papers: more than max_papers ({task_input.max_papers})",)
    return ()
