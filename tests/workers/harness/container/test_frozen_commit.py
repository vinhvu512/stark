import hashlib
import os
import shutil
import stat
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from arf.workers.harness.container import frozen_commit
from arf.workers.harness.container.frozen_commit import (
    FrozenCommitError,
    FrozenCommitSetupError,
    save_frozen_tree,
)
from arf.workers.harness.input_files import UnreadableInput

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not on PATH")

AUTHOR_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
    "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
}
Entry = tuple[str, str, bytes]
CommitBuilder = Callable[[list[Entry]], str]


def _git(repo: Path, *arguments: str, input_bytes: bytes | None = None) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repo), "-c", "core.precomposeunicode=false", *arguments],
        input=input_bytes,
        capture_output=True,
        check=True,
        env={**os.environ, **AUTHOR_ENV},
    )
    return completed.stdout.decode().strip()


@pytest.fixture
def campaign_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "campaign"
    repo.mkdir()
    _git(repo, "init", "-q")
    return repo


@pytest.fixture
def build_commit(campaign_repo: Path) -> CommitBuilder:
    def build(entries: list[Entry]) -> str:
        _git(campaign_repo, "read-tree", "--empty")
        for mode, path, content in entries:
            if mode == "160000":
                object_id = "a" * 40
            else:
                object_id = _git(campaign_repo, "hash-object", "-w", "--stdin", input_bytes=content)
            _git(
                campaign_repo, "update-index", "--add", "--cacheinfo", f"{mode},{object_id},{path}"
            )
        tree = _git(campaign_repo, "write-tree")
        return _git(campaign_repo, "commit-tree", tree, "-m", "frozen")

    return build


