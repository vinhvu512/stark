import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from arf.jobrunner.docker_command import build_container_name
from arf.jobrunner.docker_job_runner import DockerJobRunner
from arf.jobrunner.job_folder import build_job_folder
from arf.jobrunner.server_shell import ServerCommandError, ServerShell
from arf.jobrunner.settings import EvaluatorSettings, JobRunnerSettings
from arf.schemas.job_runner import JobConflictError, JobStartError, NoFreeGpuError, ScoringError
from arf.schemas.jobs import JobReport, JobSpec, JobState, JobStatus

pytestmark = [
    pytest.mark.skipif(
        os.environ.get("ARF_DOCKER_TESTS") != "1",
        reason="starts real containers; set ARF_DOCKER_TESTS=1 with Docker and the image pulled",
    ),
]
# Set both to run every test on the GPU server over SSH; each run gets its own folder below.
JOB_HOST = os.environ.get("ARF_JOB_HOST")
LIVE_STORAGE_ROOT = os.environ.get("ARF_JOB_STORAGE_ROOT")
live_only = pytest.mark.skipif(
    JOB_HOST is None, reason="needs the GPU server; set ARF_JOB_HOST and ARF_JOB_STORAGE_ROOT"
)

# `docker pull python:3.12-slim` records this digest; the GPU server pulls the same one.
IMAGE = "python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"
SAMPLE_CODE = Path(__file__).parent / "sample_training"
POLL_SECONDS = 0.5
WAIT_SECONDS = 120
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


shell = DyingShell(ssh_host=settings.ssh_host, environment=os.environ)
runner = DockerJobRunner(settings, shell=shell)
if mode == "poll":
    while runner.read_job_status(spec.job_id).state == "running":
        time.sleep(0.2)
    print(runner.find_job_report(spec.job_id).model_dump_json(), flush=True)
    sys.exit(0)
runner.start_job(spec, code_folder=Path(sys.argv[4]))
print("started", flush=True)
time.sleep(600)
"""


def build_shell() -> ServerShell:
    return ServerShell(ssh_host=JOB_HOST, environment=os.environ)


def post_on_server(*argv: str) -> bytes:
    """Run a command where the jobs run: over SSH when ARF_JOB_HOST is set, else here."""
    return build_shell().post_command(list(argv), timeout=120).stdout


def read_server_file(path: str) -> bytes:
    return post_on_server("/bin/cat", path)


def has_server_file(path: str) -> bool:
    try:
        post_on_server("/bin/ls", "-d", path)
    except ServerCommandError:
        return False
    return True


def build_settings(storage_root: str, **changes: Any) -> JobRunnerSettings:
    fields: dict[str, Any] = {
        "ssh_host": JOB_HOST,
        "storage_root": storage_root,
        "gpu_indices": (0,),
        "memory_bytes": 512 * 2**20,
        "cpus": 1.0,
        "tmp_bytes": 16 * 2**20,
        "log_bytes": 2**20,
        "stop_grace_seconds": 3,
    }
    if JOB_HOST is None:
        fields["docker_path"] = os.path.realpath(shutil.which("docker") or "/usr/bin/docker")
        fields["python_path"] = sys.executable
    return JobRunnerSettings.model_validate({**fields, **changes})


def remove_root_containers(settings: JobRunnerSettings) -> None:
    """Only this root's containers: other runs and real jobs on the same daemon keep theirs."""
    label = f"label=arf.root={settings.root_tag}"
    ids = post_on_server(settings.docker_path, "ps", "-aq", "--filter", label).decode().split()
    if ids:
        post_on_server(settings.docker_path, "rm", "-f", "-v", *ids)


