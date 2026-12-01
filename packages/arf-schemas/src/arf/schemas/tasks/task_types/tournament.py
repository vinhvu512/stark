"""Tournament: compare two ideas and pick the stronger one."""

from typing import Literal, Self

from pydantic import model_validator

from arf.schemas.base import Identifier, NonEmptyText, SchemaModel
from arf.schemas.levels import TargetContributionLevel
from arf.schemas.tasks.result import UnscoredResultEnvelope
from arf.schemas.tasks.task import Role, TaskEnvelope, TaskType


class TournamentInput(SchemaModel):
    idea_a_id: Identifier
    idea_b_id: Identifier
    target_contribution_level: TargetContributionLevel
    venue: NonEmptyText

    @model_validator(mode="after")
    def assert_ideas_differ(self) -> Self:
        if self.idea_a_id == self.idea_b_id:
            raise ValueError("idea_b_id: must differ from idea_a_id")
        return self


class TournamentOutput(SchemaModel):
    winner_id: Identifier
    rationale: NonEmptyText


class TournamentTask(TaskEnvelope[TournamentInput]):
    task_type: Literal[TaskType.TOURNAMENT]
    role: Literal[Role.TOURNAMENT_JUDGE]


class TournamentResult(UnscoredResultEnvelope[TournamentOutput]):
    task_type: Literal[TaskType.TOURNAMENT]


def find_tournament_mismatches(
    task_input: TournamentInput, output: TournamentOutput
) -> tuple[str, ...]:
    """The winner is one of the two compared ideas."""
    if output.winner_id not in (task_input.idea_a_id, task_input.idea_b_id):
        return (f"output.winner_id: {output.winner_id!r} is not one of the compared ideas",)
    return ()
