import hashlib
import os
from pathlib import Path

import pytest

from arf.workers.harness.claude_code.container import workspace_files
from arf.workers.harness.claude_code.container.workspace_files import (
    CollectedFile,
    UnsafeWorkspace,
    read_workspace_files,
)


def calculate_sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def save_workspace_file(workspace: Path, relative_path: str, content: bytes) -> None:
    path = workspace / "files" / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def save_unsafe_entry(kind: str, workspace: Path, outside: Path) -> None:
    files = workspace / "files"
    files.mkdir(exist_ok=True)
    if kind == "symlink-file":
        os.symlink(outside / "secret.txt", files / "link.txt")
    elif kind == "symlink-folder":
        os.symlink(outside, files / "linked")
    elif kind == "fifo":
        os.mkfifo(files / "pipe")
    elif kind == "hard-link":
        os.link(outside / "secret.txt", files / "alias.txt")
    else:
        raise ValueError(kind)


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    folder = tmp_path / "workspace"
    folder.mkdir()
    return folder


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    folder = tmp_path / "outside"
    folder.mkdir()
    (folder / "secret.txt").write_text("not the worker's")
    return folder


def test_workspace_without_a_files_folder_has_no_files(workspace: Path):
    assert read_workspace_files(workspace) == []


def test_nested_files_come_back_sorted_with_their_hashes_and_workspace_paths(workspace: Path):
    save_workspace_file(workspace, "b.txt", b"beta")
    save_workspace_file(workspace, "dir/sub/c.md", b"gamma")
    save_workspace_file(workspace, "dir/a.json", b"alpha")
    assert read_workspace_files(workspace) == [
        CollectedFile("b.txt", "files/b.txt", calculate_sha256(b"beta")),
        CollectedFile("dir/a.json", "files/dir/a.json", calculate_sha256(b"alpha")),
        CollectedFile("dir/sub/c.md", "files/dir/sub/c.md", calculate_sha256(b"gamma")),
    ]


@pytest.mark.parametrize("kind", ["symlink-file", "symlink-folder", "fifo", "hard-link"])
def test_entry_that_is_not_a_plain_file_or_folder_is_refused(
    workspace: Path, outside: Path, kind: str
):
    save_unsafe_entry(kind, workspace, outside)
    with pytest.raises(UnsafeWorkspace):
        read_workspace_files(workspace)


def test_files_folder_that_is_a_symlink_is_refused(workspace: Path, outside: Path):
    os.symlink(outside, workspace / "files")
    with pytest.raises(UnsafeWorkspace, match="not a folder"):
        read_workspace_files(workspace)


def test_files_entry_that_is_a_regular_file_is_refused(workspace: Path):
    (workspace / "files").write_text("not a folder")
    with pytest.raises(UnsafeWorkspace, match="not a folder"):
        read_workspace_files(workspace)


@pytest.mark.parametrize(
    "relative_path",
    [
        "back\\slash.txt",
        "control\x01char.txt",
        "line\nbreak.txt",
        "delete\x7f.txt",
        ".git",
        ".git/config",
        ".GIT/config",
    ],
)
def test_name_the_repo_does_not_accept_is_refused(workspace: Path, relative_path: str):
    save_workspace_file(workspace, relative_path, b"x")
    with pytest.raises(UnsafeWorkspace, match="not a path the repo accepts"):
        read_workspace_files(workspace)


def test_more_files_than_the_limit_are_refused(workspace: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(workspace_files, "MAX_FILES", 3)
    for name in ("a.txt", "b.txt", "c.txt", "d.txt"):
        save_workspace_file(workspace, name, b"x")
    with pytest.raises(UnsafeWorkspace, match="more than 3 files"):
        read_workspace_files(workspace)


def test_exactly_the_file_limit_is_accepted(workspace: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(workspace_files, "MAX_FILES", 3)
    for name in ("a.txt", "b.txt", "c.txt"):
        save_workspace_file(workspace, name, b"x")
    assert len(read_workspace_files(workspace)) == 3


def test_files_over_the_total_byte_limit_are_refused(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(workspace_files, "MAX_TOTAL_BYTES", 10)
    save_workspace_file(workspace, "a.txt", b"12345")
    save_workspace_file(workspace, "b.txt", b"123456")
    with pytest.raises(UnsafeWorkspace, match="over 10 bytes"):
        read_workspace_files(workspace)


def test_files_totalling_exactly_the_byte_limit_are_accepted(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(workspace_files, "MAX_TOTAL_BYTES", 10)
    save_workspace_file(workspace, "a.txt", b"12345")
    save_workspace_file(workspace, "b.txt", b"67890")
    assert len(read_workspace_files(workspace)) == 2
