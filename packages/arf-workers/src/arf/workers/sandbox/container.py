"""The rules every worker container runs under, as a Docker command line; no I/O here."""

from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple

LABEL_PREFIX = "arf."
HOME_FOLDER = "/home/worker"
# Docker reads `--mount` as one CSV line, so these characters would change its meaning.
UNSAFE_MOUNT_CHARACTERS = frozenset(',"\n\r')


class Mount(NamedTuple):
    source: Path
    target: str
    is_read_only: bool


class ContainerLimits(NamedTuple):
    memory_bytes: int = 4 * 2**30
    cpus: float = 2.0
    pids: int = 256
    home_bytes: int = 256 * 2**20
    tmp_bytes: int = 512 * 2**20


class ContainerSpec(NamedTuple):
    """One container. `passed_variables` are set by name only, so their values stay off argv."""

    image: str
    name: str
    labels: Mapping[str, str]
    user: tuple[int, int]
    network: str
    command: tuple[str, ...]
    mounts: tuple[Mount, ...] = ()
    variables: Mapping[str, str] = {}
    passed_variables: tuple[str, ...] = ()
    working_folder: str = "/"
    network_alias: str | None = None
    extra_hosts: tuple[str, ...] = ()
    limits: ContainerLimits = ContainerLimits()


def build_create_command(spec: ContainerSpec, *, docker: str) -> list[str]:
    """Return the `docker create` command; raise ValueError for a spec that breaks a rule."""
    assert_safe_spec(spec)
    uid, gid = spec.user
    command = [docker, "create", "--pull", "never", "--name", spec.name, "--interactive"]
    command += [f"--label={LABEL_PREFIX}{name}={label}" for name, label in spec.labels.items()]
    command += _build_isolation_options(spec.limits, uid=uid, gid=gid)
    command += ["--network", spec.network]
    if spec.network_alias is not None:
        command += ["--network-alias", spec.network_alias]
    command += [f"--add-host={host}" for host in spec.extra_hosts]
    command += [f"--mount={_to_mount_option(mount)}" for mount in spec.mounts]
    command += [f"--env={name}={value}" for name, value in spec.variables.items()]
    command += [f"--env={name}" for name in spec.passed_variables]
    command += ["--workdir", spec.working_folder, "--entrypoint", spec.command[0], spec.image]
    return command + list(spec.command[1:])


def assert_safe_spec(spec: ContainerSpec) -> None:
    """Raise ValueError for root, a mount Docker would misread, or a variable set twice."""
    if spec.user[0] == 0:
        raise ValueError("a worker container never runs as root")
    if not spec.command:
        raise ValueError("a container needs a command")
    for mount in spec.mounts:
        if UNSAFE_MOUNT_CHARACTERS & set(str(mount.source)):
            raise ValueError(
                f"{mount.source}: a mounted path cannot hold a comma, quote or newline"
            )
    twice = set(spec.variables) & set(spec.passed_variables)
    if twice:
        raise ValueError(f"set both by name and by value: {', '.join(sorted(twice))}")


def _build_isolation_options(limits: ContainerLimits, *, uid: int, gid: int) -> list[str]:
    owner = f"uid={uid},gid={gid}"
    # Pinned so a daemon default cannot add a readable process 1 or a runtime never measured.
    return [
        "--init=false",
        "--runtime",
        "runc",
        "--user",
        f"{uid}:{gid}",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--ulimit",
        "core=0",
        "--pids-limit",
        str(limits.pids),
        "--memory",
        str(limits.memory_bytes),
        "--memory-swap",
        str(limits.memory_bytes),
        "--cpus",
        str(limits.cpus),
        "--tmpfs",
        f"{HOME_FOLDER}:rw,nosuid,nodev,size={limits.home_bytes},{owner},mode=700",
        "--tmpfs",
        f"/tmp:rw,nosuid,nodev,size={limits.tmp_bytes},mode=1777",
        "--log-driver",
        "none",
    ]


def _to_mount_option(mount: Mount) -> str:
    option = f"type=bind,source={mount.source},target={mount.target}"
    return f"{option},readonly" if mount.is_read_only else option
