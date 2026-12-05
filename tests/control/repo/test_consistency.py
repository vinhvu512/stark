import dataclasses
import hashlib
import json
from pathlib import Path

from arf.control.repo.campaign import CampaignRepo, open_campaign_repo
from arf.control.repo.consistency import find_repo_problems
from arf.control.repo.git import GitRepo
from arf.control.repo.layout import CAMPAIGN_STATE_FILE
from arf.control.repo.logs import LEDGER_ADAPTER, to_jsonl_line
from arf.control.repo.step import EventDraft, RepoFile, Step
from arf.control.state_machine.campaign_rules import build_snapshot_transition
from arf.control.state_machine.snapshot import (
    CampaignSnapshot,
    build_starting_snapshot,
    to_state_file_content,
)
from arf.control.state_machine.transition_step import CommittedKillReview, build_transition_step
from arf.control.state_machine.triggers import (
    ContractReady,
    Gate,
    GateDecision,
    KillReviewed,
    ShortlistApproved,
    ShortlistReady,
)
from arf.schemas.campaign_events import CampaignEvent, CampaignEventType, OutputFile
from arf.schemas.campaign_state import (
    CampaignStage,
    CampaignState,
    Transition,
    TransitionLevel,
)
from arf.schemas.ledger import IdeaKey
from arf.schemas.tasks.task_types.kill_review import (
    KillReviewOutput,
    KillReviewTrigger,
    KillVerdict,
)

from .conftest import SAMPLES, fixed_now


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


IDEA_KEY = IdeaKey(source_task_id="task-003", idea_id="idea-01")
IDEA = json.loads((SAMPLES / "idea_generation" / "result.json").read_bytes())["output"]["ideas"][0]
KILL_REVIEW = json.loads((SAMPLES / "kill_review" / "result.json").read_bytes())["output"]
KILL_OUTPUT = KillReviewOutput.model_validate_json(json.dumps({**KILL_REVIEW, "verdict": "kill"}))
CONTRACT_READY = Transition(
    level=TransitionLevel.CAMPAIGN,
    from_state=CampaignStage.INTAKE,
    to_state=CampaignStage.AWAITING_G0,
)
AWAITING_G0 = CampaignState(
    stage=CampaignStage.AWAITING_G0,
    visits=((CampaignStage.INTAKE, 1), (CampaignStage.AWAITING_G0, 1)),
)
MISMATCH = f"{CAMPAIGN_STATE_FILE}: does not match the replayed transitions"


def save_opened_direction(repo: CampaignRepo) -> CampaignSnapshot:
    """Record one idea and save the transitions up to G1, which opens d001 on it."""
    recorded = {"kind": "idea_recorded", "event_id": 1, "source_task_id": "task-003", "idea": IDEA}
    recorded_draft = EventDraft(
        event_type=CampaignEventType.DECISION,
        reason="explored",
        ledger_entries=(LEDGER_ADAPTER.validate_json(json.dumps(recorded)),),
    )
    repo.writer.save_step(Step(events=(recorded_draft,)))
    snapshot = build_starting_snapshot()
    for trigger in (
        ContractReady(reason="ready"),
        GateDecision(reason="go", gate=Gate.G0, is_approved=True),
        ShortlistReady(reason="one idea"),
        ShortlistApproved(reason="approved", ideas=(IDEA_KEY,)),
    ):
        change = build_snapshot_transition(snapshot, trigger)
        repo.writer.save_step(build_transition_step(change))
        snapshot = change.snapshot
    return snapshot


def build_kill_step(snapshot: CampaignSnapshot) -> Step:
    reviewed = KillReviewed(
        direction_id="d001", review_task_id="rev1", review_trigger=KillReviewTrigger.NOT_PROMOTED
    )
    kill_review = CommittedKillReview(trigger=reviewed, accepted_event_id=1, review=KILL_OUTPUT)
    change = build_snapshot_transition(snapshot, reviewed, verdict=KillVerdict.KILL)
    return build_transition_step(change, kill_review=kill_review)


def test_transitions_saved_with_their_state_files_have_no_problems(campaign_path: Path) -> None:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        repo.writer.save_step(build_kill_step(save_opened_direction(repo)))
    assert find_repo_problems(GitRepo(campaign_path), campaign_id="camp-1") == ()


def test_a_state_file_changed_without_a_transition_event_is_found(campaign_path: Path) -> None:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        state_file = RepoFile(CAMPAIGN_STATE_FILE, to_state_file_content(AWAITING_G0))
        draft = EventDraft(event_type=CampaignEventType.DECISION, reason="moved by hand")
        commit = repo.writer.save_step(Step(files=(state_file,), events=(draft,))).commit
    assert find_repo_problems(GitRepo(campaign_path), campaign_id="camp-1") == (
        f"{commit}: ['{CAMPAIGN_STATE_FILE}'] changed without a transition event",
        f"{commit}: {MISMATCH}",
    )


def test_a_state_file_unlike_the_replay_is_found(campaign_path: Path) -> None:
    other_campaign = CampaignState(
        stage=CampaignStage.EXPLORE,
        visits=((CampaignStage.INTAKE, 1), (CampaignStage.EXPLORE, 1)),
    )
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        state_file = RepoFile(CAMPAIGN_STATE_FILE, to_state_file_content(other_campaign))
        draft = EventDraft(
            event_type=CampaignEventType.DECISION, reason="ready", transition=CONTRACT_READY
        )
        commit = repo.writer.save_step(Step(files=(state_file,), events=(draft,))).commit
    assert find_repo_problems(GitRepo(campaign_path), campaign_id="camp-1") == (
        f"{commit}: {MISMATCH}",
    )


def test_a_transition_without_its_state_file_is_found(campaign_path: Path) -> None:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        draft = EventDraft(
            event_type=CampaignEventType.DECISION, reason="ready", transition=CONTRACT_READY
        )
        commit = repo.writer.save_step(Step(events=(draft,))).commit
    assert find_repo_problems(GitRepo(campaign_path), campaign_id="camp-1") == (
        f"{commit}: {MISMATCH}",
    )


def test_a_kill_without_a_ledger_verdict_is_found(campaign_path: Path) -> None:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        kill_step = build_kill_step(save_opened_direction(repo))
        (kill,) = kill_step.events
        unrecorded_kill = dataclasses.replace(kill, ledger_entries=())
        commit = repo.writer.save_step(dataclasses.replace(kill_step, events=(unrecorded_kill,)))
    assert find_repo_problems(GitRepo(campaign_path), campaign_id="camp-1") == (
        f"{commit.commit}: direction d001: killed without a Ledger kill verdict",
    )


def test_a_ledger_kill_verdict_without_a_kill_is_found(campaign_path: Path) -> None:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        (kill,) = build_kill_step(save_opened_direction(repo)).events
        draft = EventDraft(
            event_type=CampaignEventType.DECISION,
            reason="verdict only",
            ledger_entries=kill.ledger_entries,
        )
        commit = repo.writer.save_step(Step(events=(draft,))).commit
    assert find_repo_problems(GitRepo(campaign_path), campaign_id="camp-1") == (
        f"{commit}: direction d001: the Ledger kills it, the events do not",
    )
