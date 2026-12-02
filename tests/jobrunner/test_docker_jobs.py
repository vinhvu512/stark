import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from arf.jobrunner.docker_command import build_container_name
from arf.jobrunner.docker_job_runner import DockerJobRunner
from arf.jobrunner.job_folder import build_job_folder
from arf.jobrunner.settings import JobRunnerSettings
from arf.schemas.job_runner import JobConflictError, JobStartError
from arf.schemas.jobs import JobReport, JobSpec, JobState, JobStatus

pytestmark = [
    pytest.mark.skipif(
        os.environ.get("ARF_DOCKER_TESTS") != "1",
        reason="starts real containers; set ARF_DOCKER_TESTS=1 with Docker and the image pulled",
    ),
]

# `docker pull python:3.12-slim` records this digest; the GPU server pulls the same one.
IMAGE = "python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"
SAMPLE_CODE = Path(__file__).parent / "sample_training"
POLL_SECONDS = 0.5
WAIT_SECONDS = 90
CHILD_SOURCE = """
import os, sys, time
from pathlib import Path
from arf.jobrunner.docker_job_runner import DockerJobRunner
from arf.jobrunner.server_shell import ServerShell
from arf.jobrunner.settings import JobRunnerSettings
from arf.schemas.jobs import JobSpec

settings = JobRunnerSettings.model_validate_json(sys.argv[1])
spec = JobSpec.model_validate_json(sys.argv[2])
mode = sys.argv[3]


class DyingShell(ServerShell):
    def post_command(self, argv, **options):
        output = super().post_command(argv, **options)
        if mode == "die-after-run" and argv[1:2] == ["run"]:
            os._exit(0)
        return output


runner = DockerJobRunner(settings, shell=DyingShell(ssh_host=None, environment=os.environ))
if mode == "poll":
    while runner.read_job_status(spec.job_id).state == "running":
        time.sleep(0.2)
    print(runner.find_job_report(spec.job_id).model_dump_json(), flush=True)
    sys.exit(0)
runner.start_job(spec, code_folder=Path(sys.argv[4]))
print("started", flush=True)
time.sleep(600)
"""


def build_settings(storage_root: Path, **changes: Any) -> JobRunnerSettings:
    docker_path = shutil.which("docker") or "/usr/bin/docker"
    fields: dict[str, Any] = {
        "ssh_host": None,
        "storage_root": str(storage_root),
        "gpu_indices": (0,),
        "memory_bytes": 512 * 2**20,
        "cpus": 1.0,
        "tmp_bytes": 16 * 2**20,
        "log_bytes": 2**20,
        "stop_grace_seconds": 3,
        "docker_path": os.path.realpath(docker_path),
        "python_path": sys.executable,
    }
    return JobRunnerSettings.model_validate({**fields, **changes})


def remove_root_containers(settings: JobRunnerSettings) -> None:
    """Only this root's containers: other runs on the same daemon keep theirs."""
    docker = settings.docker_path
    label = f"label=arf.root={settings.root_tag}"
    listed = subprocess.run(
        [docker, "ps", "-aq", "--filter", label], capture_output=True, text=True, check=True
    )
    ids = listed.stdout.split()
    if ids:
        subprocess.run([docker, "rm", "-f", "-v", *ids], capture_output=True, check=True)


@pytest.fixture
def settings(tmp_path: Path) -> Iterator[JobRunnerSettings]:
    job_settings = build_settings(tmp_path / "root")
    yield job_settings
    remove_root_containers(job_settings)


@pytest.fixture
def runner(settings: JobRunnerSettings) -> DockerJobRunner:
    return DockerJobRunner(settings)


def to_spec(job_id: str = "job-1", *arguments: str, **changes: Any) -> JobSpec:
    fields: dict[str, Any] = {
        "job_id": job_id,
        "campaign_id": "campaign-1",
        "image": IMAGE,
        "command": ("python3", "-I", "train.py", *arguments),
        "gpu_count": 0,
        "max_wall_seconds": 300,
    }
    return JobSpec.model_validate({**fields, **changes})


