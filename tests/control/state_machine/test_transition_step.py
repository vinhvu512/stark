import json
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter

from arf.control.config.merged_file import read_merged_config
from arf.control.repo.campaign import CampaignRepo, create_campaign_repo, open_campaign_repo
from arf.control.repo.consistency import find_repo_problems
from arf.control.repo.git import GitRepo
from arf.control.repo.layout import (
    CAMPAIGN_STATE_FILE,
    EVENT_LOG,
    LEDGER_FILE,
    to_direction_state_path,
)
from arf.control.repo.logs import to_events, to_ledger_entries
from arf.control.repo.step import EventDraft, Step, build_rejected_step
from arf.control.state_machine.campaign_rules import SnapshotChange, build_snapshot_transition
from arf.control.state_machine.snapshot import (
    CampaignSnapshot,
    build_starting_snapshot,
    read_snapshot,
)
from arf.control.state_machine.transition_step import (
    CommittedKillReview,
    KillReviewRefusedError,
    build_transition_step,
    read_transition_step,
)
from arf.control.state_machine.triggers import (
    AllocatorDecision,
    AuditFinding,
    AuditOutcome,
    ConfirmationFailed,
    ContractReady,
    Gate,
    GateDecision,
    KillReviewed,
    LeaderFailed,
    ResourcesAllocated,
    ShortlistApproved,
    ShortlistReady,
    Trigger,
)
from arf.schemas.campaign_events import CampaignEvent, CampaignEventType
from arf.schemas.campaign_state import (
    CampaignStage,
    CampaignState,
    DirectionStage,
    DirectionState,
)
from arf.schemas.ledger import DirectionOpened, KillVerdictRecorded, LedgerEntry
from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.task_types.kill_review import (
    KillReviewOutput,
    KillReviewTrigger,
    KillVerdict,
)
from arf.schemas.tasks.validation import to_result, to_task

from .conftest import REASON, build_direction, build_idea, build_snapshot

MERGED_CONFIG = Path(__file__).resolve().parents[1] / "config" / "merged_config_v1.json"
SAMPLES = resources.files("arf.schemas.tasks") / "samples"
IDEA = json.loads((SAMPLES / "idea_generation" / "result.json").read_bytes())["output"]["ideas"][0]
LEDGER_ADAPTER: TypeAdapter[LedgerEntry] = TypeAdapter(LedgerEntry)
SAVED_AT = datetime(2026, 12, 2, 6, 0, tzinfo=UTC)
REVIEW_REASON = "Tuned accuracy is within the leader's confidence interval"
Campaign = CampaignStage
Direction = DirectionStage
Event = CampaignEventType


def fixed_now() -> datetime:
    return SAVED_AT


@pytest.fixture
def campaign_path(tmp_path: Path) -> Path:
    path = tmp_path / "camp-1"
    config = read_merged_config(MERGED_CONFIG)
    create_campaign_repo(path, campaign_id="camp-1", config=config, now=fixed_now)
    return path


def save_recorded_ideas(repo: CampaignRepo, idea_count: int) -> None:
    """Record the ideas the way the Explore stage will, so directions can open on them."""
    recorded_entries = tuple(
        LEDGER_ADAPTER.validate_json(
            json.dumps(
                {
                    "kind": "idea_recorded",
                    "event_id": 1,
                    "source_task_id": "task-003",
                    "idea": {**IDEA, "idea_id": build_idea(number).idea_id},
                }
            )
        )
        for number in range(1, idea_count + 1)
    )
    draft = EventDraft(event_type=Event.DECISION, reason=REASON, ledger_entries=recorded_entries)
    repo.writer.save_step(Step(events=(draft,)))


def read_sample_fields(task_type: str, file_name: str) -> dict[str, Any]:
    return json.loads((SAMPLES / task_type / file_name).read_bytes())


def build_review(
    task_id: str, direction_id: str, verdict: KillVerdict, **result_edits: Any
) -> tuple[Task, TaskResult]:
    return build_sample_review(
        "kill_review", task_id, direction_id, verdict=verdict, **result_edits
    )


def build_sample_review(
    task_type: str, task_id: str, direction_id: str, **result_edits: Any
) -> tuple[Task, TaskResult]:
    task_fields = read_sample_fields(task_type, "task.json")
    task = to_task(json.dumps({**task_fields, "task_id": task_id, "direction_id": direction_id}))
    result_fields = read_sample_fields(task_type, "result.json")
    verdict = result_edits.pop("verdict", None)
    if verdict is not None:
        result_fields["output"]["verdict"] = verdict
    edited_fields = {**result_fields, "task_id": task_id, **result_edits}
    return task, to_result(json.dumps(edited_fields), task=task)


