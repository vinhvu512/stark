import fcntl
import os
import subprocess
import unicodedata
from pathlib import Path

import pytest

from arf.control.repo import git as git_module
from arf.control.repo.git import GitError, GitRepo

# Above any fd /bin/sh opens for itself, so the check cannot pass by accident.
HIGH_FD = 100


def build_repo(path: Path) -> GitRepo:
    path.mkdir(parents=True, exist_ok=True)
    git = GitRepo(path)
    git.init_repo()
    return git


def build_fake_git(folder: Path, script: str) -> Path:
    fake_git = folder / "fake-git"
    fake_git.write_text(f"#!/bin/sh\n{script}\n")
    fake_git.chmod(0o755)
    return fake_git


def save_files(git: GitRepo, contents_by_path: dict[str, bytes]) -> str:
    for repo_path, content in contents_by_path.items():
        file_path = git.work_tree / repo_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_bytes(content)
    git.stage_paths(tuple(contents_by_path))
    return git.save_commit("test")


def test_folder_without_git_never_uses_an_enclosing_repo(tmp_path: Path) -> None:
    outer = build_repo(tmp_path / "outer")
    save_files(outer, {"a.txt": b"a"})
    inner = GitRepo(tmp_path / "outer" / "inner")
    (tmp_path / "outer" / "inner").mkdir()
    with pytest.raises(GitError):
        inner.read_head()


