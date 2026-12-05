from typing import Any

import pytest

from arf.jobrunner.docker_command import (
    EvaluatorRun,
    build_container_name,
    build_evaluator_container_name,
    build_evaluator_run_command,
    build_run_command,
)
from arf.jobrunner.settings import EvaluatorSettings, JobRunnerSettings
from arf.schemas.jobs import JobSpec

IMAGE = "python:3.12-slim@sha256:" + "a" * 64
CODE_SHA256 = "c" * 64
SETTINGS = JobRunnerSettings(ssh_host=None, storage_root="/srv/arf", gpu_indices=(0, 1))


def to_spec(**changes: Any) -> JobSpec:
    return JobSpec.model_validate(
        {
            "job_id": "job-1",
            "campaign_id": "campaign-1",
            "image": IMAGE,
            "command": ("python3", "train.py", "--name", "a b; rm -rf /"),
            "gpu_count": 1,
            "max_wall_seconds": 600,
            **changes,
        }
    )


def to_command(
    spec: JobSpec | None = None,
    gpus: tuple[int, ...] = (0,),
    settings: JobRunnerSettings = SETTINGS,
) -> list[str]:
    return build_run_command(
        spec or to_spec(),
        settings=settings,
        gpu_indices=gpus,
        account_ids=(1000, 1000),
        code_sha256=CODE_SHA256,
    )


def test_container_name_carries_the_storage_root_tag() -> None:
    assert build_container_name(SETTINGS, "job-1") == f"arf-job-{SETTINGS.root_tag}-job-1"
    assert f"--label=arf.root={SETTINGS.root_tag}" in to_command()


@pytest.mark.parametrize(
    "flag",
    [
        "--read-only",
        "no-new-privileges",
        "1000:1000",
        "/tmp:size=1073741824,nosuid,nodev",
        "--init=false",
        "--label=arf.gpus=0",
        "--label=arf.campaign_id=campaign-1",
        "max-file=1",
        "compress=false",
    ],
)
def test_run_command_is_hardened(flag: str) -> None:
    assert flag in to_command()


def test_run_command_has_no_network_and_no_capabilities() -> None:
    command = to_command()
    assert command[command.index("--network") + 1] == "none"
    assert command[command.index("--cap-drop") + 1] == "ALL"
    assert command[command.index("--log-driver") + 1] == "local"


def test_command_items_stay_separate_arguments_after_the_wall_limit() -> None:
    command = to_command()
    tail = command[command.index(IMAGE) :]
    assert tail == [IMAGE, "--signal=TERM", "--kill-after=30", "600", "python3", "train.py"] + [
        "--name",
        "a b; rm -rf /",
    ]
    assert command[command.index("--entrypoint") + 1] == "timeout"


def test_cpu_job_sees_no_gpu() -> None:
    command = to_command(gpus=())
    assert "--gpus" not in command
    assert "NVIDIA_VISIBLE_DEVICES=void" in command
    assert "--label=arf.gpus=" in command


@pytest.mark.parametrize(("gpus", "device"), [((0,), '"device=0"'), ((0, 1), '"device=0,1"')])
def test_gpu_job_is_pinned_to_its_devices(gpus: tuple[int, ...], device: str) -> None:
    command = to_command(gpus=gpus)
    assert command[command.index("--gpus") + 1] == device
    assert "NVIDIA_VISIBLE_DEVICES=void" not in command


def test_code_and_resume_are_read_only_and_outputs_are_writable() -> None:
    mounts = [item for item in to_command(to_spec(resume_from_job_id="job-0")) if "--mount" in item]
    code = f"--mount=type=bind,src=/srv/arf/jobs/job-1/code-{CODE_SHA256},dst=/code,readonly"
    assert code in mounts
    assert "--mount=type=bind,src=/srv/arf/jobs/job-0/checkpoints,dst=/resume,readonly" in mounts
    assert "--mount=type=bind,src=/srv/arf/jobs/job-1/checkpoints,dst=/checkpoints" in mounts
    assert "--mount=type=bind,src=/srv/arf/jobs/job-1/outputs,dst=/outputs" in mounts


def test_data_root_is_mounted_read_only() -> None:
    settings = SETTINGS.model_copy(update={"data_root": "/srv/data"})
    assert "--mount=type=bind,src=/srv/data,dst=/data,readonly" in to_command(settings=settings)


def test_root_uid_is_refused() -> None:
    with pytest.raises(ValueError, match="root"):
        build_run_command(
            to_spec(),
            settings=SETTINGS,
            gpu_indices=(0,),
            account_ids=(0, 0),
            code_sha256=CODE_SHA256,
        )


EVALUATOR = EvaluatorSettings(
    folder="/srv/evaluator", image=IMAGE, command=("python3", "evaluate.py"), max_wall_seconds=900
)
EVALUATOR_RUN = EvaluatorRun(
    job_id="job-1",
    evaluator_hash="e" * 64,
    attempt_name="e" * 12 + "-" + "f" * 32,
    snapshot="/srv/arf/evaluators/" + "d" * 64,
    checkpoints="/srv/arf/jobs/job-1/checkpoints",
    outputs="/srv/arf/jobs/job-1/outputs",
    scores="/srv/arf/jobs/job-1/scoring/attempt/out",
)


def to_evaluator_command(gpus: tuple[int, ...] = ()) -> list[str]:
    return build_evaluator_run_command(
        EVALUATOR_RUN,
        settings=SETTINGS,
        evaluator=EVALUATOR,
        gpu_indices=gpus,
        account_ids=(1000, 1000),
    )


def test_evaluator_container_is_named_per_job_and_evaluator_version() -> None:
    name = build_evaluator_container_name(SETTINGS, "job-1", "e" * 64)

    assert name == f"arf-eval-{SETTINGS.root_tag}-job-1-{'e' * 12}"
    assert name in to_evaluator_command()


@pytest.mark.parametrize(
    "flag",
    [
        "--read-only",
        "no-new-privileges",
        "1000:1000",
        "--label=arf.kind=evaluator",
        "--label=arf.gpus=0",
        f"--label=arf.attempt={EVALUATOR_RUN.attempt_name}",
        "PYTHONDONTWRITEBYTECODE=1",
        "--kill-after=30",
    ],
)
def test_evaluator_command_is_hardened_and_labelled(flag: str) -> None:
    assert flag in to_evaluator_command(gpus=(0,))


def test_evaluator_has_no_network_no_campaign_label_and_a_wall_limit() -> None:
    command = to_evaluator_command()

    assert command[command.index("--network") + 1] == "none"
    assert not any(item.startswith("--label=arf.campaign_id") for item in command)
    assert command[-3:] == ["900", "python3", "evaluate.py"]


def test_evaluator_writes_only_its_scores_folder() -> None:
    mounts = [item for item in to_evaluator_command() if item.startswith("--mount=")]

    assert mounts == [
        f"--mount=type=bind,src={EVALUATOR_RUN.snapshot},dst=/evaluator,readonly",
        f"--mount=type=bind,src={EVALUATOR_RUN.checkpoints},dst=/checkpoints,readonly",
        f"--mount=type=bind,src={EVALUATOR_RUN.outputs},dst=/outputs,readonly",
        f"--mount=type=bind,src={EVALUATOR_RUN.scores},dst=/scores",
    ]


def test_an_evaluator_never_runs_as_root() -> None:
    with pytest.raises(ValueError, match="root"):
        build_evaluator_run_command(
            EVALUATOR_RUN,
            settings=SETTINGS,
            evaluator=EVALUATOR,
            gpu_indices=(),
            account_ids=(0, 0),
        )
