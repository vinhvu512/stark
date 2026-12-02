import io
import os
import subprocess
import threading
from pathlib import Path

import pytest

from arf.workers.harness.claude_code.container import session
from arf.workers.harness.claude_code.container.docker_client import DockerClient
from arf.workers.harness.claude_code.container.session import (
    ContainerNotStarted,
    ContainerRequest,
    OutputCaps,
    SessionPaths,
    StopReason,
    _find_expired_names,  # pyright: ignore[reportPrivateUsage]
    _StreamCapture,  # pyright: ignore[reportPrivateUsage]
    calculate_folder_bytes,
    post_container_session,
)
from arf.workers.sandbox.container import ContainerSpec, Mount

from .conftest import FakeDocker

NETWORK = "arf-session-net"
WORKER = "arf-worker-7"
PROXY = "arf-egress-proxy"
UNBOUNDED = 2**63


def save_session_paths(folder: Path) -> SessionPaths:
    paths = SessionPaths(
        transcript=folder / "transcript.jsonl",
        egress=folder / "egress.jsonl",
        workspace=folder / "workspace",
        records=folder / "records",
    )
    folder.mkdir()
    paths.workspace.mkdir()
    paths.records.mkdir()
    return paths


def build_request(
    paths: SessionPaths,
    *,
    caps: OutputCaps | None = None,
    deadline_seconds: float = 30.0,
) -> ContainerRequest:
    mounts = (
        Mount(paths.workspace, "/workspace", False),
        Mount(paths.records, "/records", False),
    )
    worker = ContainerSpec(
        image="arf-worker:test",
        name=WORKER,
        labels={"owner": "test"},
        user=(501, 20),
        network=NETWORK,
        command=("worker",),
        mounts=mounts,
    )
    proxy = ContainerSpec(
        image="arf-egress:test",
        name=PROXY,
        labels={"owner": "test"},
        user=(501, 20),
        network=NETWORK,
        command=("egress",),
    )
    return ContainerRequest(
        worker=worker,
        proxy=proxy,
        network_name=NETWORK,
        network_labels={"owner": "test"},
        user_message=b"start the task",
        deadline_seconds=deadline_seconds,
        passed_values={},
        caps=OutputCaps() if caps is None else caps,
    )


def build_docker_client(fake_docker: FakeDocker) -> DockerClient:
    return DockerClient(
        executable=str(fake_docker.executable), environment={"PATH": os.environ["PATH"]}
    )


def assert_every_created_object_removed(fake_docker: FakeDocker) -> None:
    created_containers = fake_docker.find_created_names()
    assert created_containers
    removed_containers = {argv[-1] for argv in fake_docker.find_commands("rm")}
    assert removed_containers == created_containers
    network_commands = fake_docker.find_commands("network")
    created_networks = {argv[-1] for argv in network_commands if argv[1] == "create"}
    removed_networks = {argv[2] for argv in network_commands if argv[1] == "rm"}
    assert created_networks == {NETWORK}
    assert removed_networks == created_networks


@pytest.fixture
def session_paths(tmp_path: Path) -> SessionPaths:
    return save_session_paths(tmp_path / "session")


def test_finished_worker_yields_its_transcript_and_leaves_nothing_behind(
    fake_docker: FakeDocker, session_paths: SessionPaths
):
    fake_docker.save_scenario(lines=['{"type":"result"}', "second line"], exit_code=0)
    outcome = post_container_session(
        build_request(session_paths),
        docker=build_docker_client(fake_docker),
        paths=session_paths,
    )
    assert outcome.transcript_lines == ['{"type":"result"}', "second line", ""]
    assert session_paths.transcript.read_text() == '{"type":"result"}\nsecond line\n'
    assert (outcome.exit_code, outcome.stop_reason, outcome.cleanup_failures) == (0, None, ())
    assert (fake_docker.state / "stdin.txt").read_bytes() == b"start the task"
    assert_every_created_object_removed(fake_docker)