def _hash_tree(folder: Path) -> dict[str, str]:
    return {
        path.relative_to(folder).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def test_staged_tree_equals_the_commit(
    campaign_repo: Path, build_commit: CommitBuilder, tmp_path: Path
) -> None:
    contents = {"a.txt": b"alpha\n", "dir/b.bin": bytes(range(256)) * 10, "dir/sub/c.md": b""}
    commit = build_commit([("100644", path, content) for path, content in contents.items()])
    target = tmp_path / "staged"
    saved_paths = save_frozen_tree(campaign_repo, commit, target)
    assert saved_paths == ("a.txt", "dir/b.bin", "dir/sub/c.md")
    assert _hash_tree(target) == {
        path: hashlib.sha256(content).hexdigest() for path, content in contents.items()
    }
    assert stat.S_IMODE((target / "dir").stat().st_mode) == 0o755
    assert stat.S_IMODE((target / "a.txt").stat().st_mode) == 0o644


def test_export_ignore_and_filters_do_not_change_the_tree(
    campaign_repo: Path, build_commit: CommitBuilder, tmp_path: Path
) -> None:
    _git(campaign_repo, "config", "filter.shout.smudge", "tr a-z A-Z")
    attributes = b"hidden.txt export-ignore\nfiltered.txt filter=shout\n"
    commit = build_commit(
        [
            ("100644", ".gitattributes", attributes),
            ("100644", "hidden.txt", b"hidden"),
            ("100644", "filtered.txt", b"quiet"),
        ]
    )
    target = tmp_path / "staged"
    save_frozen_tree(campaign_repo, commit, target)
    assert (target / "hidden.txt").read_bytes() == b"hidden"
    assert (target / "filtered.txt").read_bytes() == b"quiet"


def test_replace_refs_cannot_swap_content(
    campaign_repo: Path, build_commit: CommitBuilder, tmp_path: Path
) -> None:
    commit = build_commit([("100644", "a.txt", b"real")])
    fake = _git(campaign_repo, "hash-object", "-w", "--stdin", input_bytes=b"fake")
    real = _git(campaign_repo, "hash-object", "--stdin", input_bytes=b"real")
    _git(campaign_repo, "replace", real, fake)
    target = tmp_path / "staged"
    save_frozen_tree(campaign_repo, commit, target)
    assert (target / "a.txt").read_bytes() == b"real"


def test_executable_bit_is_kept(
    campaign_repo: Path, build_commit: CommitBuilder, tmp_path: Path
) -> None:
    commit = build_commit([("100755", "run.sh", b"#!/bin/sh\n"), ("100644", "plain", b"x")])
    target = tmp_path / "staged"
    save_frozen_tree(campaign_repo, commit, target)
    assert stat.S_IMODE((target / "run.sh").stat().st_mode) == 0o755
    assert stat.S_IMODE((target / "plain").stat().st_mode) == 0o644


def test_missing_commit_is_refused(campaign_repo: Path, tmp_path: Path) -> None:
    with pytest.raises(FrozenCommitError):
        save_frozen_tree(campaign_repo, "b" * 40, tmp_path / "staged")
    assert not (tmp_path / "staged").exists()


def test_errors_are_unreadable_inputs(campaign_repo: Path, tmp_path: Path) -> None:
    with pytest.raises(UnreadableInput):
        save_frozen_tree(campaign_repo, "b" * 40, tmp_path / "staged")


def test_abbreviated_id_is_refused(
    campaign_repo: Path, build_commit: CommitBuilder, tmp_path: Path
) -> None:
    commit = build_commit([("100644", "a.txt", b"x")])
    with pytest.raises(FrozenCommitError, match="40 lowercase"):
        save_frozen_tree(campaign_repo, commit[:12], tmp_path / "staged")


def test_uppercase_id_is_refused(
    campaign_repo: Path, build_commit: CommitBuilder, tmp_path: Path
) -> None:
    commit = build_commit([("100644", "a.txt", b"x")])
    with pytest.raises(FrozenCommitError, match="40 lowercase"):
        save_frozen_tree(campaign_repo, commit.upper(), tmp_path / "staged")


def test_tag_and_tree_ids_are_refused(
    campaign_repo: Path, build_commit: CommitBuilder, tmp_path: Path
) -> None:
    commit = build_commit([("100644", "a.txt", b"x")])
    _git(campaign_repo, "tag", "-a", "-m", "release", "v1", commit)
    tag_id = _git(campaign_repo, "rev-parse", "v1")
    tree_id = _git(campaign_repo, "rev-parse", f"{commit}^{{tree}}")
    for object_id in (tag_id, tree_id):
        with pytest.raises(FrozenCommitError):
            save_frozen_tree(campaign_repo, object_id, tmp_path / "staged")
    assert not (tmp_path / "staged").exists()


@pytest.mark.parametrize(
    ("mode", "path"), [("120000", "link"), ("160000", "sub")], ids=["symlink", "submodule"]
)
def test_symlink_and_submodule_are_refused(
    campaign_repo: Path, build_commit: CommitBuilder, tmp_path: Path, mode: str, path: str
) -> None:
    commit = build_commit([("100644", "a.txt", b"x"), (mode, path, b"a.txt")])
    with pytest.raises(FrozenCommitError, match=path):
        save_frozen_tree(campaign_repo, commit, tmp_path / "staged")
    assert not (tmp_path / "staged").exists()


def test_case_clash_is_refused(
    campaign_repo: Path, build_commit: CommitBuilder, tmp_path: Path
) -> None:
    commit = build_commit([("100644", "A.txt", b"1"), ("100644", "a.txt", b"2")])
    with pytest.raises(FrozenCommitError, match="clashes"):
        save_frozen_tree(campaign_repo, commit, tmp_path / "staged")


def test_unicode_normalization_clash_is_refused(
    campaign_repo: Path, build_commit: CommitBuilder, tmp_path: Path
) -> None:
    commit = build_commit([("100644", "é.txt", b"1"), ("100644", "é.txt", b"2")])
    with pytest.raises(FrozenCommitError, match="clashes"):
        save_frozen_tree(campaign_repo, commit, tmp_path / "staged")


def test_file_and_folder_clash_is_refused(
    campaign_repo: Path, build_commit: CommitBuilder, tmp_path: Path
) -> None:
    commit = build_commit([("100644", "Docs", b"1"), ("100644", "docs/a.txt", b"2")])
    with pytest.raises(FrozenCommitError, match="clashes"):
        save_frozen_tree(campaign_repo, commit, tmp_path / "staged")


def test_folder_before_file_clash_is_refused(
    campaign_repo: Path, build_commit: CommitBuilder, tmp_path: Path
) -> None:
    commit = build_commit([("100644", "Docs/a.txt", b"2"), ("100644", "docs", b"1")])
    with pytest.raises(FrozenCommitError, match="clashes"):
        save_frozen_tree(campaign_repo, commit, tmp_path / "staged")


def test_too_many_files_are_refused(
    campaign_repo: Path, build_commit: CommitBuilder, tmp_path: Path
) -> None:
    commit = build_commit([("100644", f"f{number}", b"x") for number in range(3)])
    with pytest.raises(FrozenCommitError, match="more than 2 files"):
        save_frozen_tree(campaign_repo, commit, tmp_path / "staged", max_files=2)
    assert not (tmp_path / "staged").exists()


def test_too_many_bytes_are_refused_and_nothing_is_left(
    campaign_repo: Path, build_commit: CommitBuilder, tmp_path: Path
) -> None:
    commit = build_commit([("100644", "a", b"x" * 6), ("100644", "b", b"y" * 6)])
    with pytest.raises(FrozenCommitError, match="over 10 bytes"):
        save_frozen_tree(campaign_repo, commit, tmp_path / "staged", max_bytes=10)
    assert not (tmp_path / "staged").exists()


def test_tree_at_the_byte_limit_is_saved(
    campaign_repo: Path, build_commit: CommitBuilder, tmp_path: Path
) -> None:
    commit = build_commit([("100644", "a", b"x" * 5), ("100644", "b", b"y" * 5)])
    saved_paths = save_frozen_tree(campaign_repo, commit, tmp_path / "staged", max_bytes=10)
    assert saved_paths == ("a", "b")


def test_existing_target_is_refused(
    campaign_repo: Path, build_commit: CommitBuilder, tmp_path: Path
) -> None:
    commit = build_commit([("100644", "a.txt", b"x")])
    target = tmp_path / "staged"
    target.mkdir()
    with pytest.raises(FrozenCommitError, match="cannot create"):
        save_frozen_tree(campaign_repo, commit, target)
    assert list(target.iterdir()) == []


def test_git_folder_inside_the_tree_is_refused(
    campaign_repo: Path, build_commit: CommitBuilder, tmp_path: Path
) -> None:
    blob = _git(campaign_repo, "hash-object", "-w", "--stdin", input_bytes=b"[core]\n")
    inner = _git(campaign_repo, "mktree", input_bytes=f"100644 blob {blob}\tconfig\n".encode())
    middle = _git(campaign_repo, "mktree", input_bytes=f"040000 tree {inner}\t.git\n".encode())
    root = _git(campaign_repo, "mktree", input_bytes=f"040000 tree {middle}\tx\n".encode())
    commit = _git(campaign_repo, "commit-tree", root, "-m", "frozen")
    with pytest.raises(FrozenCommitError, match="not a safe path"):
        save_frozen_tree(campaign_repo, commit, tmp_path / "staged")
    assert not (tmp_path / "staged").exists()


def test_user_and_global_git_config_is_not_consulted(
    campaign_repo: Path,
    build_commit: CommitBuilder,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    marker = tmp_path / "marker"
    script = tmp_path / "monitor.sh"
    script.write_text(f"#!/bin/sh\ntouch {marker}\n")
    script.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text(f"[core]\n\tfsmonitor = {script}\n\tpager = {script}\n")
    commit = build_commit([("100644", "a.txt", b"x")])
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / ".gitconfig"))
    save_frozen_tree(campaign_repo, commit, tmp_path / "staged")
    assert not marker.exists()