def wait_until_ended(runner: DockerJobRunner, job_id: str) -> JobStatus:
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        status = runner.read_job_status(job_id)
        if status.state is not JobState.RUNNING:
            return status
        time.sleep(POLL_SECONDS)
    raise AssertionError(f"job {job_id} still running after {WAIT_SECONDS} s")


def wait_for_file(path: Path) -> None:
    deadline = time.monotonic() + WAIT_SECONDS
    while not path.exists():
        assert time.monotonic() < deadline, f"{path} never appeared"
        time.sleep(POLL_SECONDS)


def get_report(runner: DockerJobRunner, job_id: str) -> JobReport:
    report = runner.find_job_report(job_id)
    assert report is not None
    return report


def job_path(settings: JobRunnerSettings, job_id: str = "job-1") -> Path:
    return Path(build_job_folder(settings.storage_root, job_id).path)


def has_container(settings: JobRunnerSettings, job_id: str = "job-1") -> bool:
    name = build_container_name(settings, job_id)
    listed = subprocess.run(
        [settings.docker_path, "ps", "-aq", "--filter", f"name=^{name}$"],
        capture_output=True,
        text=True,
        check=True,
    )
    return bool(listed.stdout.strip())


def start_child(settings: JobRunnerSettings, spec: JobSpec, mode: str) -> subprocess.Popen[str]:
    command = [sys.executable, "-c", CHILD_SOURCE, settings.model_dump_json()]
    command += [spec.model_dump_json(), mode, str(SAMPLE_CODE)]
    return subprocess.Popen(command, stdout=subprocess.PIPE, text=True)


def test_job_runs_to_success_with_hashed_checkpoints_and_metrics(
    runner: DockerJobRunner, settings: JobRunnerSettings
) -> None:
    started = runner.start_job(to_spec(), code_folder=SAMPLE_CODE)
    assert started.state is JobState.RUNNING
    assert wait_until_ended(runner, "job-1").state is JobState.SUCCEEDED
    report = get_report(runner, "job-1")
    folder = job_path(settings)
    stored = {item.path.rsplit("/", 1)[-1] for item in report.checkpoints}
    assert stored == {"step-5.json", "step-10.json", "step-15.json", "step-20.json"}
    assert "jobs/job-1/outputs/metrics.jsonl" in {item.path for item in report.outputs}
    assert "done at step 20" in (folder / "log.txt").read_text()
    assert not has_container(settings)


def test_cancel_saves_a_checkpoint_and_reports_cancelled(
    runner: DockerJobRunner, settings: JobRunnerSettings
) -> None:
    spec = to_spec(
        "job-1", "--steps", "1000", "--step-seconds", "0.1", "--checkpoint-every", "1000"
    )
    runner.start_job(spec, code_folder=SAMPLE_CODE)
    wait_for_file(job_path(settings) / "outputs" / "metrics.jsonl")
    status = runner.cancel_job("job-1")
    report = get_report(runner, "job-1")
    assert (status.state, report.exit_code) == (JobState.CANCELLED, 143)
    assert report.checkpoints


def test_job_keeps_running_after_its_controller_is_killed(
    runner: DockerJobRunner, settings: JobRunnerSettings
) -> None:
    spec = to_spec("job-1", "--steps", "30", "--step-seconds", "0.2")
    child = start_child(settings, spec, "block")
    assert child.stdout is not None
    assert child.stdout.readline().strip() == "started"
    child.kill()
    child.wait(timeout=30)
    restarted = DockerJobRunner(settings)
    assert restarted.read_job_status("job-1").state is JobState.RUNNING
    assert wait_until_ended(restarted, "job-1").state is JobState.SUCCEEDED
    assert len(get_report(restarted, "job-1").checkpoints) == 6


