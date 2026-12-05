import fcntl
import hashlib
import json
import os
import stat
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import pytest

from arf.control.repo.campaign import (
    NotACampaignError,
    RepoLockedError,
    create_campaign_repo,
    open_campaign_repo,
)
from arf.control.repo.git import INFO_ATTRIBUTES, GitError, GitRepo
from arf.control.repo.logs import CorruptRepoError, to_events, to_jsonl_line
from arf.schemas.campaign_events import CampaignEvent, CampaignEventType, OutputFile
from arf.schemas.campaign_state import DirectionStage, Transition, TransitionLevel
from arf.schemas.config import CampaignConfig
from arf.schemas.references import FileEvidence

from .conftest import fixed_now

FIRST_PATHS = {"campaign.json", "config.json", "events.jsonl", "ledger/novelty.jsonl"}


def save_raw_commit(campaign_path: Path, contents_by_path: dict[str, bytes]) -> None:
    """Commit straight through git, as a bug or a person might, bypassing every check."""
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        for repo_path, content in contents_by_path.items():
            (campaign_path / repo_path).write_bytes(content)
        repo.git.stage_paths(tuple(contents_by_path))
        repo.git.save_commit("raw")


def build_second_event(**fields: object) -> bytes:
    event = CampaignEvent.model_validate(
        {
            "event_id": 2,
            "timestamp": "2026-12-02T06:00:00Z",
            "campaign_id": "camp-1",
            "step_sha256": "d" * 64,
            "reason": "test",
            **fields,
        }
    )
    return to_jsonl_line(event)


def test_first_commit_holds_the_campaign_and_one_event(campaign_path: Path) -> None:
    git = GitRepo(campaign_path)
    head = git.read_head()
    assert git.read_tracked_paths(head) == FIRST_PATHS
    (created,) = to_events(git.read_file_at(head, "events.jsonl") or b"")
    assert created.event_type is CampaignEventType.CAMPAIGN_CREATED
    assert created.campaign_id == "camp-1"
    for output in created.outputs:
        content = git.read_file_at(head, output.path) or b""
        assert output.sha256 == hashlib.sha256(content).hexdigest()
    record = json.loads((campaign_path / "campaign.json").read_bytes())
    assert record["created_at"] == "2026-12-02T05:00:00Z"


def test_repo_is_readable_by_others_and_quarantine_is_not(campaign_path: Path) -> None:
    assert stat.S_IMODE(campaign_path.stat().st_mode) == 0o755
    quarantine = campaign_path.with_name("camp-1.quarantine")
    assert stat.S_IMODE(quarantine.stat().st_mode) == 0o700
    assert not list(campaign_path.parent.glob(".arf-new-*"))


def test_an_existing_folder_or_quarantine_is_never_reused(
    campaign_path: Path, config: CampaignConfig, clock: Callable[[], datetime]
) -> None:
    with pytest.raises(FileExistsError):
        create_campaign_repo(campaign_path, campaign_id="camp-1", config=config, now=clock)
    quarantine_only = campaign_path.with_name("camp-2.quarantine")
    quarantine_only.mkdir()
    with pytest.raises(FileExistsError):
        create_campaign_repo(
            campaign_path.with_name("camp-2"), campaign_id="camp-2", config=config, now=clock
        )


def test_open_gives_the_record_and_a_clean_head(campaign_path: Path) -> None:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        assert repo.campaign_record.campaign_id == "camp-1"
        assert repo.head == repo.git.read_head()
        assert repo.discarded_paths == ()