@pytest.fixture
def storage_base(tmp_path: Path) -> Iterator[str]:
    """A folder for this test alone: under the pytest temp folder, or a fresh one on the server."""
    if JOB_HOST is None:
        yield str(tmp_path)
        return
    assert LIVE_STORAGE_ROOT, "set ARF_JOB_STORAGE_ROOT with ARF_JOB_HOST"
    base = f"{LIVE_STORAGE_ROOT}/{uuid.uuid4().hex}"
    post_on_server("/bin/mkdir", "-p", base)
    yield base
    post_on_server("/bin/chmod", "-R", "u+rwX", base)
    post_on_server("/bin/rm", "-rf", "--", base)


@pytest.fixture
def settings(storage_base: str) -> Iterator[JobRunnerSettings]:
    job_settings = build_settings(f"{storage_base}/root")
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


def wait_for_file(path: str) -> None:
    deadline = time.monotonic() + WAIT_SECONDS
    while not has_server_file(path):
        assert time.monotonic() < deadline, f"{path} never appeared"
        time.sleep(POLL_SECONDS)


def get_report(runner: DockerJobRunner, job_id: str) -> JobReport:
    report = runner.find_job_report(job_id)
    assert report is not None
    return report


def job_path(settings: JobRunnerSettings, job_id: str = "job-1") -> str:
    return build_job_folder(settings.storage_root, job_id).path


def has_container(settings: JobRunnerSettings, job_id: str = "job-1") -> bool:
    name = build_container_name(settings, job_id)
    listed = post_on_server(settings.docker_path, "ps", "-aq", "--filter", f"name=^{name}$")
    return bool(listed.strip())


def start_child(settings: JobRunnerSettings, spec: JobSpec, mode: str) -> subprocess.Popen[str]:
    command = [sys.executable, "-c", CHILD_SOURCE, settings.model_dump_json()]
    command += [spec.model_dump_json(), mode, str(SAMPLE_CODE)]
    return subprocess.Popen(command, stdout=subprocess.PIPE, text=True)


def test_job_runs_to_success_with_hashed_checkpoints_and_metrics(
    runner: DockerJobRunner, settings: JobRunnerSettings
) -> None:
    started = runner.start_job(to_spec("job-1", "--step-seconds", "0.2"), code_folder=SAMPLE_CODE)
    assert started.state is JobState.RUNNING
    assert wait_until_ended(runner, "job-1").state is JobState.SUCCEEDED
    report = get_report(runner, "job-1")
    stored = {item.path.rsplit("/", 1)[-1] for item in report.checkpoints}
    assert stored == {"step-5.json", "step-10.json", "step-15.json", "step-20.json"}
    for item in report.checkpoints:
        content = read_server_file(f"{settings.storage_root}/{item.path}")
        assert (hashlib.sha256(content).hexdigest(), len(content)) == (item.sha256, item.size_bytes)
    assert "jobs/job-1/outputs/metrics.jsonl" in {item.path for item in report.outputs}
    assert b"done at step 20" in read_server_file(f"{job_path(settings)}/log.txt")
    assert not has_container(settings)


def test_cancel_saves_a_checkpoint_and_reports_cancelled(
    runner: DockerJobRunner, settings: JobRunnerSettings
) -> None:
    spec = to_spec(
        "job-1", "--steps", "1000", "--step-seconds", "0.1", "--checkpoint-every", "1000"
    )
    runner.start_job(spec, code_folder=SAMPLE_CODE)
    wait_for_file(f"{job_path(settings)}/outputs/metrics.jsonl")
    status = runner.cancel_job("job-1")
    report = get_report(runner, "job-1")
    assert (status.state, report.exit_code) == (JobState.CANCELLED, 143)
    assert report.checkpoints
    assert not has_container(settings)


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
    assert not has_server_file(f"{job_path(settings)}/started.json")
    assert runner.start_job(spec, code_folder=SAMPLE_CODE).state is JobState.RUNNING
    assert has_server_file(f"{job_path(settings)}/started.json")
    runner.cancel_job("job-1")


