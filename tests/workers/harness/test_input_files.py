import os
from pathlib import Path

import pytest

from arf.schemas.tasks.task import TaskType
from arf.workers.harness.input_files import (
    MAX_INPUT_BYTES,
    UnreadableInput,
    read_input_files,
    read_skill,
)


def test_named_files_are_read(campaign_repo: Path) -> None:
    texts = read_input_files(campaign_repo, ["archive/idea-01.json"])
    assert texts == {"archive/idea-01.json": '{"delta": "learned budget"}'}


def test_repo_may_be_reached_through_a_symlink(campaign_repo: Path, tmp_path: Path) -> None:
    link = tmp_path / "link"
    link.symlink_to(campaign_repo)
    assert read_input_files(link, ["archive/idea-01.json"])


@pytest.mark.parametrize("target", ["archive/secret.json", "../outside.txt"])
def test_symlink_to_another_file_is_refused(campaign_repo: Path, target: str) -> None:
    (campaign_repo.parent / "outside.txt").write_text("outside")
    (campaign_repo / "link.json").symlink_to(campaign_repo / target)
    with pytest.raises(UnreadableInput, match="link.json"):
        read_input_files(campaign_repo, ["link.json"])


def test_symlinked_folder_is_refused(campaign_repo: Path) -> None:
    (campaign_repo / "alias").symlink_to(campaign_repo / "archive")
    with pytest.raises(UnreadableInput, match="alias"):
        read_input_files(campaign_repo, ["alias/secret.json"])


@pytest.mark.parametrize("name", ["missing.json", "archive"])
def test_missing_file_and_folder_are_refused(campaign_repo: Path, name: str) -> None:
    with pytest.raises(UnreadableInput, match=name):
        read_input_files(campaign_repo, [name])


def test_pipe_is_refused_without_waiting_for_it(campaign_repo: Path) -> None:
    os.mkfifo(campaign_repo / "pipe")
    with pytest.raises(UnreadableInput, match="pipe"):
        read_input_files(campaign_repo, ["pipe"])


def test_symlink_loop_is_refused(campaign_repo: Path) -> None:
    (campaign_repo / "loop").symlink_to(campaign_repo / "loop")
    with pytest.raises(UnreadableInput, match="loop"):
        read_input_files(campaign_repo, ["loop/file.json"])


def test_repo_that_is_a_symlink_loop_is_refused(tmp_path: Path) -> None:
    (tmp_path / "loop").symlink_to(tmp_path / "loop")
    with pytest.raises(UnreadableInput, match="file.json"):
        read_input_files(tmp_path / "loop", ["file.json"])


def test_file_name_the_disk_cannot_hold_is_refused(campaign_repo: Path) -> None:
    with pytest.raises(UnreadableInput):
        read_input_files(campaign_repo, ["a" * 1000])


def test_file_that_is_not_text_is_refused(campaign_repo: Path) -> None:
    (campaign_repo / "paper.pdf").write_bytes(b"%PDF-1.7 \xff\xfe")
    with pytest.raises(UnreadableInput, match="not UTF-8"):
        read_input_files(campaign_repo, ["paper.pdf"])


@pytest.mark.skipif(os.geteuid() == 0, reason="root can open every file")
def test_file_that_cannot_be_opened_is_refused(campaign_repo: Path) -> None:
    locked_path = campaign_repo / "locked.json"
    locked_path.write_text("x")
    locked_path.chmod(0)
    with pytest.raises(UnreadableInput, match="locked.json"):
        read_input_files(campaign_repo, ["locked.json"])


def test_all_files_together_are_bounded(campaign_repo: Path) -> None:
    (campaign_repo / "a.txt").write_text("a" * (MAX_INPUT_BYTES - 1))
    (campaign_repo / "b.txt").write_text("b")
    (campaign_repo / "c.txt").write_text("c")
    assert len(read_input_files(campaign_repo, ["a.txt", "b.txt"])) == 2
    with pytest.raises(UnreadableInput, match="over"):
        read_input_files(campaign_repo, ["a.txt", "b.txt", "c.txt"])


def test_skill_folder_uses_the_kebab_case_name(skills_folder: Path) -> None:
    assert read_skill(skills_folder, TaskType.KILL_REVIEW) == "skill text of kill-review"


def test_missing_skill_is_refused(skills_folder: Path) -> None:
    with pytest.raises(UnreadableInput, match="holdout-review/SKILL.md"):
        read_skill(skills_folder, TaskType.HOLDOUT_REVIEW)
