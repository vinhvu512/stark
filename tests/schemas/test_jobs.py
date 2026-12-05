import json
from typing import Any

import pytest
from pydantic import ValidationError

from arf.schemas.jobs import JobReport, JobScores, JobSpec, JobState, JobStatus

DIGEST = "a" * 64
SPEC = {
    "job_id": "job-1",
    "campaign_id": "campaign-1",
    "image": f"python:3.12-slim@sha256:{DIGEST}",
    "command": ["python3", "train.py"],
    "gpu_count": 1,
    "max_wall_seconds": 3600,
}
STARTED = "2026-12-02T10:00:00+00:00"
FINISHED = "2026-12-02T11:00:00+00:00"
STORED = {"path": "jobs/job-1/checkpoints/step-1.json", "sha256": "b" * 64, "size_bytes": 10}
REPORT = {
    "job_id": "job-1",
    "campaign_id": "campaign-1",
    "direction_id": None,
    "state": "succeeded",
    "failure_reason": None,
    "exit_code": 0,
    "started_at": STARTED,
    "finished_at": FINISHED,
    "gpu_indices": [0],
    "gpu_hours": 1.0,
    "checkpoints": [STORED],
    "outputs": [],
    "skipped_paths": [],
    "unlisted_path_count": 0,
    "log_path": "jobs/job-1/log.txt",
}


def to_spec(**changes: Any) -> JobSpec:
    return JobSpec.model_validate_json(json.dumps({**SPEC, **changes}))


def to_report(**changes: Any) -> JobReport:
    return JobReport.model_validate_json(json.dumps({**REPORT, **changes}))


def to_status(**changes: Any) -> JobStatus:
    status = {
        "job_id": "job-1",
        "campaign_id": "campaign-1",
        "state": "running",
        "gpu_indices": [0],
        "started_at": STARTED,
        "finished_at": None,
    }
    return JobStatus.model_validate_json(json.dumps({**status, **changes}))


def test_spec_accepts_a_digest_pinned_image() -> None:
    assert to_spec().image.endswith(DIGEST)


@pytest.mark.parametrize(
    "image",
    [
        "python:3.12-slim",
        "Python@sha256:" + DIGEST,
        "--privileged@sha256:" + DIGEST,
        "python 3@sha256:" + DIGEST,
        f"python@sha256:{DIGEST}\n",
    ],
)
def test_spec_rejects_an_image_that_is_not_pinned_or_not_safe(image: str) -> None:
    with pytest.raises(ValidationError):
        to_spec(image=image)


def test_spec_rejects_resuming_itself() -> None:
    with pytest.raises(ValidationError, match="another job"):
        to_spec(resume_from_job_id="job-1")


def test_spec_rejects_a_job_id_too_long_for_a_container_name() -> None:
    with pytest.raises(ValidationError):
        to_spec(job_id="j" * 65)


@pytest.mark.parametrize("command", [[], [" "], ["python3", "a\x00b"]])
def test_spec_needs_a_command_argv_can_carry(command: list[str]) -> None:
    with pytest.raises(ValidationError):
        to_spec(command=command)


def test_running_status_has_no_finish_time() -> None:
    assert to_status().finished_at is None
    with pytest.raises(ValidationError, match="finished_at"):
        to_status(finished_at=FINISHED)


def test_ended_status_needs_a_finish_time_after_the_start() -> None:
    assert to_status(state="failed", finished_at=FINISHED).state is JobState.FAILED
    with pytest.raises(ValidationError, match="finished_at"):
        to_status(state="failed")
    with pytest.raises(ValidationError, match="before started_at"):
        to_status(state="failed", finished_at="2026-12-02T09:00:00+00:00")


@pytest.mark.parametrize(
    ("state", "reason", "exit_code"),
    [
        ("failed", "exit code 1", 1),
        ("failed", "wall limit of 3600 s reached", 124),
        ("cancelled", "cancelled on request", 143),
        ("lost", "the container disappeared before the job runner saw it end", None),
    ],
)
def test_every_end_state_has_a_valid_report(state: str, reason: str, exit_code: int | None) -> None:
    report = to_report(state=state, failure_reason=reason, exit_code=exit_code)
    assert report.state == state


def test_report_rejects_a_reason_on_success_and_none_on_failure() -> None:
    with pytest.raises(ValidationError, match="failure_reason"):
        to_report(failure_reason="no reason")
    with pytest.raises(ValidationError, match="failure_reason"):
        to_report(state="failed", exit_code=1)


def test_report_ties_the_exit_code_to_the_state() -> None:
    with pytest.raises(ValidationError, match="exit_code"):
        to_report(exit_code=1)
    with pytest.raises(ValidationError, match="exit_code"):
        to_report(state="lost", failure_reason="gone", exit_code=1)
    with pytest.raises(ValidationError, match="exit_code"):
        to_report(state="failed", failure_reason="gone", exit_code=None)


def test_report_cannot_be_running() -> None:
    with pytest.raises(ValidationError):
        to_report(state="running")


def test_report_files_stay_in_the_jobs_own_folder() -> None:
    other_job = {**STORED, "path": "jobs/job-2/checkpoints/step-1.json"}
    with pytest.raises(ValidationError, match="checkpoints"):
        to_report(checkpoints=[other_job])
    with pytest.raises(ValidationError, match="outputs"):
        to_report(outputs=[STORED])
    with pytest.raises(ValidationError, match="skipped_paths"):
        to_report(skipped_paths=["jobs/job-2/outputs/x"])
    with pytest.raises(ValidationError, match="log_path"):
        to_report(log_path="jobs/job-1/other.txt")


def test_report_rejects_a_file_listed_twice() -> None:
    with pytest.raises(ValidationError, match="more than once"):
        to_report(checkpoints=[STORED, STORED])


def test_report_rejects_a_finish_before_the_start() -> None:
    with pytest.raises(ValidationError, match="before started_at"):
        to_report(finished_at="2026-12-02T09:00:00+00:00")


SCORES = {
    "job_id": "job-1",
    "campaign_id": "campaign-1",
    "evaluator_hash": "c" * 64,
    "scored_files_sha256": "d" * 64,
    "scores": [{"metric": "mse", "score": 0.25}],
    "scored_at": FINISHED,
}


def to_scores(**changes: Any) -> JobScores:
    return JobScores.model_validate_json(json.dumps({**SCORES, **changes}))


def test_scores_name_the_evaluator_and_the_files_they_scored() -> None:
    scores = to_scores()

    assert scores.evaluator_hash == "c" * 64
    assert scores.scored_files_sha256 == "d" * 64
    assert scores.scores[0].score == 0.25


def test_scores_need_at_least_one_metric() -> None:
    with pytest.raises(ValidationError, match="scores"):
        to_scores(scores=[])


def test_a_metric_is_scored_once() -> None:
    twice = [{"metric": "mse", "score": 0.25}, {"metric": "mse", "score": 0.5}]
    with pytest.raises(ValidationError, match="more than once"):
        to_scores(scores=twice)


def test_a_score_that_is_not_a_number_is_refused() -> None:
    line = json.dumps({**SCORES, "scores": [{"metric": "mse", "score": float("nan")}]})

    assert "NaN" in line
    with pytest.raises(ValidationError, match="scores.0.score"):
        JobScores.model_validate_json(line)
