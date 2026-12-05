"""The `docker run` commands of jobs and evaluators, hardened the same way; no I/O here."""

from collections.abc import Sequence
from typing import NamedTuple

from arf.jobrunner.job_folder import build_job_folder, to_code_folder
from arf.jobrunner.settings import EvaluatorSettings, JobRunnerSettings
from arf.schemas.jobs import JobSpec

LABEL_PREFIX = "arf."
JOB_KIND = "job"
EVALUATOR_KIND = "evaluator"
CONTAINER_PREFIX = "arf-job"
EVALUATOR_CONTAINER_PREFIX = "arf-eval"
# Docker reads `--mount` as one CSV line, so these characters would change its meaning.
UNSAFE_MOUNT_CHARACTERS = frozenset(',"\n\r')


def build_container_name(settings: JobRunnerSettings, job_id: str) -> str:
    return f"{CONTAINER_PREFIX}-{settings.root_tag}-{job_id}"


def build_labels(
    spec: JobSpec, *, settings: JobRunnerSettings, gpu_indices: Sequence[int]
) -> dict[str, str]:
    return {
        "kind": JOB_KIND,
        "root": settings.root_tag,
        "job_id": spec.job_id,
        "campaign_id": spec.campaign_id,
        "gpus": ",".join(str(index) for index in gpu_indices),
    }


def build_run_command(
    spec: JobSpec,
    *,
    settings: JobRunnerSettings,
    gpu_indices: Sequence[int],
    account_ids: tuple[int, int],
    code_sha256: str,
) -> list[str]:
    """Return the `docker run` argv; raise ValueError for a uid of 0 or an unsafe mount path."""
    uid, gid = account_ids
    if uid == 0:
        raise ValueError("jobs never run as root")
    labels = build_labels(spec, settings=settings, gpu_indices=gpu_indices)
    command = [settings.docker_path, "run", "--detach", "--pull", "never", "--init=false"]
    command += ["--name", build_container_name(settings, spec.job_id)]
    command += [f"--label={LABEL_PREFIX}{name}={label}" for name, label in labels.items()]
    command += _build_isolation_options(settings, uid=uid, gid=gid)
    command += [f"--mount={mount}" for mount in _build_mounts(spec, settings, code_sha256)]
    command += _build_gpu_options(gpu_indices)
    command += ["--env", "HOME=/tmp", "--env", f"ARF_JOB_ID={spec.job_id}", "--workdir", "/code"]
    command += _build_timeout_options(settings, spec.image, spec.max_wall_seconds)
    return command + list(spec.command)


class EvaluatorRun(NamedTuple):
    """One scoring run: the job, the evaluator version, and the server folders it mounts."""

    job_id: str
    evaluator_hash: str
    attempt_name: str
    snapshot: str
    checkpoints: str
    outputs: str
    scores: str


def build_evaluator_container_name(
    settings: JobRunnerSettings, job_id: str, evaluator_hash: str
) -> str:
    return f"{EVALUATOR_CONTAINER_PREFIX}-{settings.root_tag}-{job_id}-{evaluator_hash[:12]}"


