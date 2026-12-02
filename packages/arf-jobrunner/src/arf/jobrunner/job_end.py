"""How a job stands and how it ended, decided from what Docker and the job folder say; no I/O."""

import datetime
import re
from collections.abc import Mapping, Sequence
from typing import NamedTuple, cast

from arf.jobrunner.docker_command import LABEL_PREFIX
from arf.schemas.base import is_safe_path
from arf.schemas.jobs import (
    EndedJobState,
    JobReport,
    JobSpec,
    JobState,
    JobStatus,
    StoredFile,
    to_job_folder,
)

RUNNING_DOCKER_STATES = frozenset({"running", "restarting", "paused"})
NEVER_STARTED_DOCKER_STATE = "created"
WALL_LIMIT_EXIT_CODE = 124
KILLED_EXIT_CODE = 137
CANCELLED_REASON = "cancelled on request"
LOST_REASON = "the container disappeared before the job runner saw it end"
NEVER_STARTED_REASON = "the container never started"
OUT_OF_MEMORY_REASON = "out of memory"
# Docker writes nanoseconds and Python reads at most microseconds.
EXTRA_DIGITS_PATTERN = re.compile(r"(\.\d{6})\d+")
ZERO_TIME_PREFIX = "0001-01-01"


class ContainerFacts(NamedTuple):
    """What `docker inspect` says about a job's container; times are None until they happen."""

    container_id: str
    docker_state: str
    exit_code: int
    is_oom_killed: bool
    started_at: datetime.datetime | None
    finished_at: datetime.datetime | None
    labels: Mapping[str, str]

    @property
    def gpu_indices(self) -> tuple[int, ...]:
        gpus = self.labels.get(f"{LABEL_PREFIX}gpus", "")
        return tuple(int(index) for index in gpus.split(",") if index)

    @property
    def deadline(self) -> datetime.datetime:
        seconds = int(self.labels[f"{LABEL_PREFIX}deadline"])
        return datetime.datetime.fromtimestamp(seconds, datetime.UTC)

    @property
    def is_running(self) -> bool:
        return self.docker_state in RUNNING_DOCKER_STATES


class JobEnd(NamedTuple):
    """How a job ended; `exit_code` None means its container was gone before anyone saw it end."""

    exit_code: int | None
    is_oom_killed: bool
    is_never_started: bool
    finished_at: datetime.datetime
    cancel_requested_at: datetime.datetime | None
    is_wall_limit_killed: bool


class StartedJob(NamedTuple):
    """What `started.json` records."""

    gpu_indices: tuple[int, ...]
    started_at: datetime.datetime


class StoredTree(NamedTuple):
    """`unlisted_count` counts skipped paths not in `skipped_paths`."""

    files: tuple[StoredFile, ...]
    skipped_paths: tuple[str, ...]
    unlisted_count: int


def to_docker_time(text: str) -> datetime.datetime | None:
    """A time from `docker inspect`; its zero date means "not yet"."""
    if text.startswith(ZERO_TIME_PREFIX):
        return None
    return datetime.datetime.fromisoformat(EXTRA_DIGITS_PATTERN.sub(r"\1", text))


def to_container_facts(inspected: Mapping[str, object]) -> ContainerFacts:
    """One entry of `docker inspect`'s JSON list."""
    state = cast(Mapping[str, object], inspected["State"])
    config = cast(Mapping[str, object], inspected["Config"])
    labels = cast(Mapping[str, str] | None, config.get("Labels")) or {}
    return ContainerFacts(
        container_id=str(inspected["Id"]),
        docker_state=str(state["Status"]),
        exit_code=int(cast(int, state["ExitCode"])),
        is_oom_killed=bool(state.get("OOMKilled", False)),
        started_at=to_docker_time(str(state["StartedAt"])),
        finished_at=to_docker_time(str(state["FinishedAt"])),
        labels=dict(labels),
    )


def to_end_state(
    end: JobEnd, *, wall_limit_at: datetime.datetime, max_wall_seconds: int
) -> tuple[EndedJobState, str | None]:
    """The end state and its reason; a job that ended before the cancel request keeps its end."""
    if end.exit_code is None:
        return JobState.LOST, LOST_REASON
    if end.is_never_started:
        return JobState.FAILED, NEVER_STARTED_REASON
    if _is_cancelled(end):
        return JobState.CANCELLED, CANCELLED_REASON
    if end.exit_code == 0:
        return JobState.SUCCEEDED, None
    if _is_wall_limit(end, wall_limit_at):
        return JobState.FAILED, f"wall limit of {max_wall_seconds} s reached"
    if end.is_oom_killed:
        return JobState.FAILED, OUT_OF_MEMORY_REASON
    return JobState.FAILED, f"exit code {end.exit_code}"


def _is_cancelled(end: JobEnd) -> bool:
    """Cancelled whatever the exit code, when the request came before the job ended."""
    return end.cancel_requested_at is not None and end.cancel_requested_at <= end.finished_at


def _is_wall_limit(end: JobEnd, wall_limit_at: datetime.datetime) -> bool:
    """`timeout` exits 124 on the limit, or 137 when the job ignored SIGTERM and was killed."""
    if end.is_wall_limit_killed or end.exit_code == WALL_LIMIT_EXIT_CODE:
        return True
    return end.exit_code == KILLED_EXIT_CODE and end.finished_at >= wall_limit_at


