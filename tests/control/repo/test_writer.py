import errno
import hashlib
import json
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from arf.control.ledger.rules import LedgerRuleError
from arf.control.repo import writer as writer_module
from arf.control.repo.campaign import CampaignRepo, create_campaign_repo, open_campaign_repo
from arf.control.repo.files import save_readable_file
from arf.control.repo.logs import to_events
from arf.control.repo.step import EventDraft, RepoFile, Step, build_result_step, merge_steps
from arf.control.repo.writer import RepoWriter, ResultConflictError, StepRefusedError
from arf.schemas.campaign_events import CampaignEvent, CampaignEventType, OutputFile
from arf.schemas.campaign_state import DirectionStage, Transition, TransitionLevel
from arf.schemas.config import CampaignConfig
from arf.schemas.ledger import DirectionOpened, IdeaKey
from arf.schemas.references import FileEvidence

from .conftest import SAMPLES, build_proposed_file, build_session_folder, fixed_now, read_sample

METHOD_PATH = "paper/sections/method.tex"


def build_writing_step(folder: Path, content: bytes = b"\\section{Method}\n") -> Step:
    task, task_result = read_sample("writing", files=[build_proposed_file(METHOD_PATH, content)])
    session_folder = build_session_folder(folder, {f"workspace/files/{METHOD_PATH}": content})
    return build_result_step(task, task_result, session_folder)


def build_decision_step(*files: RepoFile, **draft_fields: Any) -> Step:
    draft = EventDraft(event_type=CampaignEventType.DECISION, reason="test", **draft_fields)
    return Step(files=files, events=(draft,))


def read_head_events(repo: CampaignRepo) -> list[CampaignEventType]:
    return [event.event_type for event in repo.writer.read_saved_state().events]


def assert_unchanged(repo: CampaignRepo, head: str) -> None:
    assert repo.git.read_head() == head
    assert repo.git.read_dirty_paths() == ()


def test_a_step_is_one_commit_with_its_files_and_event(repo: CampaignRepo, tmp_path: Path) -> None:
    head = repo.writer.save_step(build_writing_step(tmp_path / "s")).commit
    saved = repo.writer.read_saved_state()
    assert saved.head == head != repo.head
    assert {METHOD_PATH, "tasks/task-011/result.json"} <= saved.tracked_paths
    accepted = saved.events[-1]
    assert (accepted.event_id, accepted.event_type) == (2, CampaignEventType.RESULT_ACCEPTED)
    assert accepted.timestamp == fixed_now()
    assert accepted.campaign_id == "camp-1"
    assert repo.git.read_dirty_paths() == ()


def test_saving_the_same_step_again_writes_nothing(repo: CampaignRepo, tmp_path: Path) -> None:
    step = build_writing_step(tmp_path / "s")
    head = repo.writer.save_step(step).commit
    assert repo.writer.save_step(step) == (head, False)
    assert read_head_events(repo).count(CampaignEventType.RESULT_ACCEPTED) == 1


def test_another_result_for_an_answered_task_is_refused(repo: CampaignRepo, tmp_path: Path) -> None:
    head = repo.writer.save_step(build_writing_step(tmp_path / "a")).commit
    with pytest.raises(ResultConflictError, match="task-011"):
        repo.writer.save_step(build_writing_step(tmp_path / "b", b"other text\n"))
    assert_unchanged(repo, head)


def test_two_results_for_one_task_in_one_step_are_refused(
    repo: CampaignRepo, tmp_path: Path
) -> None:
    step = build_writing_step(tmp_path / "s")
    with pytest.raises(ResultConflictError):
        repo.writer.save_step(Step(events=step.events + step.events))


def test_a_dirty_work_tree_is_refused(repo: CampaignRepo, tmp_path: Path) -> None:
    (repo.path / "stray.txt").write_bytes(b"stray")
    with pytest.raises(StepRefusedError, match="differs from HEAD"):
        repo.writer.save_step(build_writing_step(tmp_path / "s"))
    assert repo.git.read_head() == repo.head


@pytest.mark.parametrize(
    "repo_path",
    ["events.jsonl", "ledger/novelty.jsonl", "campaign.json", "a/.git/x", "GIT~1/x", "../x"],
)
def test_files_the_writer_owns_or_cannot_store_are_refused(
    repo: CampaignRepo, repo_path: str
) -> None:
    with pytest.raises(StepRefusedError, match="not storable"):
        repo.writer.save_step(build_decision_step(RepoFile(repo_path, b"x")))
    assert_unchanged(repo, repo.head)