def build_evaluator_run_command(
    evaluator_run: EvaluatorRun,
    *,
    settings: JobRunnerSettings,
    evaluator: EvaluatorSettings,
    gpu_indices: Sequence[int],
    account_ids: tuple[int, int],
) -> list[str]:
    """The evaluator's `docker run` argv, hardened like a job's; the job's files are read-only
    and `/scores` is the only place it writes. Raise ValueError for a uid of 0 or an unsafe path.
    """
    uid, gid = account_ids
    if uid == 0:
        raise ValueError("evaluators never run as root")
    labels = {
        "kind": EVALUATOR_KIND,
        "root": settings.root_tag,
        "job_id": evaluator_run.job_id,
        "attempt": evaluator_run.attempt_name,
        "gpus": ",".join(str(index) for index in gpu_indices),
    }
    name = build_evaluator_container_name(
        settings, evaluator_run.job_id, evaluator_run.evaluator_hash
    )
    command = [settings.docker_path, "run", "--detach", "--pull", "never", "--init=false"]
    command += ["--name", name]
    command += [f"--label={LABEL_PREFIX}{key}={label}" for key, label in labels.items()]
    command += _build_isolation_options(settings, uid=uid, gid=gid)
    command += [
        f"--mount={_to_mount(evaluator_run.snapshot, '/evaluator', is_read_only=True)}",
        f"--mount={_to_mount(evaluator_run.checkpoints, '/checkpoints', is_read_only=True)}",
        f"--mount={_to_mount(evaluator_run.outputs, '/outputs', is_read_only=True)}",
        f"--mount={_to_mount(evaluator_run.scores, '/scores', is_read_only=False)}",
    ]
    command += _build_gpu_options(gpu_indices)
    command += ["--env", "HOME=/tmp", "--env", "PYTHONDONTWRITEBYTECODE=1"]
    command += ["--workdir", "/evaluator"]
    command += _build_timeout_options(settings, evaluator.image, evaluator.max_wall_seconds)
    return command + list(evaluator.command)


def _build_timeout_options(settings: JobRunnerSettings, image: str, wall_seconds: int) -> list[str]:
    """`timeout` as the entrypoint ends the container at its wall limit even with no controller."""
    grace = str(settings.stop_grace_seconds)
    command = ["--stop-timeout", grace, "--entrypoint", "timeout", image]
    return command + ["--signal=TERM", f"--kill-after={grace}", str(wall_seconds)]


def _build_isolation_options(settings: JobRunnerSettings, *, uid: int, gid: int) -> list[str]:
    return [
        "--user",
        f"{uid}:{gid}",
        "--network",
        "none",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--pids-limit",
        str(settings.pids),
        "--memory",
        str(settings.memory_bytes),
        "--memory-swap",
        str(settings.memory_bytes),
        "--cpus",
        str(settings.cpus),
        "--shm-size",
        str(settings.shm_bytes),
        "--tmpfs",
        f"/tmp:size={settings.tmp_bytes},nosuid,nodev",
        "--log-driver",
        "local",
        "--log-opt",
        f"max-size={settings.log_bytes}",
        "--log-opt",
        "max-file=1",
        "--log-opt",
        "compress=false",
    ]


def _build_mounts(spec: JobSpec, settings: JobRunnerSettings, code_sha256: str) -> list[str]:
    folder = build_job_folder(settings.storage_root, spec.job_id)
    mounts = [
        _to_mount(to_code_folder(folder, code_sha256), "/code", is_read_only=True),
        _to_mount(folder.checkpoints, "/checkpoints", is_read_only=False),
        _to_mount(folder.outputs, "/outputs", is_read_only=False),
    ]
    if spec.resume_from_job_id is not None:
        resumed = build_job_folder(settings.storage_root, spec.resume_from_job_id)
        mounts.append(_to_mount(resumed.checkpoints, "/resume", is_read_only=True))
    if settings.data_root is not None:
        mounts.append(_to_mount(settings.data_root, "/data", is_read_only=True))
    return mounts


def _build_gpu_options(gpu_indices: Sequence[int]) -> list[str]:
    if not gpu_indices:
        return ["--env", "NVIDIA_VISIBLE_DEVICES=void"]
    devices = ",".join(str(index) for index in gpu_indices)
    # Docker reads `--gpus` as CSV, so a list of devices needs the inner quotes.
    return ["--gpus", f'"device={devices}"', "--env", "NVIDIA_DRIVER_CAPABILITIES=compute,utility"]


def _to_mount(source: str, target: str, *, is_read_only: bool) -> str:
    if UNSAFE_MOUNT_CHARACTERS & set(source):
        raise ValueError(f"mount source {source!r} holds a character Docker would misread")
    option = f"type=bind,src={source},dst={target}"
    return f"{option},readonly" if is_read_only else option