def save_review(repo: CampaignRepo, session_folder: Path, review: tuple[Task, TaskResult]) -> None:
    session_folder.mkdir(parents=True, exist_ok=True)
    task, task_result = review
    repo.writer.save_result(task, task_result, session_folder)


def save_trigger(
    repo: CampaignRepo, snapshot: CampaignSnapshot, trigger: Trigger
) -> SnapshotChange:
    saved = repo.writer.read_saved_state()
    transition_step = read_transition_step(repo.git, saved, snapshot, trigger)
    assert repo.writer.save_step(transition_step.step).was_saved
    return transition_step.change


def save_triggers(
    repo: CampaignRepo, snapshot: CampaignSnapshot, triggers: tuple[Trigger, ...]
) -> CampaignSnapshot:
    for trigger in triggers:
        snapshot = save_trigger(repo, snapshot, trigger).snapshot
    return snapshot


def build_opening_triggers(idea_count: int) -> tuple[Trigger, ...]:
    return (
        ContractReady(reason="contract ready"),
        GateDecision(reason="go", gate=Gate.G0, is_approved=True),
        ShortlistReady(reason="three ideas cleared the bar"),
        ShortlistApproved(
            reason="approved",
            ideas=tuple(build_idea(number) for number in range(1, idea_count + 1)),
        ),
    )


def save_portfolio(repo: CampaignRepo, idea_count: int) -> CampaignSnapshot:
    save_recorded_ideas(repo, idea_count)
    return save_triggers(repo, build_starting_snapshot(), build_opening_triggers(idea_count))


def build_state(
    direction_id: str,
    stage: Direction,
    visits: tuple[tuple[Direction, int], ...],
) -> DirectionState:
    return DirectionState(
        direction_id=direction_id,
        idea=build_idea(int(direction_id.removeprefix("d"))),
        stage=stage,
        visits=visits,
    )


def read_head_logs(
    repo: CampaignRepo,
) -> tuple[tuple[CampaignEvent, ...], tuple[LedgerEntry, ...]]:
    head = repo.git.read_head()
    events = to_events(repo.git.read_file_at(head, EVENT_LOG) or b"")
    return events, to_ledger_entries(repo.git.read_file_at(head, LEDGER_FILE) or b"")


EXPECTED_SNAPSHOT = CampaignSnapshot(
    campaign=CampaignState(
        stage=Campaign.PORTFOLIO,
        visits=(
            (Campaign.INTAKE, 1),
            (Campaign.AWAITING_G0, 1),
            (Campaign.EXPLORE, 1),
            (Campaign.AWAITING_G1, 1),
            (Campaign.PORTFOLIO, 1),
        ),
    ),
    directions=(
        build_state(
            "d001",
            Direction.SUBSET,
            ((Direction.PROPOSED, 1), (Direction.PROBE, 1), (Direction.SUBSET, 1)),
        ),
        build_state(
            "d002",
            Direction.SUBSET,
            ((Direction.PROPOSED, 1), (Direction.PROBE, 1), (Direction.SUBSET, 1)),
        ),
        build_state(
            "d003",
            Direction.KILLED,
            (
                (Direction.PROPOSED, 1),
                (Direction.PROBE, 2),
                (Direction.PAUSED, 2),
                (Direction.KILLED, 1),
            ),
        ),
    ),
)


def test_a_campaign_saved_transition_by_transition_replays_with_no_repo_problems(
    campaign_path: Path, tmp_path: Path
) -> None:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        snapshot = save_portfolio(repo, 3)
        snapshot = save_triggers(
            repo,
            snapshot,
            (
                *(ResourcesAllocated(reason="slots", direction_id=f"d00{n}") for n in (1, 2, 3)),
                AllocatorDecision(
                    reason="top two",
                    level=Direction.PROBE,
                    promoted=frozenset({"d001", "d002"}),
                    paused=frozenset({"d003"}),
                ),
                LeaderFailed(reason="the leader broke", direction_ids=frozenset({"d003"})),
                AllocatorDecision(
                    reason="still behind",
                    level=Direction.PROBE,
                    promoted=frozenset(),
                    paused=frozenset({"d003"}),
                ),
            ),
        )
        for task_id, verdict in (("rev1", KillVerdict.KEEP), ("rev2", KillVerdict.KILL)):
            save_review(repo, tmp_path / task_id, build_review(task_id, "d003", verdict))
            reviewed = KillReviewed(
                direction_id="d003",
                review_task_id=task_id,
                review_trigger=KillReviewTrigger.NOT_PROMOTED,
            )
            snapshot = save_trigger(repo, snapshot, reviewed).snapshot
        replayed = read_snapshot(repo.git, repo.git.read_head())
    assert find_repo_problems(GitRepo(campaign_path), campaign_id="camp-1") == ()
    assert replayed == snapshot == EXPECTED_SNAPSHOT