def test_a_case_variant_of_a_tracked_path_is_refused(repo: CampaignRepo) -> None:
    head = repo.writer.save_step(build_decision_step(RepoFile("state/a.json", b"1"))).commit
    with pytest.raises(StepRefusedError, match="spelled unlike"):
        repo.writer.save_step(build_decision_step(RepoFile("State/A.json", b"2")))
    assert_unchanged(repo, head)


def test_a_new_version_of_a_tracked_file_is_saved(repo: CampaignRepo) -> None:
    repo.writer.save_step(build_decision_step(RepoFile("state/a.json", b"1")))
    head = repo.writer.save_step(build_decision_step(RepoFile("state/a.json", b"2"))).commit
    assert repo.git.read_file_at(head, "state/a.json") == b"2"


@pytest.mark.parametrize("new_path", ["state/a.json/b.json", "state"])
def test_a_file_where_a_folder_is_tracked_is_refused(repo: CampaignRepo, new_path: str) -> None:
    head = repo.writer.save_step(build_decision_step(RepoFile("state/a.json", b"1"))).commit
    with pytest.raises(StepRefusedError, match="file and a folder"):
        repo.writer.save_step(build_decision_step(RepoFile(new_path, b"2")))
    assert_unchanged(repo, head)


def test_the_same_path_twice_in_one_step_is_refused(repo: CampaignRepo) -> None:
    step = build_decision_step(RepoFile("state/a.json", b"1"), RepoFile("State/a.json", b"2"))
    with pytest.raises(StepRefusedError, match="given twice"):
        repo.writer.save_step(step)


def test_an_event_pointing_to_a_missing_file_is_refused(repo: CampaignRepo) -> None:
    missing = OutputFile(path="state/missing.json", sha256="0" * 64)
    with pytest.raises(StepRefusedError, match="missing file"):
        repo.writer.save_step(build_decision_step(outputs=(missing,)))
    cited = FileEvidence(kind="file", path="state/missing.json")
    with pytest.raises(StepRefusedError, match="missing file"):
        repo.writer.save_step(build_decision_step(evidence=(cited,)))


def test_an_event_may_cite_a_tracked_file(repo: CampaignRepo) -> None:
    cited = FileEvidence(kind="file", path="config.json")
    repo.writer.save_step(build_decision_step(evidence=(cited,)))
    assert read_head_events(repo)[-1] is CampaignEventType.DECISION


def test_a_step_without_events_is_refused(repo: CampaignRepo) -> None:
    with pytest.raises(StepRefusedError, match="at least one event"):
        repo.writer.save_step(Step(files=(RepoFile("state/a.json", b"1"),)))


def test_a_quarantine_no_event_points_at_is_refused(repo: CampaignRepo) -> None:
    with pytest.raises(StepRefusedError, match="quarantine"):
        repo.writer.save_step(Step(events=build_decision_step().events, quarantine=b"raw"))


def test_a_rejected_result_keeps_its_raw_output_beside_the_repo(
    repo: CampaignRepo, tmp_path: Path
) -> None:
    fields: dict[str, Any] = {
        "status": "schema_mismatch",
        "failure_reason": "bad shape",
        "failure_kind": "wrong_shape",
        "output": None,
        "files": [],
    }
    task, task_result = read_sample("writing", **fields)
    session_folder = build_session_folder(tmp_path / "s", {"raw_output.json": b'{"a": 1}'})
    head = repo.writer.save_step(build_result_step(task, task_result, session_folder)).commit
    rejected = repo.writer.read_saved_state().events[-1]
    digest = hashlib.sha256(b'{"a": 1}').hexdigest()
    assert rejected.quarantine_sha256 == digest
    quarantined = repo.path.with_name("camp-1.quarantine") / f"{digest}.raw"
    assert quarantined.read_bytes() == b'{"a": 1}'
    assert stat.S_IMODE(quarantined.stat().st_mode) == 0o600
    assert b"bad shape" not in (repo.git.read_file_at(head, "events.jsonl") or b"")
    assert repo.git.read_tracked_paths(head) == repo.git.read_tracked_paths(repo.head)


def test_a_broken_ledger_rule_writes_nothing(repo: CampaignRepo) -> None:
    opened = DirectionOpened(
        kind="direction_opened",
        event_id=1,
        direction_id="dir-01",
        idea=IdeaKey(source_task_id="task-003", idea_id="idea-01"),
    )
    with pytest.raises(LedgerRuleError, match="idea not recorded"):
        repo.writer.save_step(build_decision_step(ledger_entries=(opened,)))
    assert_unchanged(repo, repo.head)