def test_start_killed_right_after_docker_run_is_resumed_by_a_retry(
    runner: DockerJobRunner, settings: JobRunnerSettings
) -> None:
    spec = to_spec("job-1", "--steps", "30", "--step-seconds", "0.2")
    assert start_child(settings, spec, "die-after-run").wait(timeout=60) == 0
    assert not (job_path(settings) / "started.json").exists()
    assert runner.start_job(spec, code_folder=SAMPLE_CODE).state is JobState.RUNNING
    assert (job_path(settings) / "started.json").exists()
    runner.cancel_job("job-1")


def test_resumed_job_starts_from_the_source_jobs_last_checkpoint(
    runner: DockerJobRunner, settings: JobRunnerSettings
) -> None:
    runner.start_job(to_spec("job-a", "--steps", "10"), code_folder=SAMPLE_CODE)
    wait_until_ended(runner, "job-a")
    resumed = to_spec("job-b", "--steps", "15", resume_from_job_id="job-a")
    runner.start_job(resumed, code_folder=SAMPLE_CODE)
    assert wait_until_ended(runner, "job-b").state is JobState.SUCCEEDED
    assert "starting at step 10" in (job_path(settings, "job-b") / "log.txt").read_text()


def test_job_cannot_write_the_checkpoints_it_resumes_from(runner: DockerJobRunner) -> None:
    runner.start_job(to_spec("job-a", "--steps", "5"), code_folder=SAMPLE_CODE)
    wait_until_ended(runner, "job-a")
    writer = to_spec("job-b", "--write-resume", resume_from_job_id="job-a")
    runner.start_job(writer, code_folder=SAMPLE_CODE)
    assert wait_until_ended(runner, "job-b").state is JobState.FAILED


def test_resume_from_another_campaign_is_refused(runner: DockerJobRunner) -> None:
    runner.start_job(to_spec("job-a", "--steps", "5"), code_folder=SAMPLE_CODE)
    wait_until_ended(runner, "job-a")
    other = to_spec("job-b", campaign_id="campaign-2", resume_from_job_id="job-a")
    with pytest.raises(JobStartError):
        runner.start_job(other, code_folder=SAMPLE_CODE)


def test_same_start_twice_is_one_job_and_another_spec_conflicts(
    runner: DockerJobRunner, settings: JobRunnerSettings
) -> None:
    spec = to_spec("job-1", "--steps", "100", "--step-seconds", "0.1")
    first = runner.start_job(spec, code_folder=SAMPLE_CODE)
    assert runner.start_job(spec, code_folder=SAMPLE_CODE) == first
    with pytest.raises(JobConflictError):
        runner.start_job(to_spec("job-1", "--steps", "5"), code_folder=SAMPLE_CODE)
    runner.cancel_job("job-1")


def test_failing_job_reports_exit_code_1(runner: DockerJobRunner) -> None:
    runner.start_job(to_spec("job-1", "--fail-at-step", "3"), code_folder=SAMPLE_CODE)
    assert wait_until_ended(runner, "job-1").state is JobState.FAILED
    assert get_report(runner, "job-1").exit_code == 1


@pytest.mark.parametrize("extra", [(), ("--ignore-sigterm",)])
def test_job_over_its_wall_limit_fails(runner: DockerJobRunner, extra: tuple[str, ...]) -> None:
    spec = to_spec("job-1", "--steps", "1000", "--step-seconds", "0.1", *extra, max_wall_seconds=2)
    runner.start_job(spec, code_folder=SAMPLE_CODE)
    assert wait_until_ended(runner, "job-1").state is JobState.FAILED
    assert get_report(runner, "job-1").failure_reason == "wall limit of 2 s reached"