def test_user_config_hooks_ignore_and_attribute_files_never_apply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    hooks = home / "hooks"
    hooks.mkdir(parents=True)
    marker = tmp_path / "hook-ran"
    hook = hooks / "pre-commit"
    hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
    hook.chmod(0o755)
    (home / ".gitconfig").write_text(f"[core]\n\thooksPath = {hooks}\n[commit]\n\tgpgsign = true\n")
    (home / ".config" / "git").mkdir(parents=True)
    (home / ".config" / "git" / "ignore").write_text("*.raw\n")
    (home / ".config" / "git" / "attributes").write_text("* text eol=crlf\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    git = build_repo(tmp_path / "repo")
    head = save_files(git, {"a.raw": b"x\ny\n"})
    assert git.read_file_at(head, "a.raw") == b"x\ny\n"
    assert not marker.exists()


def test_inherited_git_variables_never_apply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    foreign_index = tmp_path / "foreign-index"
    monkeypatch.setenv("GIT_INDEX_FILE", str(foreign_index))
    monkeypatch.setenv("GIT_OBJECT_DIRECTORY", str(tmp_path / "foreign-objects"))
    git = build_repo(tmp_path / "repo")
    head = save_files(git, {"y.txt": b"y"})
    assert git.read_tracked_paths(head) == {"y.txt"}
    assert not foreign_index.exists()


def test_a_path_with_glob_characters_stages_only_itself(tmp_path: Path) -> None:
    git = build_repo(tmp_path / "repo")
    (git.work_tree / "paper").mkdir()
    (git.work_tree / "paper" / "b.tex").write_bytes(b"b")
    head = save_files(git, {"paper/*.tex": b"star", ":(glob)x": b"magic"})
    assert git.read_tracked_paths(head) == {"paper/*.tex", ":(glob)x"}


def test_in_tree_attributes_never_change_stored_or_restored_bytes(tmp_path: Path) -> None:
    git = build_repo(tmp_path / "repo")
    head = save_files(git, {".gitattributes": b"* text eol=crlf\n", "a.txt": b"a\r\nb\n"})
    assert git.read_file_at(head, "a.txt") == b"a\r\nb\n"
    (git.work_tree / "a.txt").unlink()
    git.reset_to_head()
    assert (git.work_tree / "a.txt").read_bytes() == b"a\r\nb\n"


def test_reading_a_missing_file_returns_none(tmp_path: Path) -> None:
    git = build_repo(tmp_path / "repo")
    head = save_files(git, {"a.txt": b"a"})
    assert git.read_file_at(head, "b.txt") is None
    assert git.read_file_at(head, "a.txt") == b"a"


def test_reset_discards_and_lists_every_change(tmp_path: Path) -> None:
    git = build_repo(tmp_path / "repo")
    save_files(git, {"a.txt": b"a"})
    (git.work_tree / "a.txt").write_bytes(b"changed")
    (git.work_tree / "new" / "b.txt").parent.mkdir()
    (git.work_tree / "new" / "b.txt").write_bytes(b"b")
    assert set(git.reset_to_head()) == {"a.txt", "new/b.txt"}
    assert (git.work_tree / "a.txt").read_bytes() == b"a"
    assert not (git.work_tree / "new").exists()
    assert git.read_dirty_paths() == ()


def test_a_truncated_index_is_rebuilt_from_head(tmp_path: Path) -> None:
    git = build_repo(tmp_path / "repo")
    save_files(git, {"a.txt": b"a"})
    (git.git_dir / "index").write_bytes(b"")
    with pytest.raises(GitError):
        git.read_dirty_paths()
    git.rebuild_index()
    assert git.read_dirty_paths() == ()


def test_the_lock_fd_reaches_every_git_child(tmp_path: Path) -> None:
    opened_fd = os.open(tmp_path / "writer.lock", os.O_RDWR | os.O_CREAT)
    lock_fd = fcntl.fcntl(opened_fd, fcntl.F_DUPFD, HIGH_FD)
    fake_git = build_fake_git(tmp_path, f"[ -e /dev/fd/{lock_fd} ] && echo 'git version 2.51.0'")
    try:
        git = GitRepo(tmp_path, lock_fd=lock_fd, executable=str(fake_git))
        assert git.read_git_version() == (2, 51)
        with pytest.raises(GitError):
            GitRepo(tmp_path, executable=str(fake_git)).read_git_version()
    finally:
        os.close(lock_fd)
        os.close(opened_fd)


def test_an_old_git_is_refused(tmp_path: Path) -> None:
    fake_git = build_fake_git(tmp_path, "echo 'git version 2.30.1'")
    with pytest.raises(GitError, match="older"):
        GitRepo(tmp_path, executable=str(fake_git)).assert_git_version()


def test_git_errors_are_one_printable_line(tmp_path: Path) -> None:
    git = build_repo(tmp_path / "repo")
    with pytest.raises(GitError) as raised:
        git.read_head()
    assert raised.value.exit_code != 0
    assert str(raised.value).isprintable()


def test_init_copies_no_hook_samples(tmp_path: Path) -> None:
    git = build_repo(tmp_path / "repo")
    assert not (git.git_dir / "hooks").exists()
    branch = subprocess.run(
        ["git", "--git-dir", str(git.git_dir), "symbolic-ref", "HEAD"],
        capture_output=True,
        check=True,
    )
    assert branch.stdout.strip() == b"refs/heads/main"


def test_files_hidden_by_an_in_tree_ignore_rule_are_reported_and_removed(tmp_path: Path) -> None:
    git = build_repo(tmp_path / "repo")
    save_files(git, {"a.txt": b"a"})
    (git.work_tree / ".gitignore").write_bytes(b"*\n")
    (git.work_tree / "junk.txt").write_bytes(b"junk")
    assert set(git.reset_to_head()) == {".gitignore", "junk.txt"}
    assert not (git.work_tree / "junk.txt").exists()
    assert git.read_dirty_paths() == ()


def test_file_names_that_look_like_batch_answers_read_correctly(tmp_path: Path) -> None:
    git = build_repo(tmp_path / "repo")
    head = save_files(git, {"a b.txt": b"spaced", "x blob 3": b"odd"})
    assert git.read_file_at(head, "a b.txt") == b"spaced"
    assert git.read_file_at(head, "x blob 3") == b"odd"
    assert git.read_file_at(head, "x blob") is None
    assert git.read_file_at(head, "missing 12") is None


def test_a_path_with_a_newline_is_refused_before_git_sees_it(tmp_path: Path) -> None:
    git = build_repo(tmp_path / "repo")
    head = save_files(git, {"a.txt": b"a"})
    with pytest.raises(ValueError, match="newline"):
        git.read_file_at(head, "a.txt\nHEAD:a.txt")


def test_a_path_not_in_nfc_is_never_staged(tmp_path: Path) -> None:
    git = build_repo(tmp_path / "repo")
    decomposed = unicodedata.normalize("NFD", "café.md")
    (git.work_tree / decomposed).write_bytes(b"c")
    with pytest.raises(ValueError, match="NFC"):
        git.stage_paths((decomposed,))


def test_git_calls_after_release_raise(tmp_path: Path) -> None:
    git = build_repo(tmp_path / "repo")
    git.release_lock()
    with pytest.raises(RuntimeError, match="closed"):
        git.read_dirty_paths()


def test_a_hung_git_times_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(git_module, "GIT_TIMEOUT_SECONDS", 0.2)
    fake_git = build_fake_git(tmp_path, "exec sleep 5")
    with pytest.raises(GitError, match="timed out"):
        GitRepo(tmp_path, executable=str(fake_git)).read_head()


def test_a_version_answer_without_a_number_is_refused(tmp_path: Path) -> None:
    fake_git = build_fake_git(tmp_path, "echo 'not git'")
    with pytest.raises(GitError, match="no version number"):
        GitRepo(tmp_path, executable=str(fake_git)).assert_git_version()


def test_a_name_that_is_not_utf8_is_reported_and_removed(tmp_path: Path) -> None:
    git = build_repo(tmp_path / "repo")
    save_files(git, {"a.txt": b"a"})
    raw_name = os.fsencode(git.work_tree) + b"/bad\xff.txt"
    try:
        os.close(os.open(raw_name, os.O_WRONLY | os.O_CREAT))
    except OSError:
        pytest.skip("this file system refuses names that are not UTF-8 (APFS does)")
    assert git.reset_to_head() == ("bad\udcff.txt",)
    assert not os.path.exists(raw_name)
