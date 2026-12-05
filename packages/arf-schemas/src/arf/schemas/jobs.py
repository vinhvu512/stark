"""Training jobs on a GPU machine: what to run, how it stands, and what it left (SD §5.3).

A job is not a task. Its report carries no scores: those come from the evaluator, which names a
job's `job_id` as the `run_id` of each score.
"""

import re
from collections.abc import Iterable
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, Field, StringConstraints, model_validator

from arf.schemas.base import (
    Identifier,
    NonEmptyText,
    NonNegativeCount,
    NonNegativeNumber,
    PositiveCount,
    RelativePath,
    SchemaModel,
    Sha256,
    assert_unique,
)

# Docker names a container after the job, and its names stop at 128 characters.
MAX_JOB_ID_LENGTH = 64
JobId = Annotated[
    str,
    StringConstraints(
        max_length=MAX_JOB_ID_LENGTH, pattern=re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*(?![\s\S])")
    ),
]
# Pinned by digest: a tag can be moved to another image after the job was approved.
ImageReference = Annotated[
    str,
    StringConstraints(
        max_length=255,
        pattern=re.compile(r"^[a-z0-9][a-z0-9._/:-]*@sha256:[0-9a-f]{64}(?![\s\S])"),
    ),
]
# A NUL byte cannot cross into a process's argv.
CommandArgument = Annotated[
    str, StringConstraints(pattern=re.compile(r"^(?=[\s\S]*\S)[^\x00]*(?![\s\S])"))
]
JOBS_FOLDER = "jobs"


class JobSpec(SchemaModel):
    """A job to start; `command` runs in `/code`, the folder the job's code is uploaded to.

    `gpu_count` is decided by the Scheduler. `resume_from_job_id` names a finished job of the
    same campaign whose checkpoints the job reads at `/resume`.
    """

    job_id: JobId
    campaign_id: Identifier
    direction_id: Identifier | None = None
    image: ImageReference
    command: Annotated[tuple[CommandArgument, ...], Field(min_length=1)]
    gpu_count: NonNegativeCount
    max_wall_seconds: PositiveCount
    resume_from_job_id: JobId | None = None

    @model_validator(mode="after")
    def assert_resumes_another_job(self) -> Self:
        if self.resume_from_job_id == self.job_id:
            raise ValueError("resume_from_job_id: must name another job")
        return self


class JobState(StrEnum):
    """`lost` is a job whose container disappeared before the job runner saw it end."""

    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    LOST = "lost"


EndedJobState = Literal[JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED, JobState.LOST]
GpuIndices = Annotated[tuple[NonNegativeCount, ...], Field(max_length=64)]


class JobStatus(SchemaModel):
    job_id: JobId
    campaign_id: Identifier
    state: JobState
    gpu_indices: GpuIndices
    started_at: AwareDatetime
    finished_at: AwareDatetime | None

    @model_validator(mode="after")
    def assert_finished_matches_state(self) -> Self:
        is_running = self.state is JobState.RUNNING
        if is_running != (self.finished_at is None):
            raise ValueError("finished_at: required unless the job is running")
        _assert_finished_after_start(self.started_at, self.finished_at)
        return self


class StoredFile(SchemaModel):
    """A file in checkpoint storage; `path` is relative to the storage root."""

    path: RelativePath
    sha256: Sha256
    size_bytes: NonNegativeCount


class JobReport(SchemaModel):
    """What a job left when it ended; only `succeeded` has no `failure_reason`.

    `skipped_paths` were never hashed: links, unreadable files and files past the size caps.
    `unlisted_path_count` counts skipped paths left out: unsafe names, or past the list's cap.
    `gpu_hours` is GPUs held times wall time, the amount a caller adds to `Cost.gpu_hours`.
    """

    job_id: JobId
    campaign_id: Identifier
    direction_id: Identifier | None
    state: EndedJobState
    failure_reason: NonEmptyText | None
    exit_code: int | None
    started_at: AwareDatetime
    finished_at: AwareDatetime
    gpu_indices: GpuIndices
    gpu_hours: NonNegativeNumber
    checkpoints: tuple[StoredFile, ...]
    outputs: tuple[StoredFile, ...]
    skipped_paths: tuple[RelativePath, ...]
    unlisted_path_count: NonNegativeCount
    log_path: RelativePath

    @model_validator(mode="after")
    def assert_reason_matches_state(self) -> Self:
        is_success = self.state is JobState.SUCCEEDED
        if is_success != (self.failure_reason is None):
            raise ValueError("failure_reason: required unless the job succeeded")
        if is_success and self.exit_code != 0:
            raise ValueError("exit_code: must be 0 when the job succeeded")
        if (self.state is JobState.LOST) != (self.exit_code is None):
            raise ValueError("exit_code: required unless the job is lost, then not allowed")
        _assert_finished_after_start(self.started_at, self.finished_at)
        return self

    @model_validator(mode="after")
    def assert_files_in_own_folder(self) -> Self:
        job_folder = to_job_folder(self.job_id)
        _assert_paths_under(
            (stored.path for stored in self.checkpoints),
            f"{job_folder}/checkpoints/",
            "checkpoints",
        )
        _assert_paths_under(
            (stored.path for stored in self.outputs), f"{job_folder}/outputs/", "outputs"
        )
        _assert_paths_under(self.skipped_paths, f"{job_folder}/", "skipped_paths")
        if self.log_path != f"{job_folder}/log.txt":
            raise ValueError(f"log_path: must be {job_folder}/log.txt")
        assert_unique((stored.path for stored in self.checkpoints), field_name="checkpoints")
        assert_unique((stored.path for stored in self.outputs), field_name="outputs")
        return self


class RunScore(SchemaModel):
    """One metric the evaluator measured for a run."""

    metric: NonEmptyText
    score: float


class JobScores(SchemaModel):
    """What the evaluator measured for one job; `job_id` is the `run_id` of each `Measurement`.

    `evaluator_hash` is the fingerprint of the evaluator that ran, and `scored_files_sha256` the
    digest of the report's checkpoints and outputs it read, so a score names the bytes it scored.
    """

    job_id: JobId
    campaign_id: Identifier
    evaluator_hash: Sha256
    scored_files_sha256: Sha256
    scores: Annotated[tuple[RunScore, ...], Field(min_length=1)]
    scored_at: AwareDatetime

    @model_validator(mode="after")
    def assert_metrics_unique(self) -> Self:
        assert_unique((run_score.metric for run_score in self.scores), field_name="scores")
        return self


class CampaignJobs(SchemaModel):
    """Every job of a campaign; a job folder whose files could not be read is named apart."""

    statuses: tuple[JobStatus, ...]
    unreadable_job_ids: tuple[JobId, ...]


def to_job_folder(job_id: str) -> str:
    """The job's folder, relative to the storage root."""
    return f"{JOBS_FOLDER}/{job_id}"


def _assert_finished_after_start(
    started_at: AwareDatetime, finished_at: AwareDatetime | None
) -> None:
    if finished_at is not None and finished_at < started_at:
        raise ValueError("finished_at: before started_at")


def _assert_paths_under(paths: Iterable[str], prefix: str, field_name: str) -> None:
    """Raise ValueError when a path lies outside `prefix`."""
    outside_paths = [path for path in paths if not path.startswith(prefix)]
    if outside_paths:
        raise ValueError(f"{field_name}: outside {prefix}: {outside_paths}")
