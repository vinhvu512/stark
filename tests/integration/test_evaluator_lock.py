"""One edited line of the evaluator changes its hash and flags the scores it gives."""

import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import Any

import pytest

from arf.control.config.merged_file import read_merged_config
from arf.control.repo.campaign import CampaignRepo, create_campaign_repo, open_campaign_repo
from arf.control.repo.consistency import find_repo_problems
from arf.control.repo.evaluator_lock import build_evaluator_lock_step
from arf.jobrunner.docker_job_runner import DockerJobRunner
from arf.jobrunner.settings import EvaluatorSettings, JobRunnerSettings
from arf.schemas.campaign_events import CampaignEvent, CampaignEventType
from arf.schemas.job_runner import JobRunner
from arf.schemas.jobs import JobScores, JobSpec, JobState
from arf.schemas.tasks.validation import to_result, to_task

TESTS = Path(__file__).resolve().parents[1]
SAMPLE_EVALUATOR = TESTS / "evaluator" / "sample_evaluator"
MERGED_CONFIG = TESTS / "control" / "config" / "merged_config_v1.json"
SAMPLES = resources.files("arf.schemas.tasks") / "samples" / "hyperparameter_tuning"
IMAGE = "python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"
NOW = datetime(2026, 12, 5, 6, 0, tzinfo=UTC)
needs_docker = pytest.mark.skipif(
    os.environ.get("ARF_DOCKER_TESTS") != "1",
    reason="starts real containers; set ARF_DOCKER_TESTS=1 with Docker and the image pulled",
)


@pytest.fixture
def evaluator_folder(tmp_path: Path) -> Path:
    return Path(shutil.copytree(SAMPLE_EVALUATOR, tmp_path / "evaluator"))


@pytest.fixture
def job_runner(tmp_path: Path, evaluator_folder: Path) -> Iterator[JobRunner]:
    evaluator = EvaluatorSettings(
        folder=str(evaluator_folder), image=IMAGE, command=("python3", "-I", "evaluate.py")
    )
    settings = JobRunnerSettings(
        ssh_host=None,
        storage_root=str(tmp_path / "jobs"),
        gpu_indices=(0,),
        docker_path=os.path.realpath(shutil.which("docker") or "/usr/bin/docker"),
        python_path=sys.executable,
        evaluator=evaluator,
    )
    yield DockerJobRunner(settings)
    if os.environ.get("ARF_DOCKER_TESTS") == "1":
        remove_root_containers(settings)


def remove_root_containers(settings: JobRunnerSettings) -> None:
    """Only this test's containers: other runs on the same daemon keep theirs."""
    label = f"label=arf.root={settings.root_tag}"
    listing = [settings.docker_path, "ps", "-aq", "--filter", label]
    container_ids = subprocess.run(listing, capture_output=True, check=True).stdout.split()
    if container_ids:
        subprocess.run([settings.docker_path, "rm", "-f", "-v", *container_ids], check=True)


@pytest.fixture
def repo(tmp_path: Path) -> Iterator[CampaignRepo]:
    path = tmp_path / "camp-1"
    config = read_merged_config(MERGED_CONFIG)
    create_campaign_repo(path, campaign_id="camp-1", config=config, now=lambda: NOW)
    with open_campaign_repo(path, now=lambda: NOW) as opened:
        yield opened


def edit_one_line(evaluator_folder: Path) -> None:
    code = evaluator_folder / "evaluate.py"
    code.write_text(code.read_text().replace("** 2", "** 4"))


def to_measurements(job_scores: JobScores) -> list[dict[str, Any]]:
    return [
        {
            "run_id": job_scores.job_id,
            "metric": run_score.metric,
            "score": run_score.score,
            "fidelity_level": "probe",
            "evaluator_hash": job_scores.evaluator_hash,
        }
        for run_score in job_scores.scores
    ]


def to_job_scores(run_id: str, score: float, evaluator_hash: str) -> JobScores:
    return JobScores.model_validate_json(
        json.dumps(
            {
                "job_id": run_id,
                "campaign_id": "camp-1",
                "evaluator_hash": evaluator_hash,
                "scored_files_sha256": "c" * 64,
                "scores": [{"metric": "mse", "score": score}],
                "scored_at": "2026-12-05T06:00:00Z",
            }
        )
    )


def save_scored_result(
    repo: CampaignRepo,
    folder: Path,
    *,
    task_id: str,
    measurements: Sequence[dict[str, Any]],
    stored_scores: dict[str, tuple[JobScores, ...]],
) -> None:
    """Save the sample tuning result of `task_id`, its best run the first of `measurements`."""
    task_fields = json.loads((SAMPLES / "task.json").read_bytes())
    task_input = {**task_fields["input"], "metric": "mse", "metric_goal": "minimize"}
    task = to_task(json.dumps({**task_fields, "task_id": task_id, "input": task_input}))
    result_fields = json.loads((SAMPLES / "result.json").read_bytes())
    best = measurements[0]
    output = {**result_fields["output"], "best_run_id": best["run_id"], "best_score": best["score"]}
    result_edits = {"task_id": task_id, "measurements": list(measurements), "output": output}
    task_result = to_result(json.dumps({**result_fields, **result_edits}), task=task)
    folder.mkdir()
    repo.writer.save_result(task, task_result, folder, stored_scores=stored_scores)


