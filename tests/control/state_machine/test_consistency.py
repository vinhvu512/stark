import dataclasses
import json
from pathlib import Path

import pytest

from arf.control.repo.campaign import CampaignRepo, open_campaign_repo
from arf.control.repo.git import GitRepo
from arf.control.repo.layout import CAMPAIGN_STATE_FILE, EVENT_LOG
from arf.control.repo.step import EventDraft, RepoFile, Step
from arf.control.state_machine.campaign_rules import build_snapshot_transition
from arf.control.state_machine.consistency import find_state_problems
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
from arf.schemas.campaign_events import CampaignEventType
from arf.schemas.campaign_state import (
    CampaignStage,
    CampaignState,
    Transition,
    TransitionLevel,
)
from arf.schemas.tasks.task_types.kill_review import (
    KillReviewOutput,
    KillReviewTrigger,
    KillVerdict,
)

from .fake_campaign import SAMPLES, build_idea, fixed_now, save_new_campaign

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


@pytest.fixture
def campaign_path(tmp_path: Path) -> Path:
    """A new campaign with one recorded idea."""
    path = tmp_path / "camp-1"
    save_new_campaign(path, 1)
    return path


def save_opened_direction(repo: CampaignRepo) -> CampaignSnapshot:
    """Save the transitions up to G1, which opens d001 on the recorded idea."""
    snapshot = build_starting_snapshot()
    for trigger in (
        ContractReady(reason="ready"),
        GateDecision(reason="go", gate=Gate.G0, is_approved=True),
        ShortlistReady(reason="one idea"),
        ShortlistApproved(reason="approved", ideas=(build_idea(1),)),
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


def save_campaign_step(campaign_path: Path, step: Step) -> str:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        return repo.writer.save_step(step).commit


def test_transitions_saved_with_their_state_files_have_no_problems(campaign_path: Path) -> None:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        repo.writer.save_step(build_kill_step(save_opened_direction(repo)))
    assert find_state_problems(GitRepo(campaign_path)) == ()


def test_a_state_file_changed_without_a_transition_event_is_found(campaign_path: Path) -> None:
    state_file = RepoFile(CAMPAIGN_STATE_FILE, to_state_file_content(AWAITING_G0))
    draft = EventDraft(event_type=CampaignEventType.DECISION, reason="moved by hand")
    commit = save_campaign_step(campaign_path, Step(files=(state_file,), events=(draft,)))
    assert find_state_problems(GitRepo(campaign_path)) == (
        f"{commit}: ['{CAMPAIGN_STATE_FILE}'] changed without a transition event",
        f"{commit}: {MISMATCH}",
    )


def test_a_state_file_unlike_the_replay_is_found(campaign_path: Path) -> None:
    other_campaign = CampaignState(
        stage=CampaignStage.EXPLORE,
        visits=((CampaignStage.INTAKE, 1), (CampaignStage.EXPLORE, 1)),
    )
    state_file = RepoFile(CAMPAIGN_STATE_FILE, to_state_file_content(other_campaign))
    draft = EventDraft(
        event_type=CampaignEventType.DECISION, reason="ready", transition=CONTRACT_READY
    )
    commit = save_campaign_step(campaign_path, Step(files=(state_file,), events=(draft,)))
    assert find_state_problems(GitRepo(campaign_path)) == (f"{commit}: {MISMATCH}",)


def test_a_transition_without_its_state_file_is_found(campaign_path: Path) -> None:
    draft = EventDraft(
        event_type=CampaignEventType.DECISION, reason="ready", transition=CONTRACT_READY
    )
    commit = save_campaign_step(campaign_path, Step(events=(draft,)))
    assert find_state_problems(GitRepo(campaign_path)) == (f"{commit}: {MISMATCH}",)


def test_a_kill_without_a_ledger_verdict_is_found(campaign_path: Path) -> None:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        kill_step = build_kill_step(save_opened_direction(repo))
        (kill,) = kill_step.events
        unrecorded_kill = dataclasses.replace(kill, ledger_entries=())
        commit = repo.writer.save_step(dataclasses.replace(kill_step, events=(unrecorded_kill,)))
    assert find_state_problems(GitRepo(campaign_path)) == (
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
    assert find_state_problems(GitRepo(campaign_path)) == (
        f"{commit}: direction d001: the Ledger kills it, the events do not",
    )


def test_a_commit_whose_event_log_cannot_be_read_stops_the_check(campaign_path: Path) -> None:
    git = GitRepo(campaign_path)
    (campaign_path / EVENT_LOG).write_bytes(b"{not json\n")
    git.stage_paths((EVENT_LOG,))
    broken = git.save_commit("broken log")
    (problem,) = find_state_problems(git)
    assert problem.startswith(f"{broken}: events: line 1")
