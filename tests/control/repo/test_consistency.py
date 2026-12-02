import hashlib
from pathlib import Path

from arf.control.repo.campaign import open_campaign_repo
from arf.control.repo.consistency import find_repo_problems
from arf.control.repo.git import GitRepo
from arf.control.repo.logs import to_jsonl_line
from arf.control.repo.step import EventDraft, RepoFile, Step
from arf.schemas.campaign_events import CampaignEvent, CampaignEventType, OutputFile

from .conftest import fixed_now


def build_event_line(event_id: int, **fields: object) -> bytes:
    event = CampaignEvent.model_validate(
        {
            "event_id": event_id,
            "event_type": CampaignEventType.DECISION,
            "timestamp": "2026-12-02T06:00:00Z",
            "campaign_id": "camp-1",
            "step_sha256": f"{event_id:x}" * 64,
            "reason": "test",
            **fields,
        }
    )
    return to_jsonl_line(event)


def save_raw_commit(git: GitRepo, contents_by_path: dict[str, bytes | None]) -> str:
    """Commit straight through git, as a bug or a person might, bypassing every check."""
    for repo_path, content in contents_by_path.items():
        file_path = git.work_tree / repo_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        if content is None:
            file_path.unlink()
        else:
            file_path.write_bytes(content)
    git.stage_paths(tuple(contents_by_path))
    return git.save_commit("raw")


def read_events(campaign_path: Path) -> bytes:
    return (campaign_path / "events.jsonl").read_bytes()


def test_a_history_written_by_the_writer_has_no_problems(campaign_path: Path) -> None:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        for content in (b"1", b"2", b"3"):
            draft = EventDraft(event_type=CampaignEventType.DECISION, reason=content.decode())
            repo.writer.save_step(Step(files=(RepoFile("state/a.json", content),), events=(draft,)))
        output = OutputFile(path="state/a.json", sha256=hashlib.sha256(b"3").hexdigest())
        draft = EventDraft(event_type=CampaignEventType.DECISION, reason="cite", outputs=(output,))
        repo.writer.save_step(Step(events=(draft,)))
    assert find_repo_problems(GitRepo(campaign_path), campaign_id="camp-1") == ()


def test_a_rewritten_event_line_is_found_even_when_head_parses(campaign_path: Path) -> None:
    git = GitRepo(campaign_path)
    first_events = read_events(campaign_path)
    save_raw_commit(git, {"events.jsonl": first_events + build_event_line(2)})
    rewrite = save_raw_commit(
        git, {"events.jsonl": first_events + build_event_line(2, reason="changed")}
    )
    problems = find_repo_problems(git, campaign_id="camp-1")
    assert f"{rewrite}: events.jsonl rewrites what its parent holds" in problems


def test_a_file_dropped_after_its_event_is_found_with_the_other_history_problems(
    campaign_path: Path,
) -> None:
    git = GitRepo(campaign_path)
    output = OutputFile(path="paper/x.md", sha256=hashlib.sha256(b"x").hexdigest())
    line = build_event_line(2, outputs=(output,))
    save_raw_commit(git, {"paper/x.md": b"x", "events.jsonl": read_events(campaign_path) + line})
    drop = save_raw_commit(git, {"paper/x.md": None})
    assert find_repo_problems(git, campaign_id="camp-1") == (
        f"{drop}: events: event 2 points to a missing file 'paper/x.md'",
        f"{drop}: appends 0 steps, not one",
    )


def test_an_output_whose_bytes_differ_from_its_hash_is_found(campaign_path: Path) -> None:
    git = GitRepo(campaign_path)
    output = OutputFile(path="paper/x.md", sha256="e" * 64)
    line = build_event_line(2, outputs=(output,))
    commit = save_raw_commit(
        git, {"paper/x.md": b"x", "events.jsonl": read_events(campaign_path) + line}
    )
    assert find_repo_problems(git, campaign_id="camp-1") == (
        f"{commit}: event 2 output 'paper/x.md' differs from its hash",
    )


def test_an_id_gap_in_an_old_commit_is_found(campaign_path: Path) -> None:
    git = GitRepo(campaign_path)
    gap = save_raw_commit(git, {"events.jsonl": read_events(campaign_path) + build_event_line(3)})
    (problem,) = find_repo_problems(git, campaign_id="camp-1")
    assert problem.startswith(gap)
    assert "id 3" in problem


def test_a_step_saved_by_two_commits_is_found(campaign_path: Path) -> None:
    git = GitRepo(campaign_path)
    first_events = read_events(campaign_path)
    second_line = build_event_line(2)
    save_raw_commit(git, {"events.jsonl": first_events + second_line})
    third_line = build_event_line(3, step_sha256="2" * 64)
    save_raw_commit(git, {"events.jsonl": first_events + second_line + third_line})
    problems = find_repo_problems(git, campaign_id="camp-1")
    assert len([problem for problem in problems if "saved by another commit" in problem]) == 2


def test_a_commit_adding_no_event_is_found(campaign_path: Path) -> None:
    git = GitRepo(campaign_path)
    commit = save_raw_commit(git, {"paper/x.md": b"x"})
    assert find_repo_problems(git, campaign_id="camp-1") == (f"{commit}: appends 0 steps, not one",)


def test_a_rewritten_ledger_line_is_found(campaign_path: Path) -> None:
    git = GitRepo(campaign_path)
    first_events = read_events(campaign_path)
    entry = b'{"kind":"direction_opened","event_id":2,"direction_id":"d1",'
    entry += b'"idea":{"source_task_id":"t-1","idea_id":"i-1"}}\n'
    save_raw_commit(
        git, {"events.jsonl": first_events + build_event_line(2), "ledger/novelty.jsonl": entry}
    )
    rewrite = save_raw_commit(
        git,
        {
            "events.jsonl": first_events + build_event_line(2) + build_event_line(3),
            "ledger/novelty.jsonl": entry.replace(b"d1", b"d2"),
        },
    )
    assert find_repo_problems(git, campaign_id="camp-1") == (
        f"{rewrite}: ledger/novelty.jsonl rewrites what its parent holds",
    )


def test_an_unreadable_log_stops_the_check_at_its_commit(campaign_path: Path) -> None:
    git = GitRepo(campaign_path)
    broken = save_raw_commit(git, {"events.jsonl": read_events(campaign_path) + b"{not json\n"})
    (problem,) = find_repo_problems(git, campaign_id="camp-1")
    assert problem.startswith(f"{broken}: events: line 2")
