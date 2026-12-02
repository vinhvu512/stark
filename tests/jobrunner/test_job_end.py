import datetime
from typing import Any

import pytest

from arf.jobrunner.job_end import (
    JobEnd,
    StartedJob,
    StoredTree,
    build_report,
    calculate_gpu_hours,
    to_container_facts,
    to_docker_time,
    to_end_state,
    to_ended_status,
    to_job_end,
    to_latest_end,
    to_stored_tree,
)
from arf.schemas.jobs import JobSpec, JobState

UTC = datetime.UTC
STARTED_AT = datetime.datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
WALL_LIMIT_AT = STARTED_AT + datetime.timedelta(seconds=600)
SPEC = JobSpec(
    job_id="job-1",
    campaign_id="campaign-1",
    image="python:3.12-slim@sha256:" + "a" * 64,
    command=("python3", "train.py"),
    gpu_count=1,
    max_wall_seconds=600,
)
STARTED = StartedJob(gpu_indices=(0,), started_at=STARTED_AT)
EMPTY_TREE = StoredTree(files=(), skipped_paths=(), unlisted_count=0)


def to_end(**changes: Any) -> JobEnd:
    fields: dict[str, Any] = {
        "exit_code": 0,
        "is_oom_killed": False,
        "is_never_started": False,
        "finished_at": STARTED_AT + datetime.timedelta(seconds=60),
        "cancel_requested_at": None,
        "is_wall_limit_killed": False,
    }
    return JobEnd(**{**fields, **changes})


def test_docker_times_read_nanoseconds_and_the_zero_date() -> None:
    moment = to_docker_time("2026-12-02T10:00:00.123456789Z")
    assert moment == datetime.datetime(2026, 12, 2, 10, 0, 0, 123456, tzinfo=UTC)
    assert to_docker_time("0001-01-01T00:00:00Z") is None


def test_container_facts_read_labels_state_and_times() -> None:
    facts = to_container_facts(
        {
            "Id": "abc",
            "State": {
                "Status": "exited",
                "ExitCode": 3,
                "OOMKilled": True,
                "StartedAt": "2026-12-02T10:00:00Z",
                "FinishedAt": "0001-01-01T00:00:00Z",
            },
            "Config": {"Labels": {"arf.gpus": "0,1", "arf.deadline": "1800000000"}},
        }
    )
    assert (facts.exit_code, facts.is_oom_killed, facts.finished_at) == (3, True, None)
    assert facts.gpu_indices == (0, 1)
    assert facts.deadline == datetime.datetime.fromtimestamp(1_800_000_000, UTC)
    assert not facts.is_running


@pytest.mark.parametrize(
    ("changes", "state", "reason"),
    [
        ({}, JobState.SUCCEEDED, None),
        ({"exit_code": 1}, JobState.FAILED, "exit code 1"),
        ({"exit_code": 124}, JobState.FAILED, "wall limit of 600 s reached"),
        (
            {"exit_code": 137, "finished_at": WALL_LIMIT_AT + datetime.timedelta(seconds=30)},
            JobState.FAILED,
            "wall limit of 600 s reached",
        ),
        ({"exit_code": 137}, JobState.FAILED, "exit code 137"),
        (
            {"exit_code": 137, "is_wall_limit_killed": True},
            JobState.FAILED,
            "wall limit of 600 s reached",
        ),
        ({"exit_code": 137, "is_oom_killed": True}, JobState.FAILED, "out of memory"),
        (
            {"exit_code": 0, "is_never_started": True},
            JobState.FAILED,
            "the container never started",
        ),
        (
            {"exit_code": None},
            JobState.LOST,
            "the container disappeared before the job runner saw it end",
        ),
        (
            {"exit_code": 143, "cancel_requested_at": STARTED_AT},
            JobState.CANCELLED,
            "cancelled on request",
        ),
    ],
)
def test_end_state_follows_exit_code_markers_and_times(
    changes: dict[str, Any], state: JobState, reason: str | None
) -> None:
    decided = to_end_state(to_end(**changes), wall_limit_at=WALL_LIMIT_AT, max_wall_seconds=600)
    assert decided == (state, reason)