def test_git_that_exits_before_answering_is_a_setup_error(
    campaign_repo: Path,
    build_commit: CommitBuilder,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    commit = build_commit([("100644", "a", b"x")])
    build_git_command = frozen_commit._build_git_command  # pyright: ignore[reportPrivateUsage]

    def end_cat_file_at_once(repo: Path, arguments: Sequence[str]) -> list[str]:
        if arguments[0] == "cat-file":
            return ["true"]
        return build_git_command(repo, arguments)

    monkeypatch.setattr(frozen_commit, "_build_git_command", end_cat_file_at_once)
    with pytest.raises(FrozenCommitSetupError, match="git ended"):
        save_frozen_tree(campaign_repo, commit, tmp_path / "staged")


def test_a_request_to_a_git_that_already_exited_is_a_setup_error(
    campaign_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def end_at_once(repo: Path, arguments: Sequence[str]) -> list[str]:
        return ["true"]

    monkeypatch.setattr(frozen_commit, "_build_git_command", end_at_once)
    blob_reader = frozen_commit._BlobReader(campaign_repo)  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(FrozenCommitSetupError, match="git ended"), blob_reader:
        blob_reader._process.wait()  # pyright: ignore[reportPrivateUsage, reportOptionalMemberAccess]
        blob_reader.read_size("0" * 40)
