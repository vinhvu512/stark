import os
import time
from pathlib import Path

import pytest

from arf.control.repo import contained_files as contained_files_module
from arf.control.repo.contained_files import UnsafeFileError, read_contained_file


def test_a_regular_file_is_read_whole(tmp_path: Path) -> None:
    (tmp_path / "a" / "b").mkdir(parents=True)
    (tmp_path / "a" / "b" / "c.txt").write_bytes(b"content")
    assert read_contained_file(tmp_path, "a/b/c.txt", max_bytes=100) == b"content"


def test_a_file_over_the_cap_returns_one_byte_more(tmp_path: Path) -> None:
    (tmp_path / "big.bin").write_bytes(b"x" * 50)
    assert read_contained_file(tmp_path, "big.bin", max_bytes=10) == b"x" * 11


def test_a_linked_file_is_refused(tmp_path: Path) -> None:
    (tmp_path / "secret.txt").write_bytes(b"host file")
    (tmp_path / "workspace").mkdir()
    (tmp_path / "workspace" / "a.txt").symlink_to(tmp_path / "secret.txt")
    with pytest.raises(UnsafeFileError):
        read_contained_file(tmp_path / "workspace", "a.txt", max_bytes=100)


def test_a_linked_folder_in_the_middle_is_refused(tmp_path: Path) -> None:
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "a.txt").write_bytes(b"host file")
    (tmp_path / "workspace").mkdir()
    (tmp_path / "workspace" / "files").symlink_to(tmp_path / "outside")
    with pytest.raises(UnsafeFileError):
        read_contained_file(tmp_path / "workspace", "files/a.txt", max_bytes=100)


def test_a_linked_top_folder_is_refused(tmp_path: Path) -> None:
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "a.txt").write_bytes(b"host file")
    (tmp_path / "workspace").symlink_to(tmp_path / "outside")
    with pytest.raises(UnsafeFileError):
        read_contained_file(tmp_path / "workspace", "a.txt", max_bytes=100)


def test_a_pipe_is_refused_at_once(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "pipe")
    started = time.monotonic()
    with pytest.raises(UnsafeFileError, match="not a regular file"):
        read_contained_file(tmp_path, "pipe", max_bytes=100)
    assert time.monotonic() - started < 1


def test_a_missing_file_is_refused(tmp_path: Path) -> None:
    with pytest.raises(UnsafeFileError):
        read_contained_file(tmp_path, "missing/a.txt", max_bytes=100)


@pytest.mark.parametrize("relative_path", ["../secret.txt", "a/../../secret.txt", "./a.txt"])
def test_dot_parts_are_refused_before_any_open(tmp_path: Path, relative_path: str) -> None:
    (tmp_path / "secret.txt").write_bytes(b"host file")
    (tmp_path / "workspace" / "a").mkdir(parents=True)
    with pytest.raises(UnsafeFileError, match="not a plain relative path"):
        read_contained_file(tmp_path / "workspace", relative_path, max_bytes=100)


def test_a_read_error_is_an_unsafe_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_read(file_fd: int, limit: int) -> bytes:
        raise OSError(5, "Input/output error")

    (tmp_path / "a.txt").write_bytes(b"content")
    monkeypatch.setattr(contained_files_module, "_read_up_to", fail_read)
    with pytest.raises(UnsafeFileError, match="a.txt: Input/output error"):
        read_contained_file(tmp_path, "a.txt", max_bytes=100)


def test_a_missing_folder_is_reported_without_its_host_path(tmp_path: Path) -> None:
    with pytest.raises(UnsafeFileError) as refusal:
        read_contained_file(tmp_path / "gone", "a.txt", max_bytes=100)
    assert str(tmp_path) not in str(refusal.value)