def test_a_failed_stage_leaves_head_and_tree_and_the_next_save_works(
    repo: CampaignRepo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_staging(paths: tuple[str, ...]) -> None:
        raise OSError(errno.EIO, "injected")

    monkeypatch.setattr(repo.git, "stage_paths", fail_staging)
    with pytest.raises(OSError, match="injected"):
        repo.writer.save_step(build_writing_step(tmp_path / "s"))
    assert_unchanged(repo, repo.head)
    assert not (repo.path / METHOD_PATH).exists()
    monkeypatch.undo()
    repo.writer.save_step(build_writing_step(tmp_path / "s"))
    assert read_head_events(repo)[-1] is CampaignEventType.RESULT_ACCEPTED


def test_a_path_git_did_not_stage_is_refused_and_rolled_back(
    repo: CampaignRepo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage_paths = repo.git.stage_paths

    def stage_all_but_the_first(paths: tuple[str, ...]) -> None:
        stage_paths(paths[1:])

    monkeypatch.setattr(repo.git, "stage_paths", stage_all_but_the_first)
    with pytest.raises(StepRefusedError, match="did not stage"):
        repo.writer.save_step(build_writing_step(tmp_path / "s"))
    assert_unchanged(repo, repo.head)


def test_open_from_inside_the_work_tree_still_cleans_the_whole_repo(
    campaign_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        repo.writer.save_step(build_decision_step(RepoFile("state/a.json", b"1")))
    (campaign_path / "junk.md").write_bytes(b"left over")
    monkeypatch.chdir(campaign_path / "state")
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        resumed = repo.writer.read_saved_state().events[-1]
        assert resumed.event_type is CampaignEventType.RESUME
        assert repo.discarded_paths == ("junk.md",)
    assert not (campaign_path / "junk.md").exists()


def test_a_campaign_given_by_a_relative_path_opens_and_cleans(
    tmp_path: Path, config: CampaignConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    create_campaign_repo(Path("camp-1"), campaign_id="camp-1", config=config, now=fixed_now)
    (tmp_path / "camp-1" / "junk.md").write_bytes(b"left over")
    with open_campaign_repo(Path("camp-1"), now=fixed_now) as repo:
        assert repo.discarded_paths == ("junk.md",)
    assert not (tmp_path / "camp-1" / "junk.md").exists()


def test_a_commit_that_fails_before_the_ref_moves_is_rolled_back(
    repo: CampaignRepo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_commit(message: str) -> str:
        raise OSError(errno.EIO, "injected")

    monkeypatch.setattr(repo.git, "save_commit", fail_commit)
    with pytest.raises(OSError, match="injected"):
        repo.writer.save_step(build_writing_step(tmp_path / "s"))
    assert_unchanged(repo, repo.head)


def test_a_commit_that_fails_after_the_ref_moves_is_kept(
    repo: CampaignRepo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    save_commit = repo.git.save_commit

    def commit_then_fail(message: str) -> str:
        save_commit(message)
        raise OSError(errno.EIO, "injected after the commit")

    monkeypatch.setattr(repo.git, "save_commit", commit_then_fail)
    step = build_writing_step(tmp_path / "s")
    with pytest.raises(OSError, match="after the commit"):
        repo.writer.save_step(step)
    monkeypatch.undo()
    head = repo.git.read_head()
    assert head != repo.head
    assert repo.writer.save_step(step) == (head, False)


def test_a_full_disk_mid_write_leaves_head_and_tree(
    repo: CampaignRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    written: list[Path] = []

    def fill_disk(file_path: Path, content: bytes) -> None:
        if written:
            raise OSError(errno.ENOSPC, "No space left on device")
        save_readable_file(file_path, content[:1])
        written.append(file_path)

    monkeypatch.setattr(writer_module, "save_readable_file", fill_disk)
    step = build_decision_step(RepoFile("state/a.json", b"12"), RepoFile("state/b.json", b"34"))
    with pytest.raises(OSError, match="No space"):
        repo.writer.save_step(step)
    assert_unchanged(repo, repo.head)
    assert not (repo.path / "state").exists()


def test_open_after_a_crash_commits_a_resume_event_naming_the_discards(
    campaign_path: Path,
) -> None:
    (campaign_path / "paper").mkdir()
    (campaign_path / "paper" / "half.tex").write_bytes(b"half")
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        resumed = repo.writer.read_saved_state().events[-1]
        assert resumed.event_type is CampaignEventType.RESUME
        assert "paper/half.tex" in (resumed.reason or "")
        assert repo.head == repo.git.read_head()
    (campaign_path / "paper").mkdir()
    (campaign_path / "paper" / "half.tex").write_bytes(b"half")
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        events = to_events(repo.git.read_file_at(repo.head, "events.jsonl") or b"")
        assert [event.event_type for event in events].count(CampaignEventType.RESUME) == 2


def test_a_clean_open_commits_nothing(campaign_path: Path) -> None:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        first_head = repo.head
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        assert repo.head == first_head


def save_writing_result(repo: CampaignRepo, folder: Path, repo_path: str) -> str:
    content = b"\\section{Method}\n"
    proposed = [build_proposed_file(METHOD_PATH, content), build_proposed_file(repo_path, b"x")]
    task, task_result = read_sample("writing", files=proposed)
    workspace = {f"workspace/files/{METHOD_PATH}": content, f"workspace/files/{repo_path}": b"x"}
    return repo.writer.save_result(
        task, task_result, build_session_folder(folder, workspace), stored_scores={}
    ).commit


@pytest.mark.parametrize(
    ("repo_path", "check"),
    [
        ("Notes/Fig.txt", "spelled unlike"),
        ("Notes/new.md", "spelled unlike"),
        ("notes/Figs/b.txt", "spelled unlike"),
        ("paper/fig.txt/x.txt", "file and a folder"),
        ("paper/figs", "file and a folder"),
    ],
)
def test_a_result_file_clashing_with_a_tracked_one_is_rejected_not_raised(
    repo: CampaignRepo, tmp_path: Path, repo_path: str, check: str
) -> None:
    tracked = (
        RepoFile("paper/fig.txt", b"1"),
        RepoFile("paper/figs/a.txt", b"2"),
        RepoFile("notes/fig.txt", b"3"),
        RepoFile("notes/figs/a.txt", b"4"),
    )
    head = repo.writer.save_step(build_decision_step(*tracked)).commit
    rejected_head = save_writing_result(repo, tmp_path / "s", repo_path)
    rejected = repo.writer.read_saved_state().events[-1]
    assert rejected.event_type is CampaignEventType.RESULT_REJECTED
    assert check in (rejected.reason or "")
    assert repo.git.read_tracked_paths(rejected_head) == repo.git.read_tracked_paths(head)
    assert repo.git.read_dirty_paths() == ()
    assert save_writing_result(repo, tmp_path / "s2", repo_path) == rejected_head


def test_a_result_with_new_paths_is_accepted_through_save_result(
    repo: CampaignRepo, tmp_path: Path
) -> None:
    head = save_writing_result(repo, tmp_path / "s", "paper/figure.txt")
    assert "paper/figure.txt" in repo.git.read_tracked_paths(head)


def save_kill_review_citing(repo: CampaignRepo, folder: Path, cited_path: str) -> CampaignEvent:
    sample_output = json.loads((SAMPLES / "kill_review" / "result.json").read_bytes())["output"]
    output = {**sample_output, "evidence": [{"kind": "file", "path": cited_path}]}
    task, task_result = read_sample("kill_review", output=output)
    repo.writer.save_result(task, task_result, build_session_folder(folder, {}), stored_scores={})
    return repo.writer.read_saved_state().events[-1]


def test_a_kill_review_citing_a_missing_file_is_rejected(
    repo: CampaignRepo, tmp_path: Path
) -> None:
    rejected = save_kill_review_citing(repo, tmp_path / "s", "directions/d001/missing.csv")
    assert rejected.event_type is CampaignEventType.RESULT_REJECTED
    assert rejected.reason == (
        "evidence: the kill review cites a missing file 'directions/d001/missing.csv'"
    )


def test_a_kill_review_citing_a_tracked_file_is_accepted(
    repo: CampaignRepo, tmp_path: Path
) -> None:
    repo.writer.save_step(build_decision_step(RepoFile("notes/runs.csv", b"run,score\n")))
    accepted = save_kill_review_citing(repo, tmp_path / "s", "notes/runs.csv")
    assert accepted.event_type is CampaignEventType.RESULT_ACCEPTED


def test_a_first_save_reports_it_was_saved(repo: CampaignRepo) -> None:
    saved_step = repo.writer.save_step(build_decision_step(RepoFile("state/a.json", b"1")))
    assert saved_step == (repo.git.read_head(), True)


def test_replaying_a_decision_step_writes_nothing(repo: CampaignRepo) -> None:
    step = build_decision_step(RepoFile("state/a.json", b"1"))
    head = repo.writer.save_step(step).commit
    assert repo.writer.save_step(step) == (head, False)


def test_a_saved_event_keeps_the_transition_of_its_draft(repo: CampaignRepo) -> None:
    paused = Transition(
        level=TransitionLevel.DIRECTION,
        from_state=DirectionStage.SUBSET,
        to_state=DirectionStage.PAUSED,
        paused_at=DirectionStage.SUBSET,
    )
    draft = EventDraft(
        event_type=CampaignEventType.PAUSE, direction_id="d001", reason="behind", transition=paused
    )
    repo.writer.save_step(Step(events=(draft,)))
    saved_event = repo.writer.read_saved_state().events[-1]
    assert (saved_event.direction_id, saved_event.transition) == ("d001", paused)


def test_a_kill_step_after_its_result_was_saved_alone_is_a_conflict(
    repo: CampaignRepo, tmp_path: Path
) -> None:
    result_step = build_writing_step(tmp_path / "s")
    head = repo.writer.save_step(result_step).commit
    killed = Transition(
        level=TransitionLevel.DIRECTION,
        from_state=DirectionStage.PROBE,
        to_state=DirectionStage.KILLED,
    )
    kill = EventDraft(
        event_type=CampaignEventType.KILL,
        direction_id="dir-01",
        reason="weak",
        transition=killed,
        parent_index=0,
    )
    with pytest.raises(ResultConflictError, match="task-011"):
        repo.writer.save_step(merge_steps(result_step, Step(events=(kill,))))
    assert_unchanged(repo, head)


@pytest.mark.parametrize(
    "timestamp",
    [datetime(2026, 12, 3, 7, tzinfo=timezone(timedelta(hours=7))), datetime(2026, 12, 3)],
)
def test_a_clock_that_is_not_utc_is_refused_before_any_write(
    repo: CampaignRepo, timestamp: datetime
) -> None:
    writer = RepoWriter(repo.git, campaign_id="camp-1", now=lambda: timestamp)
    with pytest.raises(ValueError, match="UTC"):
        writer.save_step(build_decision_step(RepoFile("state/a.json", b"1")))
    assert_unchanged(repo, repo.head)


def test_a_failed_write_leaves_no_empty_folder_behind(
    repo: CampaignRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_after_the_folder(file_path: Path, content: bytes) -> None:
        file_path.parent.mkdir(parents=True)
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(writer_module, "save_readable_file", fail_after_the_folder)
    with pytest.raises(OSError, match="No space"):
        repo.writer.save_step(build_decision_step(RepoFile("results/deep/a.json", b"1")))
    assert not (repo.path / "results").exists()
    monkeypatch.undo()
    repo.writer.save_step(build_decision_step(RepoFile("results/deep", b"a file now")))
    assert (repo.path / "results" / "deep").read_bytes() == b"a file now"


def test_a_git_killed_holding_the_index_lock_is_still_rolled_back(
    repo: CampaignRepo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage_paths = repo.git.stage_paths

    def stage_then_die(paths: tuple[str, ...]) -> None:
        stage_paths(paths)
        (repo.git.git_dir / "index.lock").write_bytes(b"")
        raise OSError(errno.EIO, "git was killed")

    monkeypatch.setattr(repo.git, "stage_paths", stage_then_die)
    with pytest.raises(OSError, match="git was killed"):
        repo.writer.save_step(build_writing_step(tmp_path / "s"))
    assert_unchanged(repo, repo.head)


def test_a_failed_restore_is_noted_on_the_original_error(
    repo: CampaignRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*arguments: object) -> None:
        raise OSError(errno.EIO, "injected")

    def fail_restore() -> tuple[str, ...]:
        raise RuntimeError("reset failed too")

    monkeypatch.setattr(repo.git, "stage_paths", fail)
    monkeypatch.setattr(repo.git, "reset_to_head", fail_restore)
    with pytest.raises(OSError, match="injected") as failure:
        repo.writer.save_step(build_decision_step(RepoFile("state/a.json", b"1")))
    assert any("reset failed too" in note for note in failure.value.__notes__)