def to_job_end(
    facts: ContainerFacts | None,
    *,
    now: datetime.datetime,
    cancel_requested_at: datetime.datetime | None,
    is_wall_limit_killed: bool,
) -> JobEnd:
    """`facts` None is a container the daemon said is gone; `now` is the server's time."""
    if facts is None:
        return JobEnd(None, False, False, now, cancel_requested_at, is_wall_limit_killed)
    return JobEnd(
        exit_code=facts.exit_code,
        is_oom_killed=facts.is_oom_killed,
        is_never_started=facts.docker_state == NEVER_STARTED_DOCKER_STATE,
        finished_at=facts.finished_at or now,
        cancel_requested_at=cancel_requested_at,
        is_wall_limit_killed=is_wall_limit_killed,
    )


def to_wall_limit_time(spec: JobSpec, started: StartedJob) -> datetime.datetime:
    """When `timeout` in the container sends SIGTERM."""
    return started.started_at + datetime.timedelta(seconds=spec.max_wall_seconds)


def to_latest_end(spec: JobSpec, started: StartedJob, grace_seconds: int) -> datetime.datetime:
    """The latest a job can have run: `timeout` kills it one grace period after the limit."""
    return to_wall_limit_time(spec, started) + datetime.timedelta(seconds=grace_seconds)


def calculate_gpu_hours(
    gpu_count: int, started_at: datetime.datetime, finished_at: datetime.datetime
) -> float:
    hours = max((finished_at - started_at).total_seconds(), 0.0) / 3600
    return gpu_count * hours


def build_report(
    spec: JobSpec,
    *,
    started: StartedJob,
    end: JobEnd,
    trees: tuple[StoredTree, StoredTree],
) -> JobReport:
    """`trees` are the checkpoints and the outputs, in that order."""
    checkpoints, outputs = trees
    state, reason = to_end_state(
        end,
        wall_limit_at=to_wall_limit_time(spec, started),
        max_wall_seconds=spec.max_wall_seconds,
    )
    finished_at = max(end.finished_at, started.started_at)
    return JobReport(
        job_id=spec.job_id,
        campaign_id=spec.campaign_id,
        direction_id=spec.direction_id,
        state=state,
        failure_reason=reason,
        exit_code=end.exit_code,
        started_at=started.started_at,
        finished_at=finished_at,
        gpu_indices=started.gpu_indices,
        gpu_hours=calculate_gpu_hours(len(started.gpu_indices), started.started_at, finished_at),
        checkpoints=checkpoints.files,
        outputs=outputs.files,
        skipped_paths=checkpoints.skipped_paths + outputs.skipped_paths,
        unlisted_path_count=checkpoints.unlisted_count + outputs.unlisted_count,
        log_path=f"{to_job_folder(spec.job_id)}/log.txt",
    )


def to_report_status(report: JobReport) -> JobStatus:
    return JobStatus(
        job_id=report.job_id,
        campaign_id=report.campaign_id,
        state=report.state,
        gpu_indices=report.gpu_indices,
        started_at=report.started_at,
        finished_at=report.finished_at,
    )


def to_running_status(spec: JobSpec, started: StartedJob) -> JobStatus:
    return JobStatus(
        job_id=spec.job_id,
        campaign_id=spec.campaign_id,
        state=JobState.RUNNING,
        gpu_indices=started.gpu_indices,
        started_at=started.started_at,
        finished_at=None,
    )


def to_ended_status(spec: JobSpec, *, started: StartedJob, end: JobEnd) -> JobStatus:
    """The status of a job that ended but has no report yet."""
    state, _ = to_end_state(
        end,
        wall_limit_at=to_wall_limit_time(spec, started),
        max_wall_seconds=spec.max_wall_seconds,
    )
    return JobStatus(
        job_id=spec.job_id,
        campaign_id=spec.campaign_id,
        state=state,
        gpu_indices=started.gpu_indices,
        started_at=started.started_at,
        finished_at=max(end.finished_at, started.started_at),
    )


def to_stored_tree(hashed: Mapping[str, object], *, folder_path: str) -> StoredTree:
    """The answer of the `hash-tree` helper, with paths made relative to the storage root.

    `folder_path` is the hashed folder relative to the storage root. A job picks its own file
    names, so a name a report cannot hold is counted as unlisted instead of failing the report.
    """
    entries = cast(Sequence[Mapping[str, object]], hashed["files"])
    skipped = [f"{folder_path}/{path}" for path in cast(Sequence[str], hashed["skipped"])]
    files: list[StoredFile] = []
    for entry in entries:
        path = f"{folder_path}/{entry['path']}"
        if is_safe_path(path):
            files.append(StoredFile.model_validate({**entry, "path": path}))
        else:
            skipped.append(path)
    listed = tuple(path for path in skipped if is_safe_path(path))
    unlisted = int(cast(int, hashed["unlisted"])) + len(skipped) - len(listed)
    return StoredTree(files=tuple(files), skipped_paths=listed, unlisted_count=unlisted)
