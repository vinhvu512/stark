import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from arf.workers.harness.claude_code.container import staging
from arf.workers.harness.claude_code.container.staging import (
    StagedFolders,
    save_staged_folders,
    save_system_prompt,
)
from arf.workers.harness.input_files import UnreadableInput
from arf.workers.harness.kit import get_claude_code_folder

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not on PATH")

AUTHOR_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
    "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
}


def read_git(repo: Path, *arguments: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repo), *arguments],
        capture_output=True,
        check=True,
        env={**os.environ, **AUTHOR_ENV},
    )
    return completed.stdout.decode("utf-8").strip()


def save_repo_file(repo: Path, relative_path: str, content: bytes) -> None:
    path = repo / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def find_staged_files(folder: Path) -> list[str]:
    return sorted(
        path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file()
    )


@pytest.fixture
def session(tmp_path: Path) -> Path:
    folder = tmp_path / "session"
    folder.mkdir()
    return folder


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    folder = tmp_path / "repo"
    folder.mkdir()
    save_repo_file(folder, "archive/idea-01.json", b'{"delta": 1}')
    save_repo_file(folder, "archive/secret.json", b"not for this task")
    return folder


@pytest.fixture
def frozen_repo(tmp_path: Path) -> tuple[Path, str]:
    folder = tmp_path / "frozen"
    folder.mkdir()
    read_git(folder, "init", "-q")
    save_repo_file(folder, "a.txt", b"alpha\n")
    save_repo_file(folder, "nested/b.txt", b"beta\n")
    read_git(folder, "add", "-A")
    read_git(folder, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "frozen")
    return folder, read_git(folder, "rev-parse", "HEAD")


def test_only_input_files_are_copied_into_the_campaign_folder(session: Path, repo: Path):
    folders = save_staged_folders(session, campaign_repo=repo, input_files=["archive/idea-01.json"])
    assert find_staged_files(folders.campaign) == ["archive/idea-01.json"]
    assert (folders.campaign / "archive" / "idea-01.json").read_bytes() == b'{"delta": 1}'


@pytest.mark.parametrize(
    "input_name",
    ["dir,with,commas/a.json", 'quoted"name.json', "spaced name.json", "unicode-é-名.json"],
)
def test_any_legal_repo_path_is_staged_with_its_bytes(
    session: Path, tmp_path: Path, input_name: str
):
    repo = tmp_path / "repo"
    save_repo_file(repo, input_name, b"\x00binary\xff")
    folders = save_staged_folders(session, campaign_repo=repo, input_files=[input_name])
    assert (folders.campaign / input_name).read_bytes() == b"\x00binary\xff"


def test_symlinked_input_is_refused(session: Path, tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside.json"
    outside.write_text("outside the repo")
    os.symlink(outside, repo / "linked.json")
    with pytest.raises(UnreadableInput, match="not a plain file"):
        save_staged_folders(session, campaign_repo=repo, input_files=["linked.json"])


def test_inputs_over_the_total_size_limit_are_refused(
    session: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(staging, "MAX_INPUT_BYTES", 10)
    repo = tmp_path / "repo"
    save_repo_file(repo, "a.txt", b"123456")
    save_repo_file(repo, "b.txt", b"123456")
    with pytest.raises(UnreadableInput, match="over 10 bytes"):
        save_staged_folders(session, campaign_repo=repo, input_files=["a.txt", "b.txt"])


def test_managed_settings_and_hook_are_copied_and_only_managed_hooks_run(session: Path, repo: Path):
    folders = save_staged_folders(session, campaign_repo=repo, input_files=[])
    kit_folder = get_claude_code_folder()
    settings = json.loads((folders.managed / "managed-settings.json").read_text(encoding="utf-8"))
    assert settings["allowManagedHooksOnly"] is True
    assert (folders.managed / "managed-settings.json").read_bytes() == (
        kit_folder / "managed-settings.json"
    ).read_bytes()
    assert (folders.managed / "hooks" / "record_tool_call.py").read_bytes() == (
        kit_folder / "hooks" / "record_tool_call.py"
    ).read_bytes()


def test_save_staged_folders_returns_the_session_folders(session: Path, repo: Path):
    folders = save_staged_folders(session, campaign_repo=repo, input_files=[])
    assert isinstance(folders, StagedFolders)
    assert folders.workspace == session / "workspace"
    assert folders.records == session / "records"
    assert all(folder.is_dir() for folder in (folders.workspace, folders.records, folders.kit))


def test_system_prompt_is_written_and_named_by_its_path_in_the_container(session: Path, repo: Path):
    folders = save_staged_folders(session, campaign_repo=repo, input_files=[])
    container_path = save_system_prompt(folders, "Write tersely.")
    assert container_path == "/kit/system-prompt.md"
    assert (folders.kit / "system-prompt.md").read_text(encoding="utf-8") == "Write tersely."


def test_system_prompt_is_never_overwritten(session: Path, repo: Path):
    folders = save_staged_folders(session, campaign_repo=repo, input_files=[])
    save_system_prompt(folders, "first")
    with pytest.raises(FileExistsError):
        save_system_prompt(folders, "second")


def test_frozen_campaign_holds_the_whole_commit_not_the_working_copy(
    session: Path, frozen_repo: tuple[Path, str]
):
    repo, commit = frozen_repo
    save_repo_file(repo, "a.txt", b"edited after the commit\n")
    folders = save_staged_folders(
        session, campaign_repo=repo, input_files=["a.txt"], frozen_commit=commit
    )
    assert find_staged_files(folders.campaign) == ["a.txt", "nested/b.txt"]
    assert (folders.campaign / "a.txt").read_bytes() == b"alpha\n"


def test_input_missing_from_the_frozen_commit_is_refused_even_if_on_disk(
    session: Path, frozen_repo: tuple[Path, str]
):
    repo, commit = frozen_repo
    save_repo_file(repo, "untracked.txt", b"never committed")
    with pytest.raises(UnreadableInput, match="not in the frozen commit: untracked.txt"):
        save_staged_folders(
            session, campaign_repo=repo, input_files=["untracked.txt"], frozen_commit=commit
        )