def test_opening_directions_writes_their_state_files_and_ledger_entries(
    campaign_path: Path,
) -> None:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        snapshot = save_portfolio(repo, 2)
        events, ledger_entries = read_head_logs(repo)
        tracked_paths = repo.git.read_tracked_paths(repo.git.read_head())
    approval, *openings = events[-3:]
    assert approval.event_type is Event.GATE
    assert [(event.event_type, event.direction_id) for event in openings] == [
        (Event.DECISION, "d001"),
        (Event.DECISION, "d002"),
    ]
    assert all(
        event.transition is not None and event.transition.from_state is None for event in openings
    )
    opened = [entry for entry in ledger_entries if isinstance(entry, DirectionOpened)]
    assert [(entry.direction_id, entry.idea, entry.event_id) for entry in opened] == [
        ("d001", build_idea(1), openings[0].event_id),
        ("d002", build_idea(2), openings[1].event_id),
    ]
    assert {CAMPAIGN_STATE_FILE, to_direction_state_path("d002")} <= tracked_paths
    assert [state.stage for state in snapshot.directions] == [Direction.PROPOSED] * 2


def test_a_kill_cites_the_accepted_review_and_records_its_verdict(
    campaign_path: Path, tmp_path: Path
) -> None:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        snapshot = save_portfolio(repo, 1)
        save_review(repo, tmp_path / "rev1", build_review("rev1", "d001", KillVerdict.KILL))
        accepted_id = len(repo.writer.read_saved_state().events)
        reviewed = KillReviewed(
            direction_id="d001",
            review_task_id="rev1",
            review_trigger=KillReviewTrigger.REFUTATION_FOUND,
        )
        save_trigger(repo, snapshot, reviewed)
        events, ledger_entries = read_head_logs(repo)
    kill = events[-1]
    assert kill.event_type is Event.KILL
    assert kill.parent_id == accepted_id
    assert kill.reason is not None
    assert kill.reason.endswith(REVIEW_REASON + ", so the probe does not refute the idea.")
    assert [evidence.kind for evidence in kill.evidence] == ["run", "citation"]
    verdict = ledger_entries[-1]
    assert isinstance(verdict, KillVerdictRecorded)
    assert (verdict.event_id, verdict.verdict, verdict.trigger) == (
        kill.event_id,
        KillVerdict.KILL,
        KillReviewTrigger.REFUTATION_FOUND,
    )
    assert verdict.reason.startswith(REVIEW_REASON)
    assert verdict.evidence == kill.evidence


def test_a_keep_outside_confirm_is_a_decision_that_moves_nothing(
    campaign_path: Path, tmp_path: Path
) -> None:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        snapshot = save_portfolio(repo, 1)
        save_review(repo, tmp_path / "rev1", build_review("rev1", "d001", KillVerdict.KEEP))
        head = repo.git.read_head()
        reviewed = KillReviewed(
            direction_id="d001",
            review_task_id="rev1",
            review_trigger=KillReviewTrigger.NOT_PROMOTED,
        )
        change = save_trigger(repo, snapshot, reviewed)
        events, ledger_entries = read_head_logs(repo)
        changed_paths = repo.git.read_tracked_paths(
            repo.git.read_head()
        ) - repo.git.read_tracked_paths(head)
    assert change.snapshot == snapshot
    assert (events[-1].event_type, events[-1].transition) == (Event.DECISION, None)
    assert isinstance(ledger_entries[-1], KillVerdictRecorded)
    assert ledger_entries[-1].verdict is KillVerdict.KEEP
    assert changed_paths == frozenset()


def test_saving_the_same_change_twice_writes_nothing(campaign_path: Path) -> None:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        saved = repo.writer.read_saved_state()
        transition_step = read_transition_step(
            repo.git, saved, build_starting_snapshot(), ContractReady(reason="ready")
        )
        first = repo.writer.save_step(transition_step.step)
        second = repo.writer.save_step(transition_step.step)
    assert first.was_saved
    assert not second.was_saved
    assert second.commit == first.commit


