"""The write-once state files a job leaves in its folder, read back by any later job runner."""

from pydantic import AwareDatetime

from arf.schemas.base import NonEmptyText, SchemaModel, Sha256
from arf.schemas.jobs import GpuIndices, JobSpec


class SpecFile(SchemaModel):
    """`spec.json`: what was asked for, and the hash of the code uploaded with it."""

    spec: JobSpec
    code_sha256: Sha256


class StartedFile(SchemaModel):
    """`started.json`: written once Docker reports the container started."""

    container_id: NonEmptyText
    gpu_indices: GpuIndices
    started_at: AwareDatetime
