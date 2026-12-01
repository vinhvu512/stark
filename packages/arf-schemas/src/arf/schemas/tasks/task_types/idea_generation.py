"""Idea generation: propose research ideas for chosen cells of the idea archive."""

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
from arf.schemas.cost import ResourceEstimate
from arf.schemas.levels import TargetContributionLevel
from arf.schemas.references import PaperRef
from arf.schemas.tasks.result import UnscoredResultEnvelope
from arf.schemas.tasks.task import Role, TaskEnvelope, TaskType


class IdeaOperator(StrEnum):
    """Ways to derive a new idea."""

    BREAK_ASSUMPTION = "break_assumption"
    TRANSFER_MECHANISM = "transfer_mechanism"
    INVERT_FORMULATION = "invert_formulation"
    MERGE_LINES = "merge_lines"


class ArchiveCell(SchemaModel):
    """One cell of the idea archive."""

    contribution_level: TargetContributionLevel
    mechanism_type: NonEmptyText


class NearestNeighbor(SchemaModel):
    """A close paper and why the idea differs from it."""

    paper: PaperRef
    difference: NonEmptyText


class IdeaBundle(SchemaModel):
    """One idea with everything needed to filter, refute and cost it."""

    idea_id: Identifier
    operator: IdeaOperator
    delta_statement: NonEmptyText
    hypothesis: NonEmptyText
    target_contribution_level: TargetContributionLevel
    mechanism_type: NonEmptyText
    nearest_neighbors: Annotated[tuple[NearestNeighbor, ...], Field(min_length=1)]
    cheapest_refuting_experiment: NonEmptyText
    resource_estimate: ResourceEstimate

    @model_validator(mode="after")
    def assert_neighbors_unique(self) -> Self:
        assert_unique(
            (neighbor.paper.identifier for neighbor in self.nearest_neighbors),
            field_name="nearest_neighbors",
        )
        return self


class IdeaGenerationInput(SchemaModel):
    operators: Annotated[tuple[IdeaOperator, ...], Field(min_length=1)]
    target_cells: Annotated[tuple[ArchiveCell, ...], Field(min_length=1)]
    idea_count: PositiveCount

    @model_validator(mode="after")
    def assert_operators_and_cells_unique(self) -> Self:
        assert_unique(self.operators, field_name="operators")
        cell_labels = (
            f"{cell.contribution_level}/{cell.mechanism_type}" for cell in self.target_cells
        )
        assert_unique(cell_labels, field_name="target_cells")
        return self


class IdeaGenerationOutput(SchemaModel):
    ideas: tuple[IdeaBundle, ...]

    @model_validator(mode="after")
    def assert_idea_ids_unique(self) -> Self:
        assert_unique((idea.idea_id for idea in self.ideas), field_name="ideas")
        return self


class IdeaGenerationTask(TaskEnvelope[IdeaGenerationInput]):
    task_type: Literal[TaskType.IDEA_GENERATION]
    role: Literal[Role.IDEA_GENERATOR]


class IdeaGenerationResult(UnscoredResultEnvelope[IdeaGenerationOutput]):
    task_type: Literal[TaskType.IDEA_GENERATION]


def find_idea_generation_mismatches(
    task_input: IdeaGenerationInput, output: IdeaGenerationOutput
) -> tuple[str, ...]:
    """The ideas stay within the count, operators and archive cells asked for."""
    mismatches: list[str] = []
    if len(output.ideas) > task_input.idea_count:
        mismatches.append(f"output.ideas: more than idea_count ({task_input.idea_count})")
    if not {idea.operator for idea in output.ideas} <= set(task_input.operators):
        mismatches.append("output.ideas.operator: not one the task asked for")
    target_cells = {
        (cell.contribution_level, cell.mechanism_type) for cell in task_input.target_cells
    }
    idea_cells = {(idea.target_contribution_level, idea.mechanism_type) for idea in output.ideas}
    if not idea_cells <= target_cells:
        mismatches.append("output.ideas: outside the archive cells the task asked for")
    return tuple(mismatches)
