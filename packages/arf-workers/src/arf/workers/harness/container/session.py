"""One worker container session: network, egress proxy and worker, watched and always removed."""

import contextlib
import io
import itertools
import json
import os
import subprocess
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from enum import StrEnum
from pathlib import Path
from typing import IO, BinaryIO, NamedTuple, cast

from arf.workers.harness.container.docker_client import (
    DockerClient,
    DockerError,
    to_short_text,
)
from arf.workers.sandbox.container import LABEL_PREFIX, ContainerSpec, build_create_command

PROXY_READY_SECONDS = 20
CLEANUP_SECONDS = 30
SECONDS_TO_STOP = 10
WATCH_INTERVAL_SECONDS = 0.5
FOLDER_CHECK_SECONDS = 2.0
# A worker looping on refused connections must not fill the disk through the log.
MAX_EGRESS_LOG_BYTES = 16 * 2**20
CHUNK_BYTES = 65_536
# `docker start` itself failed: the container never ran, so nothing was spent.
DOCKER_START_FAILURES = frozenset({125, 126, 127})
TIMEOUT_EXIT_CODE = 124
KILLED_EXIT_CODE = 137


class StopReason(StrEnum):
    DEADLINE = "deadline"
    OUTPUT_LIMIT = "output_limit"
    MEMORY = "memory"


class OutputCaps(NamedTuple):
    transcript_bytes: int = 64 * 2**20
    workspace_bytes: int = 512 * 2**20
    records_bytes: int = 64 * 2**20
    stderr_bytes: int = 64 * 2**10
    folder_entries: int = 20_000


class ContainerRequest(NamedTuple):
    """`passed_values` hold the values of the worker's `passed_variables`, for Docker alone."""

    worker: ContainerSpec
    proxy: ContainerSpec
    network_name: str
    network_labels: Mapping[str, str]
    user_message: bytes
    deadline_seconds: float
    passed_values: Mapping[str, str]
    caps: OutputCaps = OutputCaps()


class SessionPaths(NamedTuple):
    transcript: Path
    egress: Path
    workspace: Path
    records: Path


class ContainerOutcome(NamedTuple):
    transcript_lines: list[str]
    exit_code: int
    stderr: str
    stop_reason: StopReason | None
    is_worker_stopped: bool = True


class ContainerNotStarted(Exception):
    """The worker never ran; nothing was spent."""


def post_container_session(
    request: ContainerRequest, *, docker: DockerClient, paths: SessionPaths
) -> ContainerOutcome:
    """Run the worker to its end; raise ContainerNotStarted when it never ran.

    Removing every object it created is attempted before it returns or raises; a worker that
    may outlive a failed removal gives `is_worker_stopped=False`.
    """
    created: list[list[str]] = []
    processes: list[subprocess.Popen[bytes]] = []
    log_threads: list[threading.Thread] = []
    try:
        _create_network(request, docker=docker, created=created)
        processes.append(
            _start_proxy(request, docker=docker, paths=paths, created=created, threads=log_threads)
        )
        _create_container(request.worker, docker=docker, passed_values=request.passed_values)
        created.append(["rm", "--force", request.worker.name])
        outcome = _attend_worker(request, docker=docker, paths=paths)
    except DockerError as error:
        raise ContainerNotStarted(str(error)) from None
    finally:
        cleanup_failures = _remove_objects(created, docker=docker)
        for process in processes:
            _stop_process(process)
        for thread in log_threads:
            thread.join(SECONDS_TO_STOP)
    is_worker_stopped = not cleanup_failures or _is_worker_stopped(request.worker.name, docker)
    return outcome._replace(is_worker_stopped=is_worker_stopped)


def sweep_expired_objects(docker: DockerClient, *, owner: str) -> None:
    """Remove containers and networks of `owner` whose deadline label has passed; never others.

    Best effort: a failure leaves the objects for the next sweep.
    """
    now = time.time()
    owner_filter = f"label={LABEL_PREFIX}owner={owner}"
    deadline_format = f'{{{{.Names}}}}\t{{{{.Label "{LABEL_PREFIX}deadline"}}}}'
    network_format = deadline_format.replace("Names", "Name")
    listings = (
        (["ps", "--all", "--filter", owner_filter, "--format", deadline_format], ["rm", "--force"]),
        (
            ["network", "ls", "--filter", owner_filter, "--format", network_format],
            ["network", "rm"],
        ),
    )
    for listing, removal in listings:
        with contextlib.suppress(DockerError):
            _remove_expired(docker, listing, removal, now=now)