def test_resumed_job_starts_from_the_source_jobs_last_checkpoint(
    runner: DockerJobRunner, settings: JobRunnerSettings
) -> None:
    runner.start_job(to_spec("job-a", "--steps", "10"), code_folder=SAMPLE_CODE)
    wait_until_ended(runner, "job-a")
    resumed = to_spec("job-b", "--steps", "15", resume_from_job_id="job-a")
    runner.start_job(resumed, code_folder=SAMPLE_CODE)
    assert wait_until_ended(runner, "job-b").state is JobState.SUCCEEDED
    assert b"starting at step 10" in read_server_file(f"{job_path(settings, 'job-b')}/log.txt")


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
    post_on_server(settings.docker_path, "rm", "-f", build_container_name(settings, "job-1"))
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
    stored = JobReport.model_validate_json(read_server_file(f"{job_path(settings)}/report.json"))
    assert [JobReport.model_validate_json(answer) for answer in answers] == [stored, stored]


def test_job_runs_isolated(
    runner: DockerJobRunner, settings: JobRunnerSettings, storage_base: str
) -> None:
    secret = f"{storage_base}/secret.txt"
    write_secret = "import sys; open(sys.argv[1], 'w').write('host secret')"
    post_on_server(settings.python_path, "-I", "-c", write_secret, secret)
    spec = to_spec("job-1", "--probe-isolation", "--plant-link", secret, "--steps", "1")
    runner.start_job(spec, code_folder=SAMPLE_CODE)
    wait_until_ended(runner, "job-1")
    probe = json.loads(read_server_file(f"{job_path(settings)}/outputs/isolation.json"))
    assert probe["uid"] != 0
    assert int(probe["cap_eff"], 16) == 0
    assert probe["network"] != "connected"
    assert not probe["root_writable"]
    assert not probe["code_writable"]
    assert "nosuid" in probe["tmp_mount"]
    assert "jobs/job-1/checkpoints/link" in get_report(runner, "job-1").skipped_paths


def test_heavy_job_still_gets_a_bounded_report(storage_base: str) -> None:
    settings = build_settings(f"{storage_base}/root", hash_max_files=5)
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
        log = read_server_file(f"{job_path(settings)}/log.txt")
        assert len(log) <= 2 * settings.log_bytes
        assert len(report.outputs) == 5
        assert sum(path.startswith("jobs/job-1/outputs/") for path in report.skipped_paths) == 16
        assert "jobs/job-1/checkpoints/locked.bin" in report.skipped_paths
    finally:
        remove_root_containers(settings)


def test_runner_never_touches_another_roots_container(
    runner: DockerJobRunner, settings: JobRunnerSettings, storage_base: str
) -> None:
    other_settings = build_settings(f"{storage_base}/other-root")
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


@live_only
def test_gpu_job_sees_its_gpu_and_holds_it_until_it_ends(
    runner: DockerJobRunner, settings: JobRunnerSettings
) -> None:
    spec = to_spec("gpu-job", "--steps", "30", "--step-seconds", "0.2", gpu_count=1)
    assert runner.start_job(spec, code_folder=SAMPLE_CODE).gpu_indices == (0,)
    with pytest.raises(NoFreeGpuError):
        runner.start_job(to_spec("gpu-job-2", gpu_count=1), code_folder=SAMPLE_CODE)
    assert not has_container(settings, "gpu-job-2")
    assert wait_until_ended(runner, "gpu-job").state is JobState.SUCCEEDED
    report = get_report(runner, "gpu-job")
    assert report.gpu_hours > 0
    assert b"RTX 3090" in read_server_file(f"{job_path(settings, 'gpu-job')}/outputs/gpus.txt")