def test_saving_a_pause_resume_pause_writes_three_distinct_steps(campaign_path: Path) -> None:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        snapshot = save_portfolio(repo, 1)
        pause = AllocatorDecision(
            reason="behind", level=Direction.PROBE, promoted=frozenset(), paused=frozenset({"d001"})
        )
        resume = LeaderFailed(reason="leader broke", direction_ids=frozenset({"d001"}))
        allocated = ResourcesAllocated(reason="slots", direction_id="d001")
        snapshot = save_triggers(repo, snapshot, (allocated, pause, resume, pause))
        events, _ = read_head_logs(repo)
    assert [event.event_type for event in events[-3:]] == [Event.PAUSE, Event.RESUME, Event.PAUSE]
    assert len({event.step_sha256 for event in events[-3:]}) == 3
    assert dict(snapshot.directions[0].visits) == {
        Direction.PROPOSED: 1,
        Direction.PROBE: 2,
        Direction.PAUSED: 2,
    }


@pytest.mark.parametrize(
    ("save_cited_result", "message"),
    [
        (None, "kill review rev1: no committed result"),
        ("rejected", "kill review rev1: result_rejected with status success, not an accepted"),
        ("failed", "kill review rev1: result_accepted with status timeout, not an accepted"),
        ("other_direction", "kill review rev1: reviews d002, not d001"),
        ("other_type", "tasks/rev1/result.json: not a kill review"),
    ],
)
def test_a_kill_review_without_an_accepted_kill_review_result_for_it_is_refused(
    campaign_path: Path, tmp_path: Path, save_cited_result: str | None, message: str
) -> None:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        snapshot = save_portfolio(repo, 2)
        save_cited_review(repo, tmp_path, save_cited_result)
        head = repo.git.read_head()
        reviewed = KillReviewed(
            direction_id="d001",
            review_task_id="rev1",
            review_trigger=KillReviewTrigger.NOT_PROMOTED,
        )
        with pytest.raises(KillReviewRefusedError, match=message):
            read_transition_step(repo.git, repo.writer.read_saved_state(), snapshot, reviewed)
        assert repo.git.read_head() == head


def save_cited_review(repo: CampaignRepo, tmp_path: Path, save_cited_result: str | None) -> None:
    session_folder = tmp_path / "rev1"
    match save_cited_result:
        case None:
            return
        case "rejected":
            task, task_result = build_review("rev1", "d001", KillVerdict.KILL)
            repo.writer.save_step(build_rejected_step(task, task_result, reason="test"))
        case "failed":
            failed = build_review(
                "rev1",
                "d001",
                KillVerdict.KILL,
                status="timeout",
                output=None,
                failure_reason="ran out of time",
                failure_kind="limit_reached",
            )
            save_review(repo, session_folder, failed)
        case "other_direction":
            save_review(repo, session_folder, build_review("rev1", "d002", KillVerdict.KILL))
        case "other_type":
            save_review(
                repo, session_folder, build_sample_review("refutation_scan", "rev1", "d001")
            )
        case _:
            raise ValueError(f"unhandled {save_cited_result!r}")


KILL_OUTPUT = KillReviewOutput.model_validate_json(
    json.dumps({**read_sample_fields("kill_review", "result.json")["output"], "verdict": "kill"})
)


def build_review_of(direction_id: str, verdict: KillVerdict) -> CommittedKillReview:
    trigger = KillReviewed(
        direction_id=direction_id,
        review_task_id="rev1",
        review_trigger=KillReviewTrigger.CONFIRMATION_FAILED,
    )
    review = KILL_OUTPUT.model_copy(update={"verdict": verdict})
    return CommittedKillReview(trigger=trigger, accepted_event_id=7, review=review)


