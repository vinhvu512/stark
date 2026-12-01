"""Intake: turn the user's input into a Research Contract draft."""

from typing import Literal, Self

from pydantic import model_validator

from arf.schemas.base import NonEmptyText, SchemaModel
from arf.schemas.cost import ResourceEstimate
from arf.schemas.references import RepoPath
from arf.schemas.tasks.result import UnscoredResultEnvelope, assert_files_proposed
from arf.schemas.tasks.task import Role, TaskEnvelope, TaskType


class UserAnswer(SchemaModel):
    question: NonEmptyText
    answer: NonEmptyText


class IntakeInput(SchemaModel):
    """The user's material is in `input_files`; `user_answers` is empty on the first pass."""

    user_answers: tuple[UserAnswer, ...]


class IntakeOutput(SchemaModel):
    underlying_problem: NonEmptyText
    hidden_assumptions: tuple[NonEmptyText, ...]
    questions_for_user: tuple[NonEmptyText, ...]
    contract_draft_path: RepoPath
    resource_estimate: ResourceEstimate


class IntakeTask(TaskEnvelope[IntakeInput]):
    task_type: Literal[TaskType.INTAKE]
    role: Literal[Role.INTAKE]


class IntakeResult(UnscoredResultEnvelope[IntakeOutput]):
    task_type: Literal[TaskType.INTAKE]

    @model_validator(mode="after")
    def assert_contract_draft_proposed(self) -> Self:
        if self.output is not None:
            assert_files_proposed([self.output.contract_draft_path], self.files)
        return self


def find_intake_mismatches(task_input: IntakeInput, output: IntakeOutput) -> tuple[str, ...]:
    """Intake asks the user at most one round of questions."""
    if task_input.user_answers and output.questions_for_user:
        return ("output.questions_for_user: must be empty, the user was already asked once",)
    return ()