def test_transcript_over_its_cap_stops_the_worker_with_output_limit(
    fake_docker: FakeDocker, session_paths: SessionPaths
):
    fake_docker.save_scenario(lines=["x" * 50], sleep=10)
    request = build_request(session_paths, caps=OutputCaps(transcript_bytes=10))
    outcome = post_container_session(
        request, docker=build_docker_client(fake_docker), paths=session_paths
    )
    assert outcome.stop_reason is StopReason.OUTPUT_LIMIT
    assert session_paths.transcript.read_bytes() == b"x" * 10
    assert_every_created_object_removed(fake_docker)


def test_workspace_over_its_cap_stops_the_worker_with_output_limit(
    fake_docker: FakeDocker, session_paths: SessionPaths, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(session, "FOLDER_CHECK_SECONDS", 0.05)
    fake_docker.save_scenario(files={"out.txt": "y" * 100}, sleep=10)
    request = build_request(session_paths, caps=OutputCaps(workspace_bytes=10))
    outcome = post_container_session(
        request, docker=build_docker_client(fake_docker), paths=session_paths
    )
    assert outcome.stop_reason is StopReason.OUTPUT_LIMIT
    assert_every_created_object_removed(fake_docker)


def test_workspace_overflow_between_checks_is_caught_after_the_worker_exits(
    fake_docker: FakeDocker, session_paths: SessionPaths, monkeypatch: pytest.MonkeyPatch
):
    def wait_without_checks(request: object, process: subprocess.Popen[bytes], **_: object) -> None:
        process.wait()

    monkeypatch.setattr(session, "_watch_worker", wait_without_checks)
    fake_docker.save_scenario(files={"out.txt": "y" * 100})
    request = build_request(session_paths, caps=OutputCaps(workspace_bytes=10))
    outcome = post_container_session(
        request, docker=build_docker_client(fake_docker), paths=session_paths
    )
    assert outcome.stop_reason is StopReason.OUTPUT_LIMIT


def test_worker_past_its_deadline_is_stopped_with_deadline(
    fake_docker: FakeDocker, session_paths: SessionPaths
):
    fake_docker.save_scenario(lines=[], sleep=10)
    outcome = post_container_session(
        build_request(session_paths, deadline_seconds=0.5),
        docker=build_docker_client(fake_docker),
        paths=session_paths,
    )
    assert outcome.stop_reason is StopReason.DEADLINE
    assert_every_created_object_removed(fake_docker)


def test_proxy_that_never_listens_raises_not_started_and_removes_its_objects(
    fake_docker: FakeDocker, session_paths: SessionPaths, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(session, "PROXY_READY_SECONDS", 0.5)
    fake_docker.save_flag("proxy_silent")
    with pytest.raises(ContainerNotStarted, match="never started"):
        post_container_session(
            build_request(session_paths),
            docker=build_docker_client(fake_docker),
            paths=session_paths,
        )
    assert fake_docker.find_created_names() == {PROXY}
    assert_every_created_object_removed(fake_docker)


def test_worker_that_cannot_be_created_raises_not_started_and_removes_the_proxy(
    fake_docker: FakeDocker, session_paths: SessionPaths
):
    fake_docker.save_flag("fail_create_7")
    with pytest.raises(ContainerNotStarted, match="create failed"):
        post_container_session(
            build_request(session_paths),
            docker=build_docker_client(fake_docker),
            paths=session_paths,
        )
    assert fake_docker.find_created_names() == {PROXY}
    assert_every_created_object_removed(fake_docker)


def test_failed_removal_is_reported_in_the_outcome_not_raised(
    fake_docker: FakeDocker, session_paths: SessionPaths
):
    fake_docker.save_scenario(lines=["done"], exit_code=0)
    fake_docker.save_flag("fail_rm")
    outcome = post_container_session(
        build_request(session_paths),
        docker=build_docker_client(fake_docker),
        paths=session_paths,
    )
    assert outcome.cleanup_failures
    assert all(failure.startswith("docker rm:") for failure in outcome.cleanup_failures)


def test_folder_bytes_count_files_and_do_not_follow_links(tmp_path: Path):
    folder = tmp_path / "folder"
    (folder / "nested").mkdir(parents=True)
    (folder / "a.bin").write_bytes(b"x" * 1000)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "big.bin").write_bytes(b"y" * 1_000_000)
    os.symlink(outside / "big.bin", folder / "nested" / "link.bin")
    total = calculate_folder_bytes(folder, max_entries=100)
    assert 1000 <= total < 1_000_000


class VanishedEntry:
    path = "/gone"

    def stat(self, *, follow_symlinks: bool = True) -> os.stat_result:
        raise FileNotFoundError("gone")

    def is_dir(self, *, follow_symlinks: bool = True) -> bool:
        raise FileNotFoundError("gone")


def test_vanished_entry_does_not_hide_the_rest_of_its_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "big.bin").write_bytes(b"x" * 50_000)
    real_scandir = os.scandir

    class ScanWithVanishedFirst:
        def __init__(self, path: Path) -> None:
            self.scanned = real_scandir(path)

        def __enter__(self) -> list[object]:
            return [VanishedEntry(), *self.scanned]

        def __exit__(self, *_: object) -> None:
            self.scanned.close()

    monkeypatch.setattr(os, "scandir", ScanWithVanishedFirst)
    assert calculate_folder_bytes(folder, max_entries=100) == 50_000


