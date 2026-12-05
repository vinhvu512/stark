"""Where the job runner runs jobs and what every job may use."""

import hashlib
import re
from posixpath import normpath
from typing import Annotated, Self

from pydantic import Field, StringConstraints, model_validator

from arf.schemas.base import NonNegativeCount, PositiveCount, PositiveNumber, SchemaModel
from arf.schemas.jobs import CommandArgument, ImageReference

# Docker reads `--mount` as one CSV line, so `,` and `"` would change its meaning.
ServerPath = Annotated[
    str, StringConstraints(max_length=1024, pattern=re.compile(r'^/[^\x00-\x1f\x7f,"]*(?![\s\S])'))
]
# An `ssh` host alias; a leading dash would be read as an option.
SshHost = Annotated[
    str,
    StringConstraints(
        max_length=255, pattern=re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]*(?![\s\S])")
    ),
]
GIB = 2**30


class EvaluatorSettings(SchemaModel):
    """The evaluator the operator configured: a folder on the GPU machine, an image and a command.

    The command runs in `/evaluator`. Every file is hashed and copied each time a new version is
    used, so `max_files`, `max_bytes` and `hash_timeout_seconds` bound that work.
    """

    folder: ServerPath
    image: ImageReference
    command: Annotated[tuple[CommandArgument, ...], Field(min_length=1)]
    gpu_count: NonNegativeCount = 0
    max_wall_seconds: PositiveCount = 3600
    max_files: PositiveCount = 100_000
    max_bytes: PositiveCount = 200 * GIB
    hash_timeout_seconds: PositiveCount = 3600

    @model_validator(mode="after")
    def assert_folder_plain(self) -> Self:
        if not _is_plain_path(self.folder):
            raise ValueError("folder: must be a plain absolute path, not the root")
        return self


class JobRunnerSettings(SchemaModel):
    """`ssh_host` None runs everything on this machine; paths are on the GPU machine.

    Holdout and evaluator data never go under `data_root`: every job can read it.
    """

    ssh_host: SshHost | None
    storage_root: ServerPath
    data_root: ServerPath | None = None
    gpu_indices: Annotated[tuple[NonNegativeCount, ...], Field(max_length=64)]
    memory_bytes: PositiveCount = 16 * GIB
    cpus: PositiveNumber = 8.0
    pids: PositiveCount = 1024
    shm_bytes: PositiveCount = 2 * GIB
    tmp_bytes: PositiveCount = GIB
    log_bytes: PositiveCount = 50 * 2**20
    stop_grace_seconds: PositiveCount = 30
    finalize_timeout_seconds: PositiveCount = 1800
    # Each of `checkpoints/` and `outputs/` is hashed under these two caps.
    hash_max_files: PositiveCount = 10_000
    hash_max_bytes: PositiveCount = 200 * GIB
    docker_path: ServerPath = "/usr/bin/docker"
    python_path: ServerPath = "/usr/bin/python3"
    evaluator: EvaluatorSettings | None = None

    @model_validator(mode="after")
    def assert_paths_plain(self) -> Self:
        for name in ("storage_root", "data_root", "docker_path", "python_path"):
            path = getattr(self, name)
            if path is not None and not _is_plain_path(path):
                raise ValueError(f"{name}: must be a plain absolute path, not the root")
        return self

    @model_validator(mode="after")
    def assert_evaluator_apart(self) -> Self:
        if self.evaluator is None:
            return self
        roots = (self.storage_root, self.data_root)
        if any(root is not None and _is_overlapping(self.evaluator.folder, root) for root in roots):
            raise ValueError("evaluator.folder: must not overlap storage_root or data_root")
        return self

    @model_validator(mode="after")
    def assert_data_apart_from_storage(self) -> Self:
        if self.data_root is not None and _is_overlapping(self.data_root, self.storage_root):
            raise ValueError("data_root: must not be inside, equal to or above storage_root")
        return self

    @model_validator(mode="after")
    def assert_gpus_unique(self) -> Self:
        if len(set(self.gpu_indices)) != len(self.gpu_indices):
            raise ValueError("gpu_indices: an index appears more than once")
        return self

    @property
    def root_tag(self) -> str:
        """Marks every container of this storage root, so runners never touch each other's."""
        return hashlib.sha256(self.storage_root.encode()).hexdigest()[:12]


def _is_plain_path(path: str) -> bool:
    return path != "/" and not path.startswith("//") and normpath(path) == path


def _is_overlapping(first: str, second: str) -> bool:
    return first == second or first.startswith(f"{second}/") or second.startswith(f"{first}/")