def test_a_lock_error_other_than_held_closes_the_lock_file(
    campaign_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock_fds: list[int] = []

    def fail_lock(lock_fd: int, operation: int) -> None:
        lock_fds.append(lock_fd)
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(fcntl, "flock", fail_lock)
    with (
        pytest.raises(OSError, match="Input/output"),
        open_campaign_repo(campaign_path, now=fixed_now),
    ):
        pass
    with pytest.raises(OSError):
        os.fstat(lock_fds[0])


def test_a_folder_that_is_not_a_campaign_is_never_touched(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    git = GitRepo(plain)
    git.init_repo()
    (plain / "a.txt").write_bytes(b"a")
    git.stage_paths(("a.txt",))
    git.save_commit("plain")
    (plain / "a.txt").write_bytes(b"uncommitted work")
    (plain / ".venv").mkdir()
    (plain / ".gitignore").write_bytes(b"*.log\n")
    (plain / "ignored.log").write_bytes(b"ignored")
    with pytest.raises(NotACampaignError), open_campaign_repo(plain, now=fixed_now):
        pass
    with pytest.raises(NotACampaignError), open_campaign_repo(tmp_path, now=fixed_now):
        pass
    assert (plain / "a.txt").read_bytes() == b"uncommitted work"
    assert (plain / ".venv").is_dir()
    assert (plain / "ignored.log").read_bytes() == b"ignored"
    assert not (git.git_dir / "arf").exists()


def test_a_second_writer_is_refused(campaign_path: Path) -> None:
    with (
        open_campaign_repo(campaign_path, now=fixed_now),
        pytest.raises(RepoLockedError),
        open_campaign_repo(campaign_path, now=fixed_now),
    ):
        pass
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        assert repo.campaign_record.campaign_id == "camp-1"


@pytest.mark.parametrize(
    "lock_name",
    ["index.lock", "HEAD.lock", "ORIG_HEAD.lock", "packed-refs.lock", "refs/heads/main.lock"],
)
def test_git_locks_left_by_a_killed_git_are_removed(campaign_path: Path, lock_name: str) -> None:
    stale_lock = GitRepo(campaign_path).git_dir / lock_name
    stale_lock.write_bytes(b"")
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        assert not stale_lock.exists()
        (campaign_path / "paper.md").write_bytes(b"p")
        repo.git.stage_paths(("paper.md",))
        assert repo.git.save_commit("after recovery") == repo.git.read_head()


def test_a_truncated_index_is_rebuilt(campaign_path: Path) -> None:
    (GitRepo(campaign_path).git_dir / "index").write_bytes(b"")
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        assert repo.git.read_dirty_paths() == ()


def test_unfinished_work_is_discarded_and_reported(campaign_path: Path) -> None:
    (campaign_path / "events.jsonl").write_bytes(b'{"half a line')
    (campaign_path / "paper").mkdir()
    (campaign_path / "paper" / "draft.tex").write_bytes(b"x")
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        assert set(repo.discarded_paths) == {"events.jsonl", "paper/draft.tex"}
    assert not (campaign_path / "paper").exists()
    assert (campaign_path / "events.jsonl").read_bytes().endswith(b"}\n")


def test_missing_info_attributes_are_restored(campaign_path: Path) -> None:
    attributes_path = GitRepo(campaign_path).git_dir / "info" / "attributes"
    attributes_path.unlink()
    with open_campaign_repo(campaign_path, now=fixed_now):
        assert attributes_path.read_bytes() == INFO_ATTRIBUTES


def test_a_committed_bad_event_line_is_reported(campaign_path: Path) -> None:
    events = (campaign_path / "events.jsonl").read_bytes()
    save_raw_commit(campaign_path, {"events.jsonl": events + b"not json\n"})
    with (
        pytest.raises(CorruptRepoError, match="line 2"),
        open_campaign_repo(campaign_path, now=fixed_now),
    ):
        pass


def test_an_event_pointing_to_a_missing_output_is_reported(campaign_path: Path) -> None:
    events = (campaign_path / "events.jsonl").read_bytes()
    missing = OutputFile(path="paper/missing.md", sha256="e" * 64)
    line = build_second_event(event_type=CampaignEventType.DECISION, outputs=(missing,))
    save_raw_commit(campaign_path, {"events.jsonl": events + line})
    with (
        pytest.raises(CorruptRepoError, match="paper/missing.md"),
        open_campaign_repo(campaign_path, now=fixed_now),
    ):
        pass


def test_an_event_citing_a_missing_evidence_file_is_reported(campaign_path: Path) -> None:
    events = (campaign_path / "events.jsonl").read_bytes()
    cited = FileEvidence(kind="file", path="directions/d1/runs/r9.log")
    killed = Transition(
        level=TransitionLevel.DIRECTION,
        from_state=DirectionStage.PROBE,
        to_state=DirectionStage.KILLED,
    )
    line = build_second_event(
        event_type=CampaignEventType.KILL, direction_id="d1", evidence=(cited,), transition=killed
    )
    save_raw_commit(campaign_path, {"events.jsonl": events + line})
    with (
        pytest.raises(CorruptRepoError, match="r9.log"),
        open_campaign_repo(campaign_path, now=fixed_now),
    ):
        pass


def test_an_id_gap_is_reported(campaign_path: Path) -> None:
    events = (campaign_path / "events.jsonl").read_bytes()
    line = build_second_event(event_id=3, event_type=CampaignEventType.DECISION)
    save_raw_commit(campaign_path, {"events.jsonl": events + line})
    with (
        pytest.raises(CorruptRepoError, match="id 3"),
        open_campaign_repo(campaign_path, now=fixed_now),
    ):
        pass


def test_a_ledger_line_naming_an_unknown_event_is_reported(campaign_path: Path) -> None:
    entry = b'{"kind":"direction_opened","event_id":9,"direction_id":"d1",'
    entry += b'"idea":{"source_task_id":"t-1","idea_id":"i-1"}}\n'
    save_raw_commit(campaign_path, {"ledger/novelty.jsonl": entry})
    with (
        pytest.raises(CorruptRepoError, match="event 9"),
        open_campaign_repo(campaign_path, now=fixed_now),
    ):
        pass


def save_head_commit(campaign_path: Path, contents_by_path: dict[str, bytes | None]) -> None:
    """Commit through bare git with no open, for repos that open must refuse."""
    git = GitRepo(campaign_path)
    for repo_path, content in contents_by_path.items():
        file_path = campaign_path / repo_path
        if content is None:
            file_path.unlink()
        else:
            file_path.write_bytes(content)
    git.stage_paths(tuple(contents_by_path))
    git.save_commit("bare")


def test_files_hidden_by_an_in_tree_ignore_rule_are_discarded(campaign_path: Path) -> None:
    (campaign_path / ".gitignore").write_bytes(b"*\n")
    (campaign_path / "junk.txt").write_bytes(b"junk")
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        assert set(repo.discarded_paths) == {".gitignore", "junk.txt"}
    assert not (campaign_path / "junk.txt").exists()


def test_a_deleted_index_is_rebuilt_without_reporting_committed_files(campaign_path: Path) -> None:
    (GitRepo(campaign_path).git_dir / "index").unlink()
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        assert repo.discarded_paths == ()
        assert repo.git.read_dirty_paths() == ()


def test_a_missing_quarantine_folder_is_restored(campaign_path: Path) -> None:
    quarantine = campaign_path.with_name("camp-1.quarantine")
    quarantine.rmdir()
    with open_campaign_repo(campaign_path, now=fixed_now):
        assert stat.S_IMODE(quarantine.stat().st_mode) == 0o700


def test_the_repo_cannot_run_git_after_it_is_closed(campaign_path: Path) -> None:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        pass
    with pytest.raises(RuntimeError, match="closed"):
        repo.git.read_head()


def test_a_failed_create_leaves_nothing_behind(
    tmp_path: Path, config: CampaignConfig, clock: Callable[[], datetime]
) -> None:
    with pytest.raises(ValueError, match="campaign_id"):
        create_campaign_repo(tmp_path / "bad", campaign_id="not an id", config=config, now=clock)
    assert list(tmp_path.iterdir()) == []


def test_the_repo_stays_readable_under_a_strict_umask(
    tmp_path: Path, config: CampaignConfig, clock: Callable[[], datetime]
) -> None:
    previous_umask = os.umask(0o077)
    try:
        path = tmp_path / "strict"
        create_campaign_repo(path, campaign_id="strict", config=config, now=clock)
        (path / "events.jsonl").unlink()
        with open_campaign_repo(path, now=fixed_now):
            pass
    finally:
        os.umask(previous_umask)
    unreadable = [
        str(entry.relative_to(path))
        for entry in [path, *path.rglob("*")]
        if "arf" not in entry.relative_to(path).parts and not _is_readable_by_others(entry)
    ]
    assert unreadable == []


def _is_readable_by_others(entry: Path) -> bool:
    needed = stat.S_IROTH | (stat.S_IXOTH if entry.is_dir() else 0)
    return entry.stat().st_mode & needed == needed


def test_a_campaign_record_that_fails_its_schema_is_not_a_campaign(campaign_path: Path) -> None:
    record = json.loads((campaign_path / "campaign.json").read_bytes())
    record["layout_version"] = 2
    save_head_commit(campaign_path, {"campaign.json": json.dumps(record).encode() + b"\n"})
    with (
        pytest.raises(NotACampaignError, match="layout_version"),
        open_campaign_repo(campaign_path, now=fixed_now),
    ):
        pass


def test_a_git_failure_while_reading_the_record_names_the_cause(campaign_path: Path) -> None:
    fake_git = campaign_path.with_name("fake-git")
    fake_git.write_text(
        "#!/bin/sh\ncase \"$*\" in *--version*) echo 'git version 2.51.0';;\n"
        "*) echo 'fatal: detected dubious ownership' >&2; exit 128;; esac\n"
    )
    fake_git.chmod(0o755)
    with (
        pytest.raises(NotACampaignError, match="dubious ownership") as raised,
        open_campaign_repo(campaign_path, now=fixed_now, git_executable=str(fake_git)),
    ):
        pass
    assert isinstance(raised.value.__cause__, GitError)


def test_an_event_of_another_campaign_is_reported(campaign_path: Path) -> None:
    events = (campaign_path / "events.jsonl").read_bytes()
    line = build_second_event(event_type=CampaignEventType.DECISION, campaign_id="camp-2")
    save_raw_commit(campaign_path, {"events.jsonl": events + line})
    with (
        pytest.raises(CorruptRepoError, match="camp-2"),
        open_campaign_repo(campaign_path, now=fixed_now),
    ):
        pass


def test_a_missing_ledger_is_reported(campaign_path: Path) -> None:
    save_head_commit(campaign_path, {"ledger/novelty.jsonl": None})
    with (
        pytest.raises(CorruptRepoError, match="both must exist"),
        open_campaign_repo(campaign_path, now=fixed_now),
    ):
        pass


def test_an_event_log_without_a_final_newline_is_reported(campaign_path: Path) -> None:
    events = (campaign_path / "events.jsonl").read_bytes()
    save_head_commit(campaign_path, {"events.jsonl": events.rstrip(b"\n")})
    with (
        pytest.raises(CorruptRepoError, match="not complete"),
        open_campaign_repo(campaign_path, now=fixed_now),
    ):
        pass