def test_egress_log_stops_growing_at_its_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(session, "MAX_EGRESS_LOG_BYTES", 100)
    lines = [b'{"event": "ready"}\n', *[b'{"event": "refused", "host": "x"}\n'] * 50]
    proxy = subprocess.Popen(
        ["cat"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    )
    assert proxy.stdin is not None
    proxy.stdin.write(b"".join(lines))
    proxy.stdin.close()
    is_ready = threading.Event()
    egress_path = tmp_path / "egress.jsonl"
    session._save_proxy_log(proxy, egress_path, is_ready)  # pyright: ignore[reportPrivateUsage]
    proxy.wait()
    assert is_ready.is_set()
    assert 0 < egress_path.stat().st_size <= 100


def test_symlinked_folder_is_not_walked_when_counting_entries(tmp_path: Path):
    folder = tmp_path / "folder"
    folder.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    for index in range(5):
        (outside / f"{index}.txt").write_text("x")
    os.symlink(outside, folder / "linked")
    assert calculate_folder_bytes(folder, max_entries=3) < UNBOUNDED


def test_folder_with_more_entries_than_allowed_counts_as_unbounded(tmp_path: Path):
    folder = tmp_path / "folder"
    folder.mkdir()
    for index in range(4):
        (folder / f"{index}.txt").write_text("x")
    assert calculate_folder_bytes(folder, max_entries=3) == UNBOUNDED
    assert calculate_folder_bytes(folder, max_entries=4) < UNBOUNDED


def test_missing_folder_has_no_bytes(tmp_path: Path):
    assert calculate_folder_bytes(tmp_path / "absent", max_entries=5) == 0


def test_only_numeric_deadlines_already_past_are_expired():
    listing = "old\t100\nfuture\t2000\nnow\t1000\nmalformed\tsoon\nnegative\t-5\n\t50\nnone\t\n"
    assert _find_expired_names(listing, now=1000.0) == ["old"]


def test_capture_keeps_bytes_up_to_its_cap_and_flags_overflow():
    capture = _StreamCapture(5, target=None)
    capture.save_from(io.BytesIO(b"abcdefgh"))
    assert bytes(capture.content) == b"abcde"
    assert capture.is_over_cap


def test_capture_exactly_at_its_cap_is_not_overflow():
    capture = _StreamCapture(8, target=None)
    capture.save_from(io.BytesIO(b"abcdefgh"))
    assert bytes(capture.content) == b"abcdefgh"
    assert not capture.is_over_cap


def test_capture_writes_through_only_the_bytes_it_keeps():
    target = io.BytesIO()
    capture = _StreamCapture(5, target=target)
    capture.save_from(io.BytesIO(b"abc"))
    capture.save_from(io.BytesIO(b"defgh"))
    assert target.getvalue() == b"abcde"
    assert bytes(capture.content) == b"abcde"


def test_tail_capture_keeps_only_the_last_bytes():
    capture = _StreamCapture(4, target=None, should_keep_tail=True)
    capture.save_from(io.BytesIO(b"abcdefgh"))
    assert bytes(capture.content) == b"efgh"


def test_zero_byte_tail_capture_keeps_nothing():
    capture = _StreamCapture(0, target=None, should_keep_tail=True)
    capture.save_from(io.BytesIO(b"abc"))
    assert bytes(capture.content) == b""
