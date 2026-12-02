"""The fields every result shares."""

import unicodedata
from collections.abc import Iterable
from enum import StrEnum
from itertools import pairwise
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from arf.schemas.base import (
    Identifier,
    NonEmptyText,
    NonNegativeCount,
    RelativePath,
    SchemaModel,
    Sha256,
    assert_unique,
)
from arf.schemas.cost import UNKNOWN_USD, Cost
from arf.schemas.levels import FidelityLevel
from arf.schemas.references import EvidenceRef, RepoPath
from arf.schemas.tasks.task import Harness


class ResultStatus(StrEnum):
    """How a task ended."""

    SUCCESS = "success"
    ERROR = "error"
    SCHEMA_MISMATCH = "schema_mismatch"
    TIMEOUT = "timeout"


class FailureKind(StrEnum):
    """Why a task failed, so the scheduler can tell waiting, retrying and fixing apart."""

    REFUSED = "refused"
    NOT_STARTED = "not_started"
    AUTH_FAILED = "auth_failed"
    RATE_LIMITED = "rate_limited"
    LIMIT_REACHED = "limit_reached"
    WRONG_SHAPE = "wrong_shape"
    UNSAFE_OUTPUT = "unsafe_output"
    SESSION_FAILED = "session_failed"


class ProposedFile(SchemaModel):
    """A file the worker wants written to the campaign repo."""

    repo_path: RepoPath
    workspace_path: RelativePath
    sha256: Sha256


class Measurement(SchemaModel):
    """One score of one run, as the evaluator returned it."""

    run_id: Identifier
    metric: NonEmptyText
    score: float
    seed: NonNegativeCount | None = None
    fidelity_level: FidelityLevel
    evaluator_hash: Sha256


class ActualModel(SchemaModel):
    """The harness and model that answered; on success they must be the requested ones."""

    harness: Literal[Harness.CLAUDE_CODE, Harness.PI, Harness.DIRECT_API]
    model: NonEmptyText


class ResultEnvelope[OutputT: SchemaModel](SchemaModel):
    """What every result says; a task type adds its `task_type` and the shape of `output`."""

    task_id: Identifier
    status: ResultStatus
    failure_reason: NonEmptyText | None = None
    failure_kind: FailureKind | None = None
    files: tuple[ProposedFile, ...]
    measurements: tuple[Measurement, ...]
    evidence: tuple[EvidenceRef, ...]
    cost: Cost
    actual_model: ActualModel | None = None
    output: OutputT | None = None

    @model_validator(mode="after")
    def assert_status_matches_content(self) -> Self:
        is_success = self.status is ResultStatus.SUCCESS
        if is_success != (self.output is not None):
            raise ValueError("output: required on success, not allowed on failure")
        if is_success != (self.failure_reason is None):
            raise ValueError("failure_reason: required on failure, not allowed on success")
        if is_success != (self.failure_kind is None):
            raise ValueError("failure_kind: required on failure, not allowed on success")
        return self

    @model_validator(mode="after")
    def assert_success_knows_its_cost(self) -> Self:
        if self.status is ResultStatus.SUCCESS and self.cost.usd == UNKNOWN_USD:
            raise ValueError("cost.usd: may be unknown only on failure")
        return self

    @model_validator(mode="after")
    def assert_files_are_distinct(self) -> Self:
        disk_paths = [_to_disk_path(file.repo_path) for file in self.files]
        assert_unique(disk_paths, field_name="files")
        clashing_paths = _find_clashing_paths(disk_paths)
        if clashing_paths:
            raise ValueError(f"files: both a file and a folder: {clashing_paths}")
        return self

    @model_validator(mode="after")
    def assert_measurements_agree(self) -> Self:
        assert_unique(
            (
                f"{measured.run_id}/{measured.evaluator_hash}/{measured.metric}"
                for measured in self.measurements
            ),
            field_name="measurements",
        )
        seeds_and_levels: dict[str, tuple[int | None, FidelityLevel]] = {}
        for measured in self.measurements:
            seed_and_level = (measured.seed, measured.fidelity_level)
            if seeds_and_levels.setdefault(measured.run_id, seed_and_level) != seed_and_level:
                raise ValueError(
                    f"measurements: {measured.run_id!r} has two seeds or fidelity levels"
                )
        return self


class UnscoredResultEnvelope[OutputT: SchemaModel](ResultEnvelope[OutputT]):
    """A result of a role that runs nothing, so it has no scores to report."""

    measurements: Annotated[tuple[Measurement, ...], Field(max_length=0)]


def assert_files_proposed(paths: Iterable[str], files: Iterable[ProposedFile]) -> None:
    """Raise ValueError when an output names a file the result does not write."""
    repo_paths = {file.repo_path for file in files}
    missing_paths = [path for path in paths if path not in repo_paths]
    if missing_paths:
        raise ValueError(f"files: output names files that are not proposed: {missing_paths}")


def assert_code_proposed(code_path: str, files: Iterable[ProposedFile]) -> None:
    """Raise ValueError when the result writes neither the file nor anything in the folder."""
    repo_paths = [file.repo_path for file in files]
    if code_path not in repo_paths and not _has_path_under(code_path, repo_paths):
        raise ValueError(f"files: nothing is proposed at {code_path!r}")


def _to_disk_path(path: str) -> str:
    """Some file systems ignore case and how Unicode spells a character."""
    folded = unicodedata.normalize("NFD", path).casefold()
    return unicodedata.normalize("NFC", folded)


def _find_clashing_paths(paths: Iterable[str]) -> list[str]:
    # NUL sorts below every character a path may hold, so a folder sorts right before its contents.
    sorted_paths = sorted(path.replace("/", "\0") for path in paths)
    return [
        folder.replace("\0", "/")
        for folder, next_path in pairwise(sorted_paths)
        if next_path.startswith(f"{folder}\0")
    ]


def _has_path_under(folder: str, paths: Iterable[str]) -> bool:
    return any(path.startswith(f"{folder}/") for path in paths)
