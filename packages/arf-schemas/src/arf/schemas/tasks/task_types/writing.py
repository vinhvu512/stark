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


class WritingOutput(SchemaModel):
    section_paths: Annotated[tuple[RepoPath, ...], Field(min_length=1)]
    claims: tuple[Claim, ...]

    @model_validator(mode="after")
    def assert_claim_ids_unique(self) -> Self:
        assert_unique((claim.claim_id for claim in self.claims), field_name="claims")
        return self

    @model_validator(mode="after")
    def assert_section_paths_unique(self) -> Self:
        assert_unique(self.section_paths, field_name="section_paths")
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
            assert_files_proposed(self.output.section_paths, self.files)
        return self
