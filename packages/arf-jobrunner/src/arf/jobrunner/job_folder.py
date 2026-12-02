"""Where a job keeps its state and files on the GPU machine; no I/O here."""

from typing import NamedTuple

from arf.schemas.jobs import to_job_folder


class JobFolder(NamedTuple):
    """Absolute paths on the GPU machine; every state file is written once."""

    path: str
    spec: str
    started: str
    cancel_requested: str
    wall_limit_killed: str
    report: str
    log: str
    checkpoints: str
    outputs: str


def build_job_folder(storage_root: str, job_id: str) -> JobFolder:
    path = f"{storage_root}/{to_job_folder(job_id)}"
    return JobFolder(
        path=path,
        spec=f"{path}/spec.json",
        started=f"{path}/started.json",
        cancel_requested=f"{path}/cancel_requested",
        wall_limit_killed=f"{path}/wall_limit_killed",
        report=f"{path}/report.json",
        log=f"{path}/log.txt",
        checkpoints=f"{path}/checkpoints",
        outputs=f"{path}/outputs",
    )


def to_code_folder(folder: JobFolder, code_sha256: str) -> str:
    """Named after the code's hash: never replaced, so a running job's `/code` never changes."""
    return f"{folder.path}/code-{code_sha256}"


def to_storage_path(storage_root: str, server_path: str) -> str:
    """`server_path` relative to the storage root, as reports name files."""
    prefix = f"{storage_root}/"
    if not server_path.startswith(prefix):
        raise ValueError(f"{server_path!r} is outside {storage_root!r}")
    return server_path.removeprefix(prefix)