def test_job_that_ended_before_the_cancel_keeps_its_own_end() -> None:
    late_cancel = to_end(exit_code=1, cancel_requested_at=STARTED_AT + datetime.timedelta(hours=1))
    assert to_end_state(late_cancel, wall_limit_at=WALL_LIMIT_AT, max_wall_seconds=600) == (
        JobState.FAILED,
        "exit code 1",
    )


def test_job_exiting_0_after_a_cancel_request_is_cancelled() -> None:
    clean_exit = to_end(exit_code=0, cancel_requested_at=STARTED_AT)
    assert to_end_state(clean_exit, wall_limit_at=WALL_LIMIT_AT, max_wall_seconds=600) == (
        JobState.CANCELLED,
        "cancelled on request",
    )
    report = build_report(SPEC, started=STARTED, end=clean_exit, trees=(EMPTY_TREE, EMPTY_TREE))
    assert (report.state, report.exit_code) == (JobState.CANCELLED, 0)


def test_gone_container_ends_at_the_servers_time() -> None:
    now = STARTED_AT + datetime.timedelta(hours=2)
    end = to_job_end(None, now=now, cancel_requested_at=None, is_wall_limit_killed=False)
    assert (end.exit_code, end.finished_at) == (None, now)


def test_gpu_hours_scale_with_gpus_and_never_go_negative() -> None:
    later = STARTED_AT + datetime.timedelta(minutes=30)
    assert calculate_gpu_hours(2, STARTED_AT, later) == 1.0
    assert calculate_gpu_hours(1, later, STARTED_AT) == 0.0


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"exit_code": 1},
        {"exit_code": None},
        {"exit_code": 143, "cancel_requested_at": STARTED_AT},
        {"exit_code": 137, "is_wall_limit_killed": True},
        {"finished_at": STARTED_AT - datetime.timedelta(seconds=5)},
    ],
)
def test_every_built_report_validates(changes: dict[str, Any]) -> None:
    tree = to_stored_tree(
        {
            "files": [{"path": "step-1.pt", "sha256": "b" * 64, "size_bytes": 3}],
            "skipped": ["x"],
            "unlisted": 0,
        },
        folder_path="jobs/job-1/checkpoints",
    )
    report = build_report(SPEC, started=STARTED, end=to_end(**changes), trees=(tree, EMPTY_TREE))
    assert report.checkpoints[0].path == "jobs/job-1/checkpoints/step-1.pt"
    assert report.skipped_paths == ("jobs/job-1/checkpoints/x",)
    assert report.finished_at >= report.started_at
    assert report.log_path == "jobs/job-1/log.txt"


@pytest.mark.parametrize(
    "name", ["back\\slash", ".git/HEAD", "c1\x85name", "deep/" + "d" * 1100, "nul\x7f"]
)
def test_file_names_a_report_cannot_hold_are_counted_not_failed(name: str) -> None:
    tree = to_stored_tree(
        {
            "files": [{"path": name, "sha256": "b" * 64, "size_bytes": 3}],
            "skipped": [name, "kept"],
            "unlisted": 4,
        },
        folder_path="jobs/job-1/outputs",
    )
    assert (tree.files, tree.skipped_paths) == ((), ("jobs/job-1/outputs/kept",))
    assert tree.unlisted_count == 6
    report = build_report(SPEC, started=STARTED, end=to_end(), trees=(EMPTY_TREE, tree))
    assert report.unlisted_path_count == 6


def test_latest_end_is_one_grace_period_after_the_wall_limit() -> None:
    assert to_latest_end(SPEC, STARTED, 30) == WALL_LIMIT_AT + datetime.timedelta(seconds=30)


def test_ended_status_matches_the_report_state() -> None:
    end = to_end(exit_code=2)
    status = to_ended_status(SPEC, started=STARTED, end=end)
    report = build_report(SPEC, started=STARTED, end=end, trees=(EMPTY_TREE, EMPTY_TREE))
    assert status.state == report.state == JobState.FAILED
    assert status.finished_at == report.finished_at