@pytest.mark.parametrize(
    ("snapshot", "trigger", "expected_events"),
    [
        (build_starting_snapshot(), ContractReady(reason=REASON), [(Event.DECISION, None, True)]),
        (
            build_snapshot(Campaign.AWAITING_G0),
            GateDecision(reason=REASON, gate=Gate.G0, is_approved=False),
            [(Event.GATE, None, True)],
        ),
        (
            build_snapshot(Campaign.PORTFOLIO, build_direction("d001", Direction.PROPOSED)),
            ResourcesAllocated(reason=REASON, direction_id="d001"),
            [(Event.PROMOTION, "d001", True)],
        ),
        (
            build_snapshot(Campaign.PORTFOLIO, build_direction("d001", Direction.FULL)),
            AllocatorDecision(
                reason=REASON,
                level=Direction.FULL,
                promoted=frozenset(),
                paused=frozenset({"d001"}),
            ),
            [(Event.PAUSE, "d001", True)],
        ),
        (
            build_snapshot(Campaign.PORTFOLIO, build_direction("d001", Direction.PAUSED)),
            LeaderFailed(reason=REASON, direction_ids=frozenset({"d001"})),
            [(Event.RESUME, "d001", True)],
        ),
        (
            build_snapshot(Campaign.PORTFOLIO, build_direction("d001", Direction.CONFIRM)),
            ConfirmationFailed(reason=REASON, direction_id="d001"),
            [(Event.DECISION, "d001", False)],
        ),
        (
            build_snapshot(Campaign.AUDIT, build_direction("d001", Direction.WON)),
            AuditFinding(reason=REASON, kind=AuditOutcome.RERUN),
            [(Event.DECISION, None, True), (Event.DECISION, "d001", True)],
        ),
    ],
)
def test_each_change_kind_is_saved_as_its_event_type(
    snapshot: CampaignSnapshot,
    trigger: Trigger,
    expected_events: list[tuple[Event, str | None, bool]],
) -> None:
    change = build_snapshot_transition(snapshot, trigger)
    step = build_transition_step(change)
    assert [
        (draft.event_type, draft.direction_id, draft.transition is not None)
        for draft in step.events
    ] == expected_events
    assert all(draft.reason == REASON for draft in step.events)
    assert len(step.files) == sum(has_transition for _, _, has_transition in expected_events)


def test_killing_the_winner_saves_the_campaign_move_and_the_kill_with_its_verdict() -> None:
    snapshot = build_snapshot(Campaign.WRITING, build_direction("d001", Direction.WON))
    kill_review = build_review_of("d001", KillVerdict.KILL)
    change = build_snapshot_transition(snapshot, kill_review.trigger, verdict=KillVerdict.KILL)
    campaign_move, kill = build_transition_step(change, kill_review=kill_review).events
    assert (campaign_move.event_type, campaign_move.ledger_entries) == (Event.DECISION, ())
    assert campaign_move.parent_id is None
    assert (kill.event_type, kill.parent_id, kill.evidence) == (Event.KILL, 7, KILL_OUTPUT.evidence)
    assert [entry.kind for entry in kill.ledger_entries] == ["kill_verdict"]


def test_a_keep_in_confirm_pauses_and_records_the_keep() -> None:
    snapshot = build_snapshot(Campaign.PORTFOLIO, build_direction("d001", Direction.CONFIRM))
    kill_review = build_review_of("d001", KillVerdict.KEEP)
    change = build_snapshot_transition(snapshot, kill_review.trigger, verdict=KillVerdict.KEEP)
    (pause,) = build_transition_step(change, kill_review=kill_review).events
    assert pause.event_type is Event.PAUSE
    assert pause.transition is not None and pause.transition.paused_at is Direction.CONFIRM
    (verdict,) = pause.ledger_entries
    assert isinstance(verdict, KillVerdictRecorded) and verdict.verdict is KillVerdict.KEEP


def test_a_kill_review_change_needs_the_review_it_cites() -> None:
    snapshot = build_snapshot(Campaign.PORTFOLIO, build_direction("d001", Direction.PAUSED))
    kill_review = build_review_of("d001", KillVerdict.KILL)
    change = build_snapshot_transition(snapshot, kill_review.trigger, verdict=KillVerdict.KILL)
    with pytest.raises(ValueError, match="give exactly the review the trigger cites"):
        build_transition_step(change)
    other_change = build_snapshot_transition(
        build_starting_snapshot(), ContractReady(reason=REASON)
    )
    with pytest.raises(ValueError, match="give exactly the review the trigger cites"):
        build_transition_step(other_change, kill_review=kill_review)


def test_a_change_that_does_not_follow_the_reviews_verdict_is_refused() -> None:
    snapshot = build_snapshot(Campaign.PORTFOLIO, build_direction("d001", Direction.PAUSED))
    kill_review = build_review_of("d001", KillVerdict.KEEP)
    change = build_snapshot_transition(snapshot, kill_review.trigger, verdict=KillVerdict.KILL)
    with pytest.raises(ValueError, match="does not follow a keep verdict"):
        build_transition_step(change, kill_review=kill_review)