def read_flags(repo: CampaignRepo) -> list[CampaignEvent]:
    return [
        event
        for event in repo.writer.read_saved_state().events
        if event.event_type is CampaignEventType.SCORE_FLAGGED
    ]


def test_an_edited_evaluator_flags_its_scores_and_a_forged_score_is_flagged(
    job_runner: JobRunner, repo: CampaignRepo, evaluator_folder: Path, tmp_path: Path
) -> None:
    locked_hash = job_runner.read_evaluator_hash()
    repo.writer.save_step(build_evaluator_lock_step(locked_hash))
    trusted = to_job_scores("run-1", 0.5, locked_hash)
    save_scored_result(
        repo,
        tmp_path / "s1",
        task_id="task-101",
        measurements=to_measurements(trusted),
        stored_scores={"run-1": (trusted,)},
    )
    assert read_flags(repo) == []

    edit_one_line(evaluator_folder)
    edited_hash = job_runner.read_evaluator_hash()
    edited = to_job_scores("run-2", 0.25, edited_hash)
    save_scored_result(
        repo,
        tmp_path / "s2",
        task_id="task-102",
        measurements=to_measurements(edited),
        stored_scores={"run-2": (edited,)},
    )
    forged = to_measurements(to_job_scores("run-1", 0.01, locked_hash))
    save_scored_result(
        repo,
        tmp_path / "s3",
        task_id="task-103",
        measurements=forged,
        stored_scores={"run-1": (trusted,)},
    )

    assert edited_hash != locked_hash
    edited_flag, forged_flag = read_flags(repo)
    assert edited_flag.task_id == "task-102"
    assert edited_flag.reason == (
        f"scored by evaluator {edited_hash[:12]} but {locked_hash[:12]} is locked"
    )
    assert forged_flag.reason == "scores the job runner did not produce: run-1"
    assert find_repo_problems(repo.git, campaign_id="camp-1") == ()


WRITE_MODEL = (
    "import json; open('/checkpoints/model.json', 'w').write(json.dumps({'weights': [2.5]}))"
)
POLL_SECONDS = 0.5
WAIT_SECONDS = 120


def score_new_job(job_runner: JobRunner, job_id: str) -> JobScores:
    spec = JobSpec.model_validate(
        {
            "job_id": job_id,
            "campaign_id": "camp-1",
            "image": IMAGE,
            "command": ("python3", "-I", "-c", WRITE_MODEL),
            "gpu_count": 0,
            "max_wall_seconds": WAIT_SECONDS,
        }
    )
    job_runner.start_job(spec, code_folder=TESTS / "jobrunner" / "sample_training")
    assert wait_until_ended(job_runner, job_id) is JobState.SUCCEEDED
    return job_runner.score_job(job_id)


def wait_until_ended(job_runner: JobRunner, job_id: str) -> JobState:
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        state = job_runner.read_job_status(job_id).state
        if state is not JobState.RUNNING:
            return state
        time.sleep(POLL_SECONDS)
    raise AssertionError(f"job {job_id} still running after {WAIT_SECONDS} s")


def save_job_result(
    repo: CampaignRepo, job_runner: JobRunner, folder: Path, job_scores: JobScores
) -> None:
    stored_scores = {job_scores.job_id: job_runner.read_job_scores(job_scores.job_id)}
    save_scored_result(
        repo,
        folder,
        task_id=f"task-{job_scores.job_id}",
        measurements=to_measurements(job_scores),
        stored_scores=stored_scores,
    )


@needs_docker
def test_one_edited_line_flags_scores_through_real_containers(
    job_runner: JobRunner, repo: CampaignRepo, evaluator_folder: Path, tmp_path: Path
) -> None:
    repo.writer.save_step(build_evaluator_lock_step(job_runner.read_evaluator_hash()))
    save_job_result(repo, job_runner, tmp_path / "s1", score_new_job(job_runner, "job-1"))
    assert read_flags(repo) == []

    edit_one_line(evaluator_folder)
    edited_scores = score_new_job(job_runner, "job-2")
    save_job_result(repo, job_runner, tmp_path / "s2", edited_scores)

    (flag,) = read_flags(repo)
    assert flag.task_id == "task-job-2"
    assert edited_scores.evaluator_hash[:12] in (flag.reason or "")
    assert find_repo_problems(repo.git, campaign_id="camp-1") == ()
