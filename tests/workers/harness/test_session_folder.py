import stat
from pathlib import Path

import pytest

from arf.workers.harness.session_folder import (
    SessionFolderError,
    create_session_folder,
    save_new_file,
)


def test_folder_is_created_for_this_user_alone(tmp_path: Path) -> None:
    folder = create_session_folder(tmp_path / "session")
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700


def test_existing_folder_is_refused(tmp_path: Path) -> None:
    (tmp_path / "session").mkdir()
    with pytest.raises(SessionFolderError):
        create_session_folder(tmp_path / "session")


def test_link_in_place_of_the_folder_is_refused(tmp_path: Path) -> None:
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "session").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(SessionFolderError):
        create_session_folder(tmp_path / "session")


def test_folder_without_a_parent_is_refused(tmp_path: Path) -> None:
    with pytest.raises(SessionFolderError):
        create_session_folder(tmp_path / "missing" / "session")


def test_new_file_is_private(tmp_path: Path) -> None:
    path = save_new_file(tmp_path, "transcript.jsonl", b"{}\n")
    assert path.read_bytes() == b"{}\n"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_existing_file_is_not_overwritten(tmp_path: Path) -> None:
    (tmp_path / "events.jsonl").write_text("first")
    with pytest.raises(SessionFolderError):
        save_new_file(tmp_path, "events.jsonl", b"second")
    assert (tmp_path / "events.jsonl").read_text() == "first"


def test_link_in_place_of_a_file_is_not_followed(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.write_text("keep")
    (tmp_path / "events.jsonl").symlink_to(target)
    with pytest.raises(SessionFolderError):
        save_new_file(tmp_path, "events.jsonl", b"overwrite")
    assert target.read_text() == "keep"