def _remove_expired(
    docker: DockerClient, listing: list[str], removal: list[str], *, now: float
) -> None:
    expired_names = _to_expired_names(docker.post_command(listing).stdout, now=now)
    if expired_names:
        docker.post_command([*removal, *expired_names], timeout=CLEANUP_SECONDS)


def _to_expired_names(listing: str, *, now: float) -> list[str]:
    expired: list[str] = []
    for line in listing.splitlines():
        name, _, deadline = line.partition("\t")
        if name and deadline.isdigit() and int(deadline) < now:
            expired.append(name)
    return expired


def _create_network(
    request: ContainerRequest, *, docker: DockerClient, created: list[list[str]]
) -> None:
    labels = [
        f"--label={LABEL_PREFIX}{name}={label}" for name, label in request.network_labels.items()
    ]
    # Without isolated mode the worker could reach the host through the bridge address.
    docker.post_command(
        [
            "network",
            "create",
            "--internal",
            "--driver",
            "bridge",
            "--opt",
            "com.docker.network.bridge.gateway_mode_ipv4=isolated",
            *labels,
            request.network_name,
        ]
    )
    created.append(["network", "rm", request.network_name])


def _create_container(
    spec: ContainerSpec, *, docker: DockerClient, passed_values: Mapping[str, str]
) -> None:
    try:
        arguments = build_create_command(spec, docker=docker.executable)[1:]
    except ValueError as error:
        raise ContainerNotStarted(str(error)) from None
    docker.post_command(arguments, passed_values=passed_values)


def _start_proxy(
    request: ContainerRequest,
    *,
    docker: DockerClient,
    paths: SessionPaths,
    created: list[list[str]],
    threads: list[threading.Thread],
) -> subprocess.Popen[bytes]:
    proxy = request.proxy
    _create_container(proxy, docker=docker, passed_values={})
    created.insert(0, ["rm", "--force", proxy.name])
    docker.post_command(["network", "connect", "bridge", proxy.name])
    process = _open_docker_process(docker, ["start", "--attach", proxy.name], has_stdin=False)
    is_ready = threading.Event()
    log_thread = threading.Thread(
        target=_save_proxy_log, args=(process, paths.egress, is_ready), daemon=True
    )
    log_thread.start()
    threads.append(log_thread)
    if not is_ready.wait(PROXY_READY_SECONDS):
        process.kill()
        raise ContainerNotStarted("the egress proxy never started listening")
    return process


def _save_proxy_log(
    process: subprocess.Popen[bytes], egress_path: Path, is_ready: threading.Event
) -> None:
    assert process.stdout is not None
    with egress_path.open("ab") as egress_file:
        _save_log_lines(process.stdout, egress_file, is_ready)


def _save_log_lines(
    lines: Iterable[bytes], egress_file: BinaryIO, is_ready: threading.Event
) -> None:
    remaining_bytes = MAX_EGRESS_LOG_BYTES
    for line in lines:
        if len(line) <= remaining_bytes:
            remaining_bytes -= len(line)
            egress_file.write(line)
            egress_file.flush()
        if not is_ready.is_set() and _is_ready_line(line):
            is_ready.set()


def _is_ready_line(line: bytes) -> bool:
    try:
        return json.loads(line).get("event") == "ready"
    except (ValueError, AttributeError):
        return False