def test_container_removed_behind_the_runners_back_is_lost(
    runner: DockerJobRunner, settings: JobRunnerSettings
) -> None:
    runner.start_job(
        to_spec("job-1", "--steps", "1000", "--step-seconds", "0.1"), code_folder=SAMPLE_CODE
    )
    name = build_container_name(settings, "job-1")
    subprocess.run([settings.docker_path, "rm", "-f", name], capture_output=True, check=True)
    assert runner.read_job_status("job-1").state is JobState.LOST
    assert get_report(runner, "job-1").exit_code is None


def test_image_not_on_the_server_is_refused_without_a_container(
    runner: DockerJobRunner, settings: JobRunnerSettings
) -> None:
    absent = to_spec(image="python:3.12-slim@sha256:" + "0" * 64)
    with pytest.raises(JobStartError, match="not on the server"):
        runner.start_job(absent, code_folder=SAMPLE_CODE)
    assert not has_container(settings)


def test_two_processes_finalizing_together_return_one_report(
    runner: DockerJobRunner, settings: JobRunnerSettings
) -> None:
    spec = to_spec("job-1", "--steps", "10", "--step-seconds", "0.3")
    runner.start_job(spec, code_folder=SAMPLE_CODE)
    pollers = [start_child(settings, spec, "poll") for _ in range(2)]
    answers = [poller.communicate(timeout=WAIT_SECONDS)[0].strip() for poller in pollers]
    stored = JobReport.model_validate_json((job_path(settings) / "report.json").read_bytes())
    assert [JobReport.model_validate_json(answer) for answer in answers] == [stored, stored]


def test_job_runs_isolated(
    runner: DockerJobRunner, settings: JobRunnerSettings, tmp_path: Path
) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("host secret")
    spec = to_spec("job-1", "--probe-isolation", "--plant-link", str(secret), "--steps", "1")
    runner.start_job(spec, code_folder=SAMPLE_CODE)
    wait_until_ended(runner, "job-1")
    probe = json.loads((job_path(settings) / "outputs" / "isolation.json").read_text())
    assert probe["uid"] != 0
    assert int(probe["cap_eff"], 16) == 0
    assert probe["network"] != "connected"
    assert not probe["root_writable"]
    assert not probe["code_writable"]
    assert "nosuid" in probe["tmp_mount"]
    assert "jobs/job-1/checkpoints/link" in get_report(runner, "job-1").skipped_paths


def test_heavy_job_still_gets_a_bounded_report(tmp_path: Path) -> None:
    settings = build_settings(tmp_path / "root", hash_max_files=5)
    runner = DockerJobRunner(settings)
    try:
        heavy = (
            "--spam-log-bytes",
            str(8 * 2**20),
            "--many-files",
            "20",
            "--unreadable-checkpoint",
        )
        runner.start_job(to_spec("job-1", *heavy, "--steps", "1"), code_folder=SAMPLE_CODE)
        wait_until_ended(runner, "job-1")
        report = get_report(runner, "job-1")
        assert (job_path(settings) / "log.txt").stat().st_size <= 2 * settings.log_bytes
        assert len(report.outputs) == 5
        assert sum(path.startswith("jobs/job-1/outputs/") for path in report.skipped_paths) == 16
        assert "jobs/job-1/checkpoints/locked.bin" in report.skipped_paths
    finally:
        remove_root_containers(settings)


def test_runner_never_touches_another_roots_container(
    runner: DockerJobRunner, settings: JobRunnerSettings, tmp_path: Path
) -> None:
    other_settings = build_settings(tmp_path / "other-root")
    other = DockerJobRunner(other_settings)
    try:
        spec = to_spec("job-1", "--steps", "1000", "--step-seconds", "0.1")
        runner.start_job(spec, code_folder=SAMPLE_CODE)
        other.start_job(spec, code_folder=SAMPLE_CODE)
        assert runner.cancel_job("job-1").state is JobState.CANCELLED
        assert other.read_job_status("job-1").state is JobState.RUNNING
        assert has_container(other_settings)
    finally:
        remove_root_containers(other_settings)
