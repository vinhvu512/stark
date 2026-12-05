import datetime
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from arf.jobrunner.docker_command import build_container_name, build_evaluator_container_name
from arf.jobrunner.docker_job_runner import DockerJobRunner
from arf.jobrunner.job_folder import build_job_folder
from arf.jobrunner.job_server import JobServer
from arf.jobrunner.server_shell import CommandOutput, ServerCommandError, ServerShell
from arf.jobrunner.settings import EvaluatorSettings, JobRunnerSettings
from arf.schemas.job_runner import (
    JobConflictError,
    JobRunner,
    JobStartError,
    NoFreeGpuError,
    ScoringError,
    ServerUnreachableError,
    UnknownJobError,
    UnreadableJobError,
)
from arf.schemas.jobs import JobSpec, JobState, JobStatus

DOCKER = "/usr/bin/docker"
IMAGE = "python:3.12-slim@sha256:" + "a" * 64
ZERO_TIME = "0001-01-01T00:00:00Z"


def to_docker_text(moment: datetime.datetime) -> str:
    return moment.astimezone(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%S.%f123Z")


def docker_now() -> str:
    return to_docker_text(datetime.datetime.now(datetime.UTC))


def missing(name: str) -> ServerCommandError:
    return ServerCommandError("docker", 1, f"Error response from daemon: No such container: {name}")


class FakeDocker:
    """Containers kept in memory, answering the `docker` commands the job runner sends."""

    def __init__(self) -> None:
        self.containers: dict[str, dict[str, Any]] = {}
        self.images = {IMAGE}
        self.calls: list[list[str]] = []
        self.run_outcome = "started"
        self.is_removed_before_logs = False
        self.evaluator_runs = 0

    def add_container(self, name: str, labels: dict[str, str], status: str = "running") -> None:
        self.containers[name] = {
            "Id": f"id-{name}",
            "State": {
                "Status": status,
                "ExitCode": 0,
                "OOMKilled": False,
                "StartedAt": ZERO_TIME if status == "created" else docker_now(),
                "FinishedAt": ZERO_TIME,
            },
            "Config": {"Labels": labels},
        }

    def end(self, name: str, exit_code: int, status: str = "exited") -> None:
        state = self.containers[name]["State"]
        state.update(Status=status, ExitCode=exit_code, FinishedAt=docker_now())

    def answer(self, arguments: list[str]) -> bytes:
        self.calls.append(arguments)
        command = arguments[0]
        handlers: dict[str, Callable[[list[str]], bytes]] = {
            "container": self._inspect,
            "ps": self._list,
            "image": self._inspect_image,
            "run": self._run,
            "logs": self._logs,
            "stop": lambda args: self._end_by_signal(args[-1], 143),
            "kill": lambda args: self._end_by_signal(args[-1], 137),
            "wait": self._wait,
            "rm": self._remove,
        }
        return handlers[command](arguments[1:])

    def count(self, command: str) -> int:
        return sum(1 for call in self.calls if call[0] == command)

    def _get(self, name_or_id: str) -> dict[str, Any]:
        name = name_or_id.removeprefix("id-")
        if name not in self.containers:
            raise missing(name_or_id)
        return self.containers[name]

    def _inspect(self, arguments: list[str]) -> bytes:
        return json.dumps([self._get(name) for name in arguments[1:]]).encode()

    def _list(self, arguments: list[str]) -> bytes:
        filters = [
            arguments[i + 1].removeprefix("label=")
            for i, a in enumerate(arguments)
            if a == "--filter"
        ]
        shown = [
            container
            for container in self.containers.values()
            if ("--all" in arguments or container["State"]["Status"] == "running")
            and all(_has_label(container, wanted) for wanted in filters)
        ]
        if "--quiet" in arguments:
            return "\n".join(container["Id"] for container in shown).encode()
        return "\n".join(
            container["Config"]["Labels"].get("arf.gpus", "") for container in shown
        ).encode()

    def _inspect_image(self, arguments: list[str]) -> bytes:
        if arguments[-1] not in self.images:
            raise ServerCommandError("docker", 1, f"Error: No such image: {arguments[-1]}")
        return b"sha256:abc"

    def _run(self, arguments: list[str]) -> bytes:
        name = arguments[arguments.index("--name") + 1]
        labels = dict(
            item.removeprefix("--label=").split("=", 1)
            for item in arguments
            if item.startswith("--label=")
        )
        if self.run_outcome == "refused":
            raise ServerCommandError("docker", 125, "docker: invalid reference format")
        if name in self.containers:
            raise ServerCommandError(
                "docker", 125, f'Conflict. The container name "/{name}" is already in use'
            )
        self.add_container(name, labels, "created" if self.run_outcome == "created" else "running")
        self.containers[name]["Mounts"] = {
            mount.split(",")[2].removeprefix("dst="): mount.split(",")[1].removeprefix("src=")
            for mount in (item.removeprefix("--mount=") for item in arguments)
            if mount.startswith("type=bind")
        }
        if self.run_outcome == "vanishes":
            del self.containers[name]
        if self.run_outcome == "unreachable":
            raise ServerUnreachableError("ssh: connection reset")
        if self.run_outcome in ("created", "failed_after_start"):
            raise ServerCommandError("docker", 125, "docker: error from daemon")
        return f"id-{name}\n".encode()

    def _logs(self, arguments: list[str]) -> bytes:
        if self.is_removed_before_logs:
            self.containers.pop(arguments[-1].removeprefix("id-"), None)
        self._get(arguments[-1])
        return b"step 1\n"

    def _wait(self, arguments: list[str]) -> bytes:
        container = self._get(arguments[-1])
        is_evaluator = container["Config"]["Labels"].get("arf.kind") == "evaluator"
        if is_evaluator and container["State"]["Status"] == "running":
            self.end(arguments[-1], self._evaluate(container["Mounts"]))
        return str(container["State"]["ExitCode"]).encode()

    def _evaluate(self, mounts: dict[str, str]) -> int:
        """Run the snapshot's evaluator on the mounted folders, as the container would."""
        self.evaluator_runs += 1
        script = [sys.executable, "-I", f"{mounts['/evaluator']}/evaluate.py"]
        argv = [*script, mounts["/checkpoints"], mounts["/scores"]]
        return subprocess.run(argv, capture_output=True, check=False).returncode

    def _end_by_signal(self, name: str, exit_code: int) -> bytes:
        container = self._get(name)
        if container["State"]["Status"] == "running":
            self.end(name, exit_code)
        return b""

    def _remove(self, arguments: list[str]) -> bytes:
        self._get(arguments[-1])
        del self.containers[arguments[-1]]
        return b""


def _has_label(container: dict[str, Any], wanted: str) -> bool:
    key, _, label = wanted.partition("=")
    labels = container["Config"]["Labels"]
    return key in labels and (not label or labels[key] == label)


class FakeShell(ServerShell):
    """Runs the server helper for real on this machine; answers `docker` from FakeDocker."""

    def __init__(self, docker: FakeDocker) -> None:
        super().__init__(ssh_host=None, environment=os.environ)
        self.docker = docker
        self.unreachable: set[str] = set()
        self.before_helper: Callable[[Sequence[str]], None] | None = None
        self.account_ids: bytes | None = None

    def post_command(
        self, argv: Sequence[str], *, stdin: bytes | None = None, timeout: float = 60
    ) -> CommandOutput:
        name = argv[1] if argv[0] == DOCKER else argv[4]
        if name in self.unreachable:
            raise ServerUnreachableError(f"{name}: no answer")
        if argv[0] == DOCKER:
            return CommandOutput(self.docker.answer(list(argv[1:])), "")
        if name == "account-ids" and self.account_ids is not None:
            return CommandOutput(self.account_ids, "")
        if self.before_helper is not None:
            self.before_helper(argv[4:])
        return super().post_command(argv, stdin=stdin, timeout=timeout)


@pytest.fixture
def settings(tmp_path: Path) -> JobRunnerSettings:
    return JobRunnerSettings(
        ssh_host=None,
        storage_root=str(tmp_path / "root"),
        gpu_indices=(0,),
        python_path=sys.executable,
    )


@pytest.fixture
def docker() -> FakeDocker:
    return FakeDocker()


@pytest.fixture
def shell(docker: FakeDocker) -> FakeShell:
    return FakeShell(docker)


@pytest.fixture
def runner(settings: JobRunnerSettings, shell: FakeShell) -> DockerJobRunner:
    return DockerJobRunner(settings, shell=shell)


@pytest.fixture
def code(tmp_path: Path) -> Path:
    folder = tmp_path / "code"
    folder.mkdir()
    (folder / "train.py").write_text("print('train')")
    return folder


def to_spec(**changes: Any) -> JobSpec:
    fields: dict[str, Any] = {
        "job_id": "job-1",
        "campaign_id": "campaign-1",
        "image": IMAGE,
        "command": ("python3", "train.py"),
        "gpu_count": 1,
        "max_wall_seconds": 600,
    }
    return JobSpec.model_validate({**fields, **changes})


def name_of(settings: JobRunnerSettings, job_id: str = "job-1") -> str:
    return build_container_name(settings, job_id)


def job_path(settings: JobRunnerSettings, job_id: str = "job-1") -> Path:
    return Path(build_job_folder(settings.storage_root, job_id).path)


def test_start_runs_one_container_and_records_it(
    runner: DockerJobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    status = runner.start_job(to_spec(), code_folder=code)
    assert (status.state, status.gpu_indices, status.finished_at) == (JobState.RUNNING, (0,), None)
    folder = job_path(settings)
    spec_file = json.loads((folder / "spec.json").read_text())
    assert spec_file["spec"]["job_id"] == "job-1"
    code_sha256 = spec_file["code_sha256"]
    assert (folder / f"code-{code_sha256}" / "train.py").read_text() == "print('train')"
    assert json.loads((folder / "started.json").read_text())["gpu_indices"] == [0]
    assert docker.count("run") == 1


def test_repeated_start_returns_the_same_job(
    runner: DockerJobRunner, docker: FakeDocker, code: Path
) -> None:
    first = runner.start_job(to_spec(), code_folder=code)
    assert runner.start_job(to_spec(), code_folder=code) == first
    assert docker.count("run") == 1


def test_start_with_other_spec_or_code_conflicts(runner: DockerJobRunner, code: Path) -> None:
    runner.start_job(to_spec(), code_folder=code)
    with pytest.raises(JobConflictError):
        runner.start_job(to_spec(command=("python3", "other.py")), code_folder=code)
    (code / "train.py").write_text("print('changed')")
    with pytest.raises(JobConflictError):
        runner.start_job(to_spec(), code_folder=code)


def test_start_that_lost_the_spec_race_to_another_spec_conflicts(
    runner: DockerJobRunner, shell: FakeShell, settings: JobRunnerSettings, code: Path
) -> None:
    other = {"spec": json.loads(to_spec(gpu_count=0).model_dump_json()), "code_sha256": "0" * 64}

    def write_other_spec_first(arguments: Sequence[str]) -> None:
        if arguments[0] == "write-once" and arguments[1].endswith("spec.json"):
            Path(arguments[1]).write_text(json.dumps(other))

    shell.before_helper = write_other_spec_first
    with pytest.raises(JobConflictError):
        runner.start_job(to_spec(), code_folder=code)


def test_start_killed_after_docker_run_resumes_without_a_second_container(
    runner: DockerJobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    runner.start_job(to_spec(), code_folder=code)
    (job_path(settings) / "started.json").unlink()
    status = DockerJobRunner(settings, shell=FakeShell(docker)).start_job(
        to_spec(), code_folder=code
    )
    assert status.state is JobState.RUNNING
    assert docker.count("run") == 1
    assert (job_path(settings) / "started.json").exists()


def test_start_with_every_gpu_taken_raises(
    runner: DockerJobRunner, docker: FakeDocker, code: Path
) -> None:
    docker.add_container("someone-else", {"arf.kind": "job", "arf.gpus": "0"})
    with pytest.raises(NoFreeGpuError):
        runner.start_job(to_spec(), code_folder=code)
    assert runner.start_job(to_spec(gpu_count=0), code_folder=code).gpu_indices == ()


def test_start_with_an_image_not_on_the_server_raises(
    runner: DockerJobRunner, docker: FakeDocker, code: Path
) -> None:
    docker.images.clear()
    with pytest.raises(JobStartError, match="not on the server"):
        runner.start_job(to_spec(), code_folder=code)


def test_resume_needs_a_finished_job_of_the_same_campaign_with_checkpoints(
    runner: DockerJobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    with pytest.raises(JobStartError, match="not a finished job"):
        runner.start_job(to_spec(job_id="job-2", resume_from_job_id="job-1"), code_folder=code)
    runner.start_job(to_spec(), code_folder=code)
    docker.end(name_of(settings), 0)
    runner.read_job_status("job-1")
    with pytest.raises(JobStartError, match="not a finished job"):
        runner.start_job(to_spec(job_id="job-2", resume_from_job_id="job-1"), code_folder=code)
    other_campaign = to_spec(job_id="job-3", campaign_id="campaign-2", resume_from_job_id="job-1")
    with pytest.raises(JobStartError, match="not a finished job"):
        runner.start_job(other_campaign, code_folder=code)


def test_resume_from_a_job_with_checkpoints_mounts_them(
    runner: DockerJobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    runner.start_job(to_spec(), code_folder=code)
    (job_path(settings) / "checkpoints" / "step-1.pt").write_bytes(b"weights")
    docker.end(name_of(settings), 0)
    runner.read_job_status("job-1")
    resumed = to_spec(job_id="job-2", resume_from_job_id="job-1")
    assert runner.start_job(resumed, code_folder=code).state is JobState.RUNNING
    run = [call for call in docker.calls if call[0] == "run"][-1]
    assert any(item.endswith("checkpoints,dst=/resume,readonly") for item in run)


@pytest.mark.parametrize(("outcome", "is_left"), [("refused", False), ("created", False)])
def test_failed_docker_run_leaves_no_container(
    runner: DockerJobRunner,
    docker: FakeDocker,
    settings: JobRunnerSettings,
    code: Path,
    outcome: str,
    is_left: bool,
) -> None:
    docker.run_outcome = outcome
    with pytest.raises(JobStartError, match="docker run failed"):
        runner.start_job(to_spec(), code_folder=code)
    assert (name_of(settings) in docker.containers) is is_left


def test_docker_run_failing_after_the_start_counts_as_started(
    runner: DockerJobRunner, docker: FakeDocker, code: Path
) -> None:
    docker.run_outcome = "failed_after_start"
    assert runner.start_job(to_spec(), code_folder=code).state is JobState.RUNNING


def test_unknown_run_outcome_raises_and_the_next_start_finds_the_job(
    runner: DockerJobRunner, docker: FakeDocker, code: Path
) -> None:
    docker.run_outcome = "unreachable"
    with pytest.raises(ServerUnreachableError):
        runner.start_job(to_spec(), code_folder=code)
    docker.run_outcome = "started"
    assert runner.start_job(to_spec(), code_folder=code).state is JobState.RUNNING
    assert docker.count("run") == 1


@pytest.mark.parametrize("step", ["read-file", "write-once", "container", "ps", "image", "run"])
def test_start_without_an_answer_raises_unreachable(
    runner: DockerJobRunner, shell: FakeShell, code: Path, step: str
) -> None:
    shell.unreachable.add(step)
    with pytest.raises(ServerUnreachableError):
        runner.start_job(to_spec(), code_folder=code)


def test_finished_job_gets_one_report_with_hashed_files_and_its_container_removed(
    runner: DockerJobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    runner.start_job(to_spec(), code_folder=code)
    folder = job_path(settings)
    (folder / "checkpoints" / "step-1.pt").write_bytes(b"weights")
    (folder / "outputs" / "metrics.json").write_text("{}")
    docker.end(name_of(settings), 0)
    status = runner.read_job_status("job-1")
    report = runner.find_job_report("job-1")
    assert report is not None
    assert status.state is report.state is JobState.SUCCEEDED
    assert [stored.path for stored in report.checkpoints] == ["jobs/job-1/checkpoints/step-1.pt"]
    assert [stored.path for stored in report.outputs] == ["jobs/job-1/outputs/metrics.json"]
    assert (folder / "log.txt").read_text() == "step 1\n"
    assert name_of(settings) not in docker.containers
    assert report.gpu_hours >= 0


def test_failed_job_reports_its_exit_code(
    runner: DockerJobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    runner.start_job(to_spec(), code_folder=code)
    docker.end(name_of(settings), 1)
    report = runner.find_job_report("job-1")
    assert report is not None
    assert (report.state, report.exit_code, report.failure_reason) == (
        JobState.FAILED,
        1,
        "exit code 1",
    )


def test_no_answer_during_a_running_job_writes_nothing(
    runner: DockerJobRunner, shell: FakeShell, settings: JobRunnerSettings, code: Path
) -> None:
    runner.start_job(to_spec(), code_folder=code)
    shell.unreachable.add("container")
    with pytest.raises(ServerUnreachableError):
        runner.read_job_status("job-1")
    assert not (job_path(settings) / "report.json").exists()


def test_container_gone_without_an_end_is_lost(
    runner: DockerJobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    runner.start_job(to_spec(), code_folder=code)
    del docker.containers[name_of(settings)]
    report = runner.find_job_report("job-1")
    assert report is not None
    assert (report.state, report.exit_code) == (JobState.LOST, None)
    assert (job_path(settings) / "log.txt").read_text() == ""


def test_second_finalizer_returns_the_first_report(
    runner: DockerJobRunner,
    shell: FakeShell,
    docker: FakeDocker,
    settings: JobRunnerSettings,
    code: Path,
) -> None:
    runner.start_job(to_spec(), code_folder=code)
    docker.end(name_of(settings), 0)
    winning: list[JobStatus] = []

    def let_another_finalizer_win(arguments: Sequence[str]) -> None:
        if arguments[0] == "write-once" and arguments[1].endswith("report.json"):
            shell.before_helper = None
            docker.end(name_of(settings), 3)
            other = DockerJobRunner(settings, shell=FakeShell(docker))
            winning.append(other.read_job_status("job-1"))

    shell.before_helper = let_another_finalizer_win
    status = runner.read_job_status("job-1")
    assert winning == [status]
    assert status.state is JobState.FAILED
    assert json.loads((job_path(settings) / "report.json").read_text())["exit_code"] == 3


def test_container_left_after_the_report_is_removed(
    runner: DockerJobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    runner.start_job(to_spec(), code_folder=code)
    docker.end(name_of(settings), 0)
    runner.read_job_status("job-1")
    labels = {"arf.job_id": "job-1"}
    docker.add_container(name_of(settings), labels, "exited")
    assert runner.read_job_status("job-1").state is JobState.SUCCEEDED
    assert name_of(settings) not in docker.containers


def test_job_past_its_wall_limit_and_grace_is_killed_as_over_the_wall_limit(
    runner: DockerJobRunner, settings: JobRunnerSettings, code: Path
) -> None:
    runner.start_job(to_spec(), code_folder=code)
    started_path = job_path(settings) / "started.json"
    started = json.loads(started_path.read_text())
    started_path.write_text(json.dumps({**started, "started_at": "2026-01-01T00:00:00+00:00"}))
    status = runner.read_job_status("job-1")
    report = runner.find_job_report("job-1")
    assert report is not None
    assert status.state is JobState.FAILED
    assert report.failure_reason == "wall limit of 600 s reached"
    assert (job_path(settings) / "wall_limit_killed").exists()


def test_cancel_stops_the_job_and_reports_it_cancelled(
    runner: DockerJobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    runner.start_job(to_spec(), code_folder=code)
    status = runner.cancel_job("job-1")
    report = runner.find_job_report("job-1")
    assert report is not None
    assert (status.state, report.exit_code) == (JobState.CANCELLED, 143)
    assert docker.count("stop") == 1
    assert runner.cancel_job("job-1") == status


def test_cancel_after_a_natural_end_keeps_that_end(
    runner: DockerJobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    runner.start_job(to_spec(), code_folder=code)
    docker.end(name_of(settings), 1)
    assert runner.cancel_job("job-1").state is JobState.FAILED
    assert docker.count("stop") == 0
    assert not (job_path(settings) / "cancel_requested").exists()


@pytest.mark.parametrize(
    ("docker_state", "state"),
    [
        ("paused", JobState.RUNNING),
        ("restarting", JobState.RUNNING),
        ("removing", JobState.SUCCEEDED),
        ("dead", JobState.SUCCEEDED),
    ],
)
def test_every_docker_state_maps_to_a_job_state(
    runner: DockerJobRunner,
    docker: FakeDocker,
    settings: JobRunnerSettings,
    code: Path,
    docker_state: str,
    state: JobState,
) -> None:
    runner.start_job(to_spec(), code_folder=code)
    docker.containers[name_of(settings)]["State"]["Status"] = docker_state
    assert runner.read_job_status("job-1").state is state


def test_container_that_never_started_is_not_a_job_yet(
    runner: DockerJobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    docker.run_outcome = "created"
    with pytest.raises(JobStartError):
        runner.start_job(to_spec(), code_folder=code)
    with pytest.raises(UnknownJobError, match="never started"):
        runner.read_job_status("job-1")


@pytest.mark.parametrize("job_id", ["job-9", "../etc", "-rf"])
def test_unknown_or_malformed_job_id_raises(runner: DockerJobRunner, job_id: str) -> None:
    with pytest.raises(UnknownJobError):
        runner.read_job_status(job_id)


def test_running_job_has_no_report_and_a_new_runner_sees_it(
    runner: DockerJobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    started = runner.start_job(to_spec(), code_folder=code)
    assert runner.find_job_report("job-1") is None
    restarted = DockerJobRunner(settings, shell=FakeShell(docker))
    assert restarted.read_job_status("job-1") == started


def test_campaign_listing_reads_every_job_without_writing(
    runner: DockerJobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    for job_id in ("running", "reported", "lost", "ended"):
        runner.start_job(to_spec(job_id=job_id, gpu_count=0), code_folder=code)
    docker.end(name_of(settings, "reported"), 0)
    runner.read_job_status("reported")
    del docker.containers[name_of(settings, "lost")]
    docker.end(name_of(settings, "ended"), 2)
    runner.start_job(
        to_spec(job_id="other", campaign_id="campaign-2", gpu_count=0), code_folder=code
    )
    broken = job_path(settings, "broken")
    broken.mkdir()
    (broken / "spec.json").write_text("{broken")
    calls_before = len(docker.calls)
    listing = runner.read_campaign_jobs("campaign-1")
    states = {status.job_id: status.state for status in listing.statuses}
    assert states == {
        "running": JobState.RUNNING,
        "reported": JobState.SUCCEEDED,
        "lost": JobState.LOST,
        "ended": JobState.FAILED,
    }
    assert listing.unreadable_job_ids == ("broken",)
    assert not (job_path(settings, "ended") / "report.json").exists()
    assert name_of(settings, "ended") in docker.containers
    assert {call[0] for call in docker.calls[calls_before:]} == {"ps", "container"}


def test_campaign_listing_survives_a_job_finalized_between_list_and_inspect(
    runner: DockerJobRunner,
    docker: FakeDocker,
    settings: JobRunnerSettings,
    code: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for job_id in ("done", "running"):
        runner.start_job(to_spec(job_id=job_id, gpu_count=0), code_folder=code)
    docker.end(name_of(settings, "done"), 0)
    other = DockerJobRunner(settings, shell=FakeShell(docker))
    list_containers = docker.answer

    def finalize_after_listing(arguments: list[str]) -> bytes:
        listed = list_containers(arguments)
        if arguments[0] == "ps" and name_of(settings, "done") in docker.containers:
            other.read_job_status("done")
        return listed

    monkeypatch.setattr(docker, "answer", finalize_after_listing)
    listing = runner.read_campaign_jobs("campaign-1")
    states = {status.job_id: status.state for status in listing.statuses}
    assert states == {"done": JobState.SUCCEEDED, "running": JobState.RUNNING}


def test_overlapping_start_with_other_code_never_touches_the_first_starts_code(
    runner: DockerJobRunner,
    shell: FakeShell,
    docker: FakeDocker,
    settings: JobRunnerSettings,
    code: Path,
    tmp_path: Path,
) -> None:
    other_code = tmp_path / "other-code"
    other_code.mkdir()
    (other_code / "train.py").write_text("print('other')")
    conflicts: list[Exception] = []

    def start_the_other_job_first(arguments: Sequence[str]) -> None:
        if arguments[0] == "save-code":
            shell.before_helper = None
            other = DockerJobRunner(settings, shell=FakeShell(docker))
            try:
                other.start_job(to_spec(), code_folder=other_code)
            except JobConflictError as error:
                conflicts.append(error)

    shell.before_helper = start_the_other_job_first
    runner.start_job(to_spec(), code_folder=code)
    assert len(conflicts) == 1
    code_folders = [path for path in job_path(settings).iterdir() if path.name.startswith("code-")]
    assert [(path / "train.py").read_text() for path in code_folders] == ["print('train')"]


def test_container_of_another_job_under_the_same_name_conflicts(
    runner: DockerJobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    labels = {"arf.root": settings.root_tag, "arf.job_id": "job-1", "arf.campaign_id": "other"}
    docker.add_container(name_of(settings), labels)
    with pytest.raises(JobConflictError):
        runner.start_job(to_spec(), code_folder=code)


def test_replaced_container_is_not_read_as_the_jobs(
    runner: DockerJobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    runner.start_job(to_spec(), code_folder=code)
    docker.containers[name_of(settings)]["Id"] = "another-container"
    with pytest.raises(JobConflictError, match="not the one"):
        runner.read_job_status("job-1")


def test_root_account_is_refused(
    runner: DockerJobRunner, shell: FakeShell, docker: FakeDocker, code: Path
) -> None:
    shell.account_ids = b"0 0"
    with pytest.raises(JobStartError, match="root"):
        runner.start_job(to_spec(), code_folder=code)
    assert docker.count("run") == 0


def test_container_vanishing_right_after_docker_run_raises(
    runner: DockerJobRunner, docker: FakeDocker, code: Path
) -> None:
    docker.run_outcome = "vanishes"
    with pytest.raises(JobStartError, match="vanished"):
        runner.start_job(to_spec(), code_folder=code)


def test_damaged_state_file_raises_a_job_runner_error(
    runner: DockerJobRunner, settings: JobRunnerSettings, code: Path
) -> None:
    runner.start_job(to_spec(), code_folder=code)
    (job_path(settings) / "started.json").write_text("{damaged")
    with pytest.raises(UnreadableJobError, match="job-1"):
        runner.read_job_status("job-1")


def test_finalizing_after_another_process_removed_the_container_still_reports(
    runner: DockerJobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    runner.start_job(to_spec(), code_folder=code)
    docker.end(name_of(settings), 0)
    docker.is_removed_before_logs = True
    assert runner.read_job_status("job-1").state is JobState.SUCCEEDED
    assert (job_path(settings) / "log.txt").read_text() == ""


def test_lost_job_is_charged_no_longer_than_its_wall_limit(
    runner: DockerJobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    runner.start_job(to_spec(), code_folder=code)
    started_file = job_path(settings) / "started.json"
    started = json.loads(started_file.read_text())
    started["started_at"] = "2026-01-01T00:00:00+00:00"
    started_file.write_text(json.dumps(started))
    del docker.containers[name_of(settings)]
    report = runner.find_job_report("job-1")
    assert report is not None
    assert report.gpu_hours == pytest.approx((600 + settings.stop_grace_seconds) / 3600)


@pytest.mark.parametrize(
    ("call", "step"),
    [
        ("read_job_status", "container"),
        ("cancel_job", "stop"),
        ("find_job_report", "container"),
        ("read_campaign_jobs", "ps"),
    ],
)
def test_every_call_without_an_answer_raises_unreachable_and_writes_no_report(
    runner: DockerJobRunner,
    shell: FakeShell,
    settings: JobRunnerSettings,
    code: Path,
    call: str,
    step: str,
) -> None:
    runner.start_job(to_spec(), code_folder=code)
    shell.unreachable.add(step)
    argument = "campaign-1" if call == "read_campaign_jobs" else "job-1"
    with pytest.raises(ServerUnreachableError):
        getattr(runner, call)(argument)
    assert not (job_path(settings) / "report.json").exists()


def test_campaign_listing_counts_a_job_started_after_the_docker_listing_as_running(
    runner: DockerJobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    runner.start_job(to_spec(), code_folder=code)
    started_file = job_path(settings) / "started.json"
    started = json.loads(started_file.read_text())
    started["started_at"] = "2099-01-01T00:00:00+00:00"
    started_file.write_text(json.dumps(started))
    del docker.containers[name_of(settings)]
    assert [status.state for status in runner.read_campaign_jobs("campaign-1").statuses] == [
        JobState.RUNNING
    ]


SAMPLE_EVALUATOR = Path(__file__).parents[1] / "evaluator" / "sample_evaluator"


@pytest.fixture
def evaluator_folder(tmp_path: Path) -> Path:
    return Path(shutil.copytree(SAMPLE_EVALUATOR, tmp_path / "evaluator"))


@pytest.fixture
def scorer(settings: JobRunnerSettings, shell: FakeShell, evaluator_folder: Path) -> JobRunner:
    evaluator = EvaluatorSettings(
        folder=str(evaluator_folder), image=IMAGE, command=("python3", "evaluate.py")
    )
    scoring_settings = settings.model_copy(update={"evaluator": evaluator})
    return DockerJobRunner(scoring_settings, shell=shell)


def finish_job(
    runner: JobRunner,
    docker: FakeDocker,
    settings: JobRunnerSettings,
    code: Path,
    *,
    job_id: str = "job-1",
    exit_code: int = 0,
) -> None:
    runner.start_job(to_spec(job_id=job_id, gpu_count=0), code_folder=code)
    checkpoints = job_path(settings, job_id) / "checkpoints"
    (checkpoints / "model.json").write_text(json.dumps({"weights": [2.5]}))
    docker.end(name_of(settings, job_id), exit_code)
    runner.read_job_status(job_id)


def edit_one_line(evaluator_folder: Path) -> None:
    code = evaluator_folder / "evaluate.py"
    code.write_text(code.read_text().replace("** 2", "** 4"))


def test_a_finished_job_is_scored_with_the_current_evaluator_hash(
    scorer: JobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    finish_job(scorer, docker, settings, code)

    job_scores = scorer.score_job("job-1")

    assert job_scores.evaluator_hash == scorer.read_evaluator_hash()
    assert [(item.metric, item.score) for item in job_scores.scores] == [("mse", 3.5 / 3)]
    assert scorer.read_job_scores("job-1") == (job_scores,)
    assert not any(name.startswith("arf-eval") for name in docker.containers)


def test_scoring_again_returns_the_stored_scores(
    scorer: JobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    finish_job(scorer, docker, settings, code)
    first = scorer.score_job("job-1")

    assert scorer.score_job("job-1") == first
    assert docker.evaluator_runs == 1


def test_one_edited_line_changes_the_hash_and_scores_the_job_again(
    scorer: JobRunner,
    docker: FakeDocker,
    settings: JobRunnerSettings,
    code: Path,
    evaluator_folder: Path,
) -> None:
    finish_job(scorer, docker, settings, code)
    first = scorer.score_job("job-1")
    edit_one_line(evaluator_folder)

    second = scorer.score_job("job-1")

    assert second.evaluator_hash != first.evaluator_hash
    assert second.scores != first.scores
    assert len(scorer.read_job_scores("job-1")) == 2


def test_a_running_scoring_container_is_joined_not_replaced(
    scorer: JobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    finish_job(scorer, docker, settings, code)
    shell_runs = docker.count("run")
    snapshot_hash = scorer.read_evaluator_hash()
    name = build_evaluator_container_name(settings, "job-1", snapshot_hash)
    attempt = f"{snapshot_hash[:12]}-{'0' * 32}"
    attempt_folder = job_path(settings) / "scoring" / attempt
    (attempt_folder / "out").mkdir(parents=True)
    labels = {"arf.kind": "evaluator", "arf.root": settings.root_tag, "arf.job_id": "job-1"}
    docker.add_container(name, {**labels, "arf.attempt": attempt, "arf.gpus": ""})
    docker.containers[name]["Mounts"] = {
        "/evaluator": str(next((Path(settings.storage_root) / "evaluators").iterdir())),
        "/checkpoints": str(job_path(settings) / "checkpoints"),
        "/scores": str(attempt_folder / "out"),
    }

    job_scores = scorer.score_job("job-1")

    assert docker.count("run") == shell_runs
    assert job_scores.evaluator_hash == snapshot_hash
    assert (attempt_folder / "log.txt").exists()


def test_a_running_evaluator_holds_its_gpu(
    scorer: JobRunner, docker: FakeDocker, code: Path
) -> None:
    docker.add_container("arf-eval-other", {"arf.kind": "evaluator", "arf.gpus": "0"})

    with pytest.raises(NoFreeGpuError):
        scorer.start_job(to_spec(), code_folder=code)


def test_a_failing_evaluator_stores_no_scores(
    scorer: JobRunner,
    docker: FakeDocker,
    settings: JobRunnerSettings,
    code: Path,
    evaluator_folder: Path,
) -> None:
    finish_job(scorer, docker, settings, code)
    (evaluator_folder / "config.json").write_text("{}")

    with pytest.raises(ScoringError, match="exited with 1"):
        scorer.score_job("job-1")

    assert scorer.read_job_scores("job-1") == ()
    assert list((job_path(settings) / "scoring").glob("*/log.txt"))
    assert not any(name.startswith("arf-eval") for name in docker.containers)


def test_a_failed_or_running_job_is_not_scored(
    scorer: JobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    scorer.start_job(to_spec(gpu_count=0), code_folder=code)
    with pytest.raises(ScoringError, match="still running"):
        scorer.score_job("job-1")
    finish_job(scorer, docker, settings, code, job_id="job-2", exit_code=1)

    with pytest.raises(ScoringError, match="only a success"):
        scorer.score_job("job-2")


def test_a_job_that_left_a_link_is_not_scored(
    scorer: JobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    scorer.start_job(to_spec(gpu_count=0), code_folder=code)
    (job_path(settings) / "outputs" / "answers.csv").symlink_to("/evaluator/data/test.csv")
    docker.end(name_of(settings), 0)
    scorer.read_job_status("job-1")

    with pytest.raises(ScoringError, match="links"):
        scorer.score_job("job-1")
    assert docker.evaluator_runs == 0


def test_a_job_whose_files_changed_after_its_report_is_not_scored(
    scorer: JobRunner, docker: FakeDocker, settings: JobRunnerSettings, code: Path
) -> None:
    finish_job(scorer, docker, settings, code)
    (job_path(settings) / "checkpoints" / "model.json").write_text('{"weights": [2.0]}')

    with pytest.raises(ScoringError, match="changed after its report"):
        scorer.score_job("job-1")


def test_an_evaluator_with_a_link_is_refused(scorer: JobRunner, evaluator_folder: Path) -> None:
    (evaluator_folder / "answers.csv").symlink_to(evaluator_folder / "data" / "test.csv")

    with pytest.raises(ScoringError, match="past its caps or that cannot be read"):
        scorer.read_evaluator_hash()


def test_scoring_without_an_evaluator_is_refused(runner: DockerJobRunner) -> None:
    with pytest.raises(ScoringError, match="no evaluator"):
        runner.read_evaluator_hash()


def test_a_lost_server_call_while_saving_keeps_the_container_for_the_retry(
    scorer: JobRunner,
    docker: FakeDocker,
    settings: JobRunnerSettings,
    code: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    finish_job(scorer, docker, settings, code)
    real_find_capped_file = JobServer.find_capped_file

    def find_capped_file_after_lost_ssh(server: JobServer, path: str, max_bytes: int) -> bytes:
        raise ServerUnreachableError(f"ssh dropped reading {path} ({max_bytes})")

    monkeypatch.setattr(JobServer, "find_capped_file", find_capped_file_after_lost_ssh)
    with pytest.raises(ServerUnreachableError):
        scorer.score_job("job-1")
    assert any(name.startswith("arf-eval") for name in docker.containers)
    monkeypatch.setattr(JobServer, "find_capped_file", real_find_capped_file)

    job_scores = scorer.score_job("job-1")

    assert docker.evaluator_runs == 1
    assert scorer.read_job_scores("job-1") == (job_scores,)
    assert not any(name.startswith("arf-eval") for name in docker.containers)
