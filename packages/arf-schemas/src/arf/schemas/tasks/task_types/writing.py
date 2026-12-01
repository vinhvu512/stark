"""Writing: draft or revise paper sections from the claim list."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from arf.schemas.base import (
    Identifier,
    NonEmptyText,
    NonNegativeCount,
    SchemaModel,
    assert_unique,
)
from arf.schemas.references import EvidenceList, RepoPath
from arf.schemas.tasks.result import UnscoredResultEnvelope, assert_files_proposed
from arf.schemas.tasks.task import DirectionTaskEnvelope, Role, TaskType, assert_paths_readable


class Claim(SchemaModel):
    """A statement in the paper and what backs it."""

    claim_id: Identifier
    text: NonEmptyText
    evidence: EvidenceList


class WritingInput(SchemaModel):
    """`revision_round` is 0 for the first draft."""

    sections: Annotated[tuple[NonEmptyText, ...], Field(min_length=1)]
    revision_round: NonNegativeCount
    claim_list_path: RepoPath

    @model_validator(mode="after")
    def assert_sections_unique(self) -> Self:
        assert_unique(self.sections, field_name="sections")
        return self


class WrittenSection(SchemaModel):
    section: NonEmptyText
    path: RepoPath


class WritingOutput(SchemaModel):
    written_sections: Annotated[tuple[WrittenSection, ...], Field(min_length=1)]
    claims: tuple[Claim, ...]

    @model_validator(mode="after")
    def assert_claim_ids_unique(self) -> Self:
        assert_unique((claim.claim_id for claim in self.claims), field_name="claims")
        return self

    @model_validator(mode="after")
    def assert_written_sections_unique(self) -> Self:
        assert_unique(
            (written.section for written in self.written_sections), field_name="written_sections"
        )
        assert_unique(
            (written.path for written in self.written_sections), field_name="written_sections"
        )
        return self


class WritingTask(DirectionTaskEnvelope[WritingInput]):
    task_type: Literal[TaskType.WRITING]
    role: Literal[Role.WRITER]

    @model_validator(mode="after")
    def assert_inputs_readable(self) -> Self:
        assert_paths_readable([self.input.claim_list_path], self.input_files)
        return self


class WritingResult(UnscoredResultEnvelope[WritingOutput]):
    task_type: Literal[TaskType.WRITING]

    @model_validator(mode="after")
    def assert_sections_proposed(self) -> Self:
        if self.output is not None:
            section_paths = [written.path for written in self.output.written_sections]
            assert_files_proposed(section_paths, self.files)
        return self


def find_writing_mismatches(task_input: WritingInput, output: WritingOutput) -> tuple[str, ...]:
    """Every requested section is written, and no other."""
    if {written.section for written in output.written_sections} != set(task_input.sections):
        return ("output.written_sections: differs from the sections the task requested",)
    return ()