def _open_docker_process(
    docker: DockerClient, arguments: list[str], *, has_stdin: bool
) -> subprocess.Popen[bytes]:
    try:
        return subprocess.Popen(
            [docker.executable, *arguments],
            env=docker.environment,
            stdin=subprocess.PIPE if has_stdin else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except (OSError, ValueError) as error:
        raise ContainerNotStarted(f"docker {arguments[0]}: {type(error).__name__}") from None


class _StreamCapture:
    """Keeps a stream's bytes up to a cap, writing them through to a file as they come."""

    def __init__(
        self, cap: int, *, target: BinaryIO | None, should_keep_tail: bool = False
    ) -> None:
        self.cap = cap
        self.target = target
        self.should_keep_tail = should_keep_tail
        self.content = bytearray()
        self.is_over_cap = False

    def save_from(self, stream: io.BufferedIOBase) -> None:
        while chunk := stream.read1(CHUNK_BYTES):
            self._save_chunk(chunk)

    def _save_chunk(self, chunk: bytes) -> None:
        if self.should_keep_tail:
            joined = self.content + chunk
            self.content = joined[max(len(joined) - self.cap, 0) :]
            return
        room = self.cap - len(self.content)
        if len(chunk) > room:
            self.is_over_cap = True
        kept = chunk[: max(room, 0)]
        self.content += kept
        if self.target is not None and kept:
            self.target.write(kept)
            self.target.flush()


def _attend_worker(
    request: ContainerRequest, *, docker: DockerClient, paths: SessionPaths
) -> ContainerOutcome:
    caps = request.caps
    with paths.transcript.open("xb") as transcript_file:
        process = _open_docker_process(
            docker, ["start", "--attach", "--interactive", request.worker.name], has_stdin=True
        )
        stdout = _StreamCapture(caps.transcript_bytes, target=transcript_file)
        stderr = _StreamCapture(caps.stderr_bytes, target=None, should_keep_tail=True)
        threads = _start_stream_threads(process, request.user_message, stdout=stdout, stderr=stderr)
        stop_reason = _watch_worker(request, process, stdout=stdout, paths=paths, docker=docker)
        for thread in threads:
            thread.join(SECONDS_TO_STOP)
    # A worker can overflow and exit between two checks; only the joined streams and folders tell.
    stop_reason = stop_reason or _find_final_overflow(stdout, paths, caps)
    exit_code = process.returncode if process.returncode is not None else KILLED_EXIT_CODE
    stderr_text = stderr.content.decode("utf-8", errors="replace")
    if exit_code in DOCKER_START_FAILURES and not stdout.content:
        raise ContainerNotStarted(f"docker start: {to_short_text(stderr_text)}")
    return ContainerOutcome(
        # `splitlines` would also cut inside JSON text that holds U+2028 or U+0085.
        transcript_lines=stdout.content.decode("utf-8", errors="replace").split("\n"),
        exit_code=exit_code,
        stderr=stderr_text,
        stop_reason=stop_reason or _find_exit_reason(exit_code, request.worker.name, docker=docker),
    )


def _start_stream_threads(
    process: subprocess.Popen[bytes],
    user_message: bytes,
    *,
    stdout: _StreamCapture,
    stderr: _StreamCapture,
) -> list[threading.Thread]:
    assert process.stdin is not None and process.stdout is not None and process.stderr is not None
    stdin = process.stdin
    stdout_stream = cast(io.BufferedIOBase, process.stdout)
    stderr_stream = cast(io.BufferedIOBase, process.stderr)
    targets: list[Callable[[], None]] = [
        lambda: _save_user_message(stdin, user_message),
        lambda: stdout.save_from(stdout_stream),
        lambda: stderr.save_from(stderr_stream),
    ]
    threads = [threading.Thread(target=target, daemon=True) for target in targets]
    for thread in threads:
        thread.start()
    return threads


def _save_user_message(stdin: IO[bytes], user_message: bytes) -> None:
    with contextlib.suppress(OSError, ValueError):
        stdin.write(user_message)
        stdin.close()


def _watch_worker(
    request: ContainerRequest,
    process: subprocess.Popen[bytes],
    *,
    stdout: _StreamCapture,
    paths: SessionPaths,
    docker: DockerClient,
) -> StopReason | None:
    deadline = time.monotonic() + request.deadline_seconds
    next_folder_check = time.monotonic()
    while process.poll() is None:
        is_folder_check_due = time.monotonic() >= next_folder_check
        if is_folder_check_due:
            next_folder_check = time.monotonic() + FOLDER_CHECK_SECONDS
        stop_reason = _find_stop_reason(
            request, stdout, paths, deadline=deadline, is_folder_check_due=is_folder_check_due
        )
        if stop_reason is not None:
            _kill_worker(request.worker.name, process, docker=docker)
            return stop_reason
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(WATCH_INTERVAL_SECONDS)
    return StopReason.OUTPUT_LIMIT if stdout.is_over_cap else None


def _find_stop_reason(
    request: ContainerRequest,
    stdout: _StreamCapture,
    paths: SessionPaths,
    *,
    deadline: float,
    is_folder_check_due: bool,
) -> StopReason | None:
    if time.monotonic() >= deadline:
        return StopReason.DEADLINE
    if stdout.is_over_cap:
        return StopReason.OUTPUT_LIMIT
    if is_folder_check_due:
        return _find_folder_overflow(paths, request.caps)
    return None


def _find_final_overflow(
    stdout: _StreamCapture, paths: SessionPaths, caps: OutputCaps
) -> StopReason | None:
    if stdout.is_over_cap:
        return StopReason.OUTPUT_LIMIT
    return _find_folder_overflow(paths, caps)


def _find_folder_overflow(paths: SessionPaths, caps: OutputCaps) -> StopReason | None:
    for folder, cap in (
        (paths.workspace, caps.workspace_bytes),
        (paths.records, caps.records_bytes),
    ):
        if calculate_folder_bytes(folder, max_entries=caps.folder_entries) > cap:
            return StopReason.OUTPUT_LIMIT
    return None


def calculate_folder_bytes(folder: Path, *, max_entries: int) -> int:
    """Total size without following links; a tree over `max_entries` counts as endless."""
    total = 0
    for count, size in enumerate(_read_entry_sizes(folder, max_entries=max_entries), start=1):
        if count > max_entries:
            return 2**63
        total += size
    return total


def _read_entry_sizes(folder: Path, *, max_entries: int) -> Iterator[int]:
    pending = [folder]
    while pending:
        for entry in _list_entries(pending.pop(), max_entries=max_entries):
            yield _find_entry_bytes(entry, pending)


def _list_entries(folder: Path, *, max_entries: int) -> list[os.DirEntry[str]]:
    """One more entry than the cap is enough to tell the tree is too big."""
    try:
        with os.scandir(folder) as scanned:
            return list(itertools.islice(scanned, max_entries + 1))
    except OSError:
        return []


def _find_entry_bytes(entry: os.DirEntry[str], pending: list[Path]) -> int:
    """A vanished entry counts as empty; it must not hide the rest of its folder."""
    try:
        size = entry.stat(follow_symlinks=False).st_size
        if entry.is_dir(follow_symlinks=False):
            pending.append(Path(entry.path))
    except OSError:
        return 0
    return size


def _kill_worker(name: str, process: subprocess.Popen[bytes], *, docker: DockerClient) -> None:
    with contextlib.suppress(DockerError):
        docker.post_command(["kill", name], timeout=SECONDS_TO_STOP)
    _stop_process(process)


def _is_worker_stopped(name: str, docker: DockerClient) -> bool:
    """A removal failed: only a container Docker reports as gone or not running is stopped."""
    try:
        call = docker.post_command(
            ["inspect", "--format", "{{.State.Running}}", name], timeout=SECONDS_TO_STOP
        )
    except DockerError as error:
        return "no such" in str(error).lower()
    return call.stdout.strip() == "false"


def _stop_process(process: subprocess.Popen[bytes]) -> None:
    try:
        process.wait(SECONDS_TO_STOP)
    except subprocess.TimeoutExpired:
        process.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(SECONDS_TO_STOP)


def _find_exit_reason(exit_code: int, name: str, *, docker: DockerClient) -> StopReason | None:
    if exit_code == TIMEOUT_EXIT_CODE:
        return StopReason.DEADLINE
    if exit_code != KILLED_EXIT_CODE:
        return None
    try:
        state = docker.post_command(["inspect", "--format", "{{.State.OOMKilled}}", name])
    except DockerError:
        return None
    return StopReason.MEMORY if state.stdout.strip() == "true" else None


def _remove_objects(created: list[list[str]], *, docker: DockerClient) -> tuple[str, ...]:
    """Each removal runs whatever the others did; a failure is reported, never raised."""
    failures: list[str] = []
    for removal in sorted(created, key=lambda removal: removal[0] != "rm"):
        try:
            docker.post_command(removal, timeout=CLEANUP_SECONDS)
        except DockerError as error:
            failures.append(str(error))
    created.clear()
    return tuple(failures)