SAMPLE_EVALUATOR = Path(__file__).parents[1] / "evaluator" / "sample_evaluator"
WRITE_MODEL = (
    "import json; open('/checkpoints/model.json', 'w').write(json.dumps({'weights': [2.5]}))"
)
local_only = pytest.mark.skipif(
    JOB_HOST is not None, reason="the evaluator folder is made on this machine"
)
ISOLATION_PROBE = """
import json, socket, sys
escaped = []
try:
    open("/checkpoints/planted", "w").write("x")
    escaped.append("wrote checkpoints")
except OSError:
    pass
try:
    socket.create_connection(("1.1.1.1", 53), timeout=2)
    escaped.append("network")
except OSError:
    pass
if escaped:
    sys.exit(f"escaped: {escaped}")
scores = {"scores": [{"metric": "isolated", "score": 1.0}]}
open("/scores/scores.json", "w").write(json.dumps(scores))
"""


@pytest.fixture
def evaluator_folder(tmp_path: Path) -> Path:
    return Path(shutil.copytree(SAMPLE_EVALUATOR, tmp_path / "evaluator"))


def build_scorer(settings: JobRunnerSettings, evaluator_folder: Path) -> DockerJobRunner:
    evaluator = EvaluatorSettings(
        folder=str(evaluator_folder), image=IMAGE, command=("python3", "-I", "evaluate.py")
    )
    return DockerJobRunner(settings.model_copy(update={"evaluator": evaluator}))


def finish_job(runner: DockerJobRunner, job_id: str, source: str = WRITE_MODEL) -> None:
    runner.start_job(
        to_spec(job_id, command=("python3", "-I", "-c", source)), code_folder=SAMPLE_CODE
    )
    assert wait_until_ended(runner, job_id).state is JobState.SUCCEEDED


@local_only
def test_a_job_is_scored_and_one_edited_line_changes_the_hash(
    settings: JobRunnerSettings, evaluator_folder: Path
) -> None:
    scorer = build_scorer(settings, evaluator_folder)
    finish_job(scorer, "job-1")
    first = scorer.score_job("job-1")
    code = evaluator_folder / "evaluate.py"
    code.write_text(code.read_text().replace("** 2", "** 4"))
    finish_job(scorer, "job-2")

    second = scorer.score_job("job-2")

    assert first.evaluator_hash != second.evaluator_hash == scorer.read_evaluator_hash()
    assert first.scores[0].score == pytest.approx(3.5 / 3)
    assert second.scores[0].score == pytest.approx((0.5**4 + 1 + 1.5**4) / 3)


@local_only
def test_a_job_that_planted_a_link_is_refused_before_scoring(
    settings: JobRunnerSettings, evaluator_folder: Path
) -> None:
    scorer = build_scorer(settings, evaluator_folder)
    plant = (
        WRITE_MODEL + "; import os; os.symlink('/evaluator/data/test.csv', '/outputs/answers.csv')"
    )
    finish_job(scorer, "job-1", plant)

    with pytest.raises(ScoringError, match="links"):
        scorer.score_job("job-1")


@local_only
def test_the_evaluator_cannot_write_the_job_or_reach_the_network(
    settings: JobRunnerSettings, evaluator_folder: Path
) -> None:
    (evaluator_folder / "evaluate.py").write_text(ISOLATION_PROBE)
    scorer = build_scorer(settings, evaluator_folder)
    finish_job(scorer, "job-1")
    before = get_report(scorer, "job-1").checkpoints

    job_scores = scorer.score_job("job-1")

    assert job_scores.scores[0].metric == "isolated"
    assert get_report(scorer, "job-1").checkpoints == before
    assert not has_server_file(f"{job_path(settings)}/checkpoints/planted")


@local_only
def test_scores_written_as_a_link_are_refused(
    settings: JobRunnerSettings, evaluator_folder: Path
) -> None:
    (evaluator_folder / "evaluate.py").write_text(
        "import os; os.symlink('/evaluator/config.json', '/scores/scores.json')"
    )
    scorer = build_scorer(settings, evaluator_folder)
    finish_job(scorer, "job-1")

    with pytest.raises(ScoringError, match="a link"):
        scorer.score_job("job-1")
