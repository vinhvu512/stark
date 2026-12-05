import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from arf.control.repo.campaign import open_campaign_repo
from arf.control.repo.git import GitRepo
from arf.control.repo.layout import LEDGER_FILE
from arf.control.repo.logs import to_ledger_entries
from arf.control.repo.step import Step
from arf.control.repo.writer import RepoWriter, SavedStep
from arf.control.state_machine.loop import (
    ResultSaver,
    TransitionNotSavedError,
    TriggerScopeError,
    save_next_transition,
)
from arf.control.state_machine.open_steps import OpenStep, StepKind, StepScope
from arf.control.state_machine.snapshot import CampaignSnapshot, read_state_files
from arf.control.state_machine.triggers import (
    AllocatorDecision,
    AuditOutcome,
    BudgetSpent,
    Gate,
    GateDecision,
    KillReviewed,
    LeaderFailed,
    ResourcesAllocated,
    ShortlistApproved,
    Trigger,
)
from arf.schemas.campaign_events import CampaignEvent, CampaignEventType
from arf.schemas.campaign_state import LADDER_STAGES, CampaignStage, DirectionStage, Transition
from arf.schemas.ledger import KillVerdictRecorded
from arf.schemas.tasks.task import TaskType
from arf.schemas.tasks.task_types.kill_review import KillReviewTrigger
from arf.schemas.tasks.validation import to_result

from .fake_campaign import (
    DEFAULT_SLOT_COUNTS,
    CampaignPolicy,
    FakeJudge,
    FakeLauncher,
    FinishedCampaign,
    build_idea,
    build_task,
    find_campaign_problems,
    fixed_now,
    save_fake_campaign,
    save_new_campaign,
    save_new_fake_campaign,
)

Campaign = CampaignStage
Direction = DirectionStage
Event = CampaignEventType
REFUSED_STEP = "portfolio-v1-d002-proposed-v1"
CONFIRM_STEP = "portfolio-v1-d001-confirm-v1"


@pytest.fixture(scope="module")
def rerun_campaign(tmp_path_factory: pytest.TempPathFactory) -> FinishedCampaign:
    """One direction wins, the audit asks for new runs once, then the paper is submitted."""
    policy = CampaignPolicy(audit_outcomes=(AuditOutcome.RERUN,))
    return save_new_fake_campaign(tmp_path_factory.mktemp("rerun") / "camp-1", policy)


@pytest.fixture(scope="module")
def stopped_campaign(tmp_path_factory: pytest.TempPathFactory) -> FinishedCampaign:
    """No direction leads, so the only one is paused, reviewed and killed."""
    policy = CampaignPolicy(leader_id="none")
    return save_new_fake_campaign(tmp_path_factory.mktemp("stopped") / "camp-1", policy)


def to_moves(events: tuple[CampaignEvent, ...]) -> list[tuple[str | None, Transition | None]]:
    return [(event.direction_id, event.transition) for event in events if event.step is not None]


def to_stage_moves(events: tuple[CampaignEvent, ...]) -> list[tuple[str, str]]:
    return [
        (str(event.transition.from_state), str(event.transition.to_state))
        for event in events
        if event.transition is not None and event.transition.from_state is not None
    ]


def read_head_state_files(path: Path) -> dict[str, bytes]:
    git = GitRepo(path)
    return read_state_files(git, git.read_head())


def test_a_campaign_goes_from_intake_to_submitted_with_no_repo_problem(
    rerun_campaign: FinishedCampaign,
) -> None:
    snapshot = rerun_campaign.snapshot
    assert snapshot.campaign.stage is Campaign.SUBMITTED
    assert [(state.direction_id, state.stage) for state in snapshot.directions] == [
        ("d001", Direction.WON)
    ]
    assert dict(snapshot.campaign.visits)[Campaign.WRITING] == 2
    assert find_campaign_problems(rerun_campaign.path) == ()


def test_an_audit_rerun_confirms_the_winner_again_and_returns_to_writing(
    rerun_campaign: FinishedCampaign,
) -> None:
    moves = to_stage_moves(rerun_campaign.events)
    rerun_index = moves.index(("audit", "portfolio"))
    assert moves[rerun_index:] == [
        ("audit", "portfolio"),
        ("won", "confirm"),
        ("portfolio", "writing"),
        ("confirm", "won"),
        ("writing", "audit"),
        ("audit", "awaiting_g2"),
        ("awaiting_g2", "submitted"),
    ]
    confirm_task_ids = [
        task_id for task_id in rerun_campaign.asked_task_ids if "-confirm-" in task_id
    ]
    assert confirm_task_ids == [f"{CONFIRM_STEP}-s1-a1", "portfolio-v2-d001-confirm-v2-s1-a1"]


def test_a_campaign_whose_directions_are_all_killed_stops(
    stopped_campaign: FinishedCampaign,
) -> None:
    snapshot = stopped_campaign.snapshot
    assert snapshot.campaign.stage is Campaign.STOPPED
    assert [state.stage for state in snapshot.directions] == [Direction.KILLED]
    review_task_id = "d001-paused-v1-review-s1-a1"
    accepted = next(event for event in stopped_campaign.events if event.task_id == review_task_id)
    kill = next(event for event in stopped_campaign.events if event.event_type is Event.KILL)
    assert (kill.parent_id, kill.step) == (accepted.event_id, "d001-paused-v1-review")
    ledger = to_ledger_entries((stopped_campaign.path / LEDGER_FILE).read_bytes())
    assert isinstance(ledger[-1], KillVerdictRecorded)
    assert find_campaign_problems(stopped_campaign.path) == ()


def test_two_fresh_repos_driven_alike_end_with_the_same_state_and_moves(
    stopped_campaign: FinishedCampaign, tmp_path: Path
) -> None:
    again = save_new_fake_campaign(tmp_path / "camp-1", CampaignPolicy(leader_id="none"))
    assert read_head_state_files(again.path) == read_head_state_files(stopped_campaign.path)
    assert [event.event_type for event in again.events] == [
        event.event_type for event in stopped_campaign.events
    ]
    assert to_moves(again.events) == to_moves(stopped_campaign.events)
    assert again.asked_task_ids == stopped_campaign.asked_task_ids
    assert again.transition_count == stopped_campaign.transition_count == 8


def test_a_refused_direction_trigger_is_recorded_once_and_the_campaign_still_finishes(
    tmp_path: Path,
) -> None:
    policy = CampaignPolicy(idea_count=2, misfired_ids=frozenset({"d002"}))
    finished = save_new_fake_campaign(tmp_path / "camp-1", policy)
    refusals = [event for event in finished.events if event.step == REFUSED_STEP]
    assert len(refusals) == 1
    assert (refusals[0].event_type, refusals[0].direction_id, refusals[0].transition) == (
        Event.DECISION,
        None,
        None,
    )
    assert (refusals[0].reason or "").startswith("ConfirmationHeld refused: proposed does not")
    assert finished.asked_task_ids.count(f"{REFUSED_STEP}-s1-a1") == 1
    assert finished.snapshot.campaign.stage is Campaign.SUBMITTED
    assert [state.stage for state in finished.snapshot.directions] == [
        Direction.WON,
        Direction.PROPOSED,
    ]


def test_a_confirm_slot_that_fails_every_retry_pauses_the_direction(tmp_path: Path) -> None:
    attempt_ids = [f"{CONFIRM_STEP}-s1-a{attempt}" for attempt in (1, 2, 3)]
    policy = CampaignPolicy()
    save_new_campaign(tmp_path / "camp-1", policy.idea_count)
    launcher = FakeLauncher(
        policy, tmp_path / "sessions", statuses=dict.fromkeys(attempt_ids, "timeout")
    )
    with open_campaign_repo(tmp_path / "camp-1", now=fixed_now) as repo:
        while save_next_transition(repo, launcher, FakeJudge(policy)):
            pass
        events = repo.writer.read_saved_state().events
    assert [task_id for task_id in launcher.asked_task_ids if "confirm" in task_id] == attempt_ids
    pause = events[-1]
    assert (pause.event_type, pause.step, pause.transition and pause.transition.paused_at) == (
        Event.PAUSE,
        CONFIRM_STEP,
        Direction.CONFIRM,
    )
    assert pause.reason == f"slot 1 of {CONFIRM_STEP} failed 3 attempts"


@dataclass(frozen=True)
class FixedJudge(FakeJudge):
    """Gives `trigger` for every step, whatever the step is about."""

    trigger: Trigger

    def build_trigger(
        self,
        open_step: OpenStep,
        snapshot: CampaignSnapshot,
        events: tuple[CampaignEvent, ...],
    ) -> Trigger | None:
        return self.trigger


def test_a_trigger_outside_a_campaign_step_scope_is_raised_and_writes_nothing(
    tmp_path: Path,
) -> None:
    policy = CampaignPolicy()
    save_new_campaign(tmp_path / "camp-1", policy.idea_count)
    launcher = FakeLauncher(policy, tmp_path / "sessions")
    judge = FixedJudge(policy, ResourcesAllocated(reason="slots", direction_id="d001"))
    with open_campaign_repo(tmp_path / "camp-1", now=fixed_now) as repo:
        head = repo.git.read_head()
        with pytest.raises(TriggerScopeError):
            save_next_transition(repo, launcher, judge)
        assert repo.git.read_head() == head


def test_a_refused_trigger_of_a_campaign_step_is_recorded_once_and_leaves_the_step_open(
    tmp_path: Path,
) -> None:
    policy = CampaignPolicy()
    save_new_campaign(tmp_path / "camp-1", policy.idea_count)
    launcher = FakeLauncher(policy, tmp_path / "sessions")
    judge = FixedJudge(policy, GateDecision(reason="go", gate=Gate.G2, is_approved=True))
    with open_campaign_repo(tmp_path / "camp-1", now=fixed_now) as repo:
        assert save_next_transition(repo, launcher, judge)
        head = repo.git.read_head()
        assert not save_next_transition(repo, launcher, judge)
        assert repo.git.read_head() == head
        refusal = repo.writer.read_saved_state().events[-1]
    assert (refusal.event_type, refusal.step, refusal.transition) == (Event.DECISION, None, None)
    assert (refusal.reason or "").startswith("intake-v1: GateDecision refused: intake does not")


@dataclass(frozen=True)
class UnrecordedIdeaJudge(FakeJudge):
    """Approves at G1 an idea the Explore stage never recorded."""

    def build_gate_trigger(self, stage: CampaignStage) -> Trigger:
        if stage is not Campaign.AWAITING_G1:
            return super().build_gate_trigger(stage)
        return ShortlistApproved(reason="approved", ideas=(build_idea(2),))


def test_a_refused_gate_decision_is_not_repeated_after_a_restart(tmp_path: Path) -> None:
    policy = CampaignPolicy()
    save_new_campaign(tmp_path / "camp-1", policy.idea_count)
    judge = UnrecordedIdeaJudge(policy)
    first = save_fake_campaign_with(tmp_path / "camp-1", policy, judge)
    restarted = save_fake_campaign_with(tmp_path / "camp-1", policy, judge)
    refusals = [event for event in restarted.events if "refused" in (event.reason or "")]
    assert [(event.step, (event.reason or "").split(" refused")[0]) for event in refusals] == [
        (None, "awaiting_g1-v1: ShortlistApproved")
    ]
    assert (first.transition_count, restarted.transition_count) == (4, 0)
    assert restarted.snapshot.campaign.stage is Campaign.AWAITING_G1


def test_a_transition_the_writer_reports_as_already_saved_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def save_nothing(writer: RepoWriter, step: Step) -> SavedStep:
        return SavedStep(writer.read_saved_state().head, was_saved=False)

    policy = CampaignPolicy()
    save_new_campaign(tmp_path / "camp-1", policy.idea_count)
    with open_campaign_repo(tmp_path / "camp-1", now=fixed_now) as repo:
        monkeypatch.setattr(RepoWriter, "save_step", save_nothing)
        with pytest.raises(TransitionNotSavedError, match="intake-v1"):
            save_next_transition(repo, FakeLauncher(policy, tmp_path), FakeJudge(policy))


def test_the_result_saver_saves_only_the_attempt_it_was_made_for(tmp_path: Path) -> None:
    save_new_campaign(tmp_path / "camp-1", 1)
    other_task_id = "intake-v1-s1-a2"
    task = build_task(TaskType.IDEA_GENERATION, other_task_id, None)
    result_fields = FakeLauncher(CampaignPolicy(), tmp_path).build_result_fields(
        TaskType.IDEA_GENERATION, other_task_id, None
    )
    task_result = to_result(json.dumps(result_fields), task=task)
    with open_campaign_repo(tmp_path / "camp-1", now=fixed_now) as repo:
        head = repo.git.read_head()
        saver = ResultSaver(repo.writer, task_id="intake-v1-s1-a1")
        with pytest.raises(ValueError, match="not 'intake-v1-s1-a2'"):
            saver.save_result(task, task_result, tmp_path, stored_scores={})
        assert repo.git.read_head() == head


@dataclass(frozen=True)
class ResumingJudge(FakeJudge):
    """At Portfolio, wakes every paused direction once no direction is live."""

    def build_trigger(
        self,
        open_step: OpenStep,
        snapshot: CampaignSnapshot,
        events: tuple[CampaignEvent, ...],
    ) -> Trigger | None:
        if open_step.scope.kind is not StepKind.CAMPAIGN:
            return super().build_trigger(open_step, snapshot, events)
        paused_ids = frozenset(
            state.direction_id for state in snapshot.directions if state.stage is Direction.PAUSED
        )
        return LeaderFailed(reason="the leader failed", direction_ids=paused_ids)


def test_the_campaign_step_resumes_kept_directions_when_none_is_live(tmp_path: Path) -> None:
    policy = CampaignPolicy(leader_id="none", kept_ids=frozenset({"d001"}))
    finished = save_new_fake_campaign(tmp_path / "camp-1", policy)
    assert [state.stage for state in finished.snapshot.directions] == [Direction.PAUSED]
    launcher = FakeLauncher(policy, tmp_path / "sessions")
    with open_campaign_repo(tmp_path / "camp-1", now=fixed_now) as repo:
        assert save_next_transition(repo, launcher, ResumingJudge(policy))
        resume = repo.writer.read_saved_state().events[-1]
    assert (resume.event_type, resume.direction_id, resume.step) == (
        Event.RESUME,
        "d001",
        "portfolio-v1-r1",
    )
    assert resume.transition is not None
    assert resume.transition.to_state is Direction.PROBE


@dataclass(frozen=True)
class SpendingJudge(FakeJudge):
    """The campaign step wakes the paused directions, then spends the budget; nothing else moves."""

    def build_trigger(
        self,
        open_step: OpenStep,
        snapshot: CampaignSnapshot,
        events: tuple[CampaignEvent, ...],
    ) -> Trigger | None:
        if open_step.scope.kind is not StepKind.CAMPAIGN:
            return None
        paused_ids = frozenset(
            state.direction_id for state in snapshot.directions if state.stage is Direction.PAUSED
        )
        if paused_ids:
            return LeaderFailed(reason="the leader failed", direction_ids=paused_ids)
        return BudgetSpent(reason="the budget is spent")


def test_the_campaign_step_can_spend_the_budget_after_it_woke_paused_directions(
    tmp_path: Path,
) -> None:
    policy = CampaignPolicy(leader_id="none", kept_ids=frozenset({"d001"}))
    save_new_fake_campaign(tmp_path / "camp-1", policy)
    finished = save_fake_campaign_with(tmp_path / "camp-1", policy, SpendingJudge(policy))
    assert finished.snapshot.campaign.stage is Campaign.STOPPED
    assert [
        (event.step, event.transition and event.transition.to_state)
        for event in finished.events[-2:]
    ] == [
        ("portfolio-v1-r1", Direction.PROBE),
        ("portfolio-v1-r2", Campaign.STOPPED),
    ]


def save_fake_campaign_with(
    path: Path, policy: CampaignPolicy, judge: FakeJudge
) -> FinishedCampaign:
    """Drive the campaign at `path` with `judge` until no step moves."""
    launcher = FakeLauncher(policy, path.with_name(f"{path.name}-sessions"))
    return save_fake_campaign(path, launcher, judge=judge)


@dataclass(frozen=True)
class AllPromotingJudge(FakeJudge):
    """Promotes every direction below Seeds, so all of them meet in the Seeds group."""

    def build_group_trigger(self, scope: StepScope) -> Trigger:
        if scope.direction_stage is Direction.SEEDS:
            return super().build_group_trigger(scope)
        level = scope.direction_stage
        if level is None:
            raise ValueError(f"group {scope.step_id} has no level")
        return AllocatorDecision(
            reason="all go on",
            level=level,
            promoted=frozenset(scope.direction_ids),
            paused=frozenset(),
        )


def to_group_work(events: tuple[CampaignEvent, ...]) -> list[tuple[str | None, str | None]]:
    """The direction and task id of every result saved for a group slot."""
    return [
        (event.direction_id, event.task_id)
        for event in events
        if event.event_type is Event.RESULT_ACCEPTED
        and event.task_id is not None
        and any(f"-{level}-" in event.task_id for level in LADDER_STAGES)
    ]


def test_a_seeds_pass_of_one_member_does_not_rerun_the_other_members_work(
    tmp_path: Path,
) -> None:
    policy = CampaignPolicy(idea_count=2, slot_counts={**DEFAULT_SLOT_COUNTS, StepKind.GROUP: 1})
    save_new_campaign(tmp_path / "camp-1", policy.idea_count)
    finished = save_fake_campaign_with(tmp_path / "camp-1", policy, AllPromotingJudge(policy))
    assert finished.snapshot.campaign.stage is Campaign.SUBMITTED
    assert to_group_work(finished.events) == [
        (direction_id, f"portfolio-v1-{direction_id}-{level}-v1-s1-a1")
        for level in LADDER_STAGES
        for direction_id in ("d001", "d002")
    ]


@dataclass(frozen=True)
class StaggeredJudge(FakeJudge):
    """Starts d001 once d002 reached Subset, promotes d001 and d002 out of Probe, then waits."""

    def build_trigger(
        self,
        open_step: OpenStep,
        snapshot: CampaignSnapshot,
        events: tuple[CampaignEvent, ...],
    ) -> Trigger | None:
        scope = open_step.scope
        d002 = snapshot.find_direction("d002")
        is_d002_behind = d002 is None or d002.stage is not Direction.SUBSET
        if scope.direction_ids == ("d001",) and scope.kind is StepKind.DIRECTION and is_d002_behind:
            return None
        if scope.kind is StepKind.GROUP and scope.direction_stage is not Direction.PROBE:
            return None
        return super().build_trigger(open_step, snapshot, events)

    def build_group_trigger(self, scope: StepScope) -> Trigger:
        members = frozenset(scope.direction_ids)
        promoted = members & {"d001", "d002"}
        return AllocatorDecision(
            reason="r", level=Direction.PROBE, promoted=promoted, paused=members - promoted
        )


def test_each_direction_work_in_a_changing_group_runs_once_for_that_direction(
    tmp_path: Path,
) -> None:
    counts = {**DEFAULT_SLOT_COUNTS, StepKind.GROUP: 1}
    policy = CampaignPolicy(idea_count=3, slot_counts=counts)
    save_new_campaign(tmp_path / "camp-1", policy.idea_count)
    finished = save_fake_campaign_with(tmp_path / "camp-1", policy, StaggeredJudge(policy))
    group_work = to_group_work(finished.events)
    assert sorted(group_work, key=str) == sorted(
        [
            ("d001", "portfolio-v1-d001-probe-v1-s1-a1"),
            ("d001", "portfolio-v1-d001-subset-v1-s1-a1"),
            ("d002", "portfolio-v1-d002-probe-v1-s1-a1"),
            ("d002", "portfolio-v1-d002-subset-v1-s1-a1"),
            ("d003", "portfolio-v1-d003-probe-v1-s1-a1"),
        ],
        key=str,
    )


@dataclass
class MissingEvidenceLauncher(FakeLauncher):
    """A kill review's first attempt cites a file that does not exist."""

    def build_result_fields(
        self, task_type: TaskType, task_id: str, direction_id: str | None
    ) -> dict[str, Any]:
        result_fields = super().build_result_fields(task_type, task_id, direction_id)
        if task_type is TaskType.KILL_REVIEW and task_id.endswith("-a1"):
            missing = {"kind": "file", "path": f"directions/{direction_id}/missing.csv"}
            result_fields["output"]["evidence"] = [missing]
        return result_fields


def test_a_kill_review_citing_a_missing_file_is_retried_and_the_campaign_goes_on(
    tmp_path: Path,
) -> None:
    policy = CampaignPolicy(failed_confirmations=frozenset({("d001", 1)}))
    save_new_campaign(tmp_path / "camp-1", policy.idea_count)
    launcher = MissingEvidenceLauncher(policy, tmp_path / "sessions")
    finished = save_fake_campaign(tmp_path / "camp-1", launcher)
    review_step = "d001-confirm-v1-review"
    assert [task_id for task_id in finished.asked_task_ids if review_step in task_id] == [
        f"{review_step}-s1-a1",
        f"{review_step}-s1-a2",
    ]
    rejected = next(event for event in finished.events if event.task_id == f"{review_step}-s1-a1")
    assert rejected.event_type is Event.RESULT_REJECTED
    assert finished.snapshot.campaign.stage is Campaign.STOPPED
    assert [state.stage for state in finished.snapshot.directions] == [Direction.KILLED]


@dataclass(frozen=True)
class GroupTriggerJudge(FakeJudge):
    """Gives `trigger` from every group step and behaves normally elsewhere."""

    trigger: Trigger

    def build_group_trigger(self, scope: StepScope) -> Trigger:
        return self.trigger


@pytest.mark.parametrize(
    "trigger",
    [
        LeaderFailed(reason="wake", direction_ids=frozenset({"d001"})),
        BudgetSpent(reason="spent"),
    ],
)
def test_a_refused_group_trigger_is_recorded_once_and_does_not_open_round_after_round(
    tmp_path: Path, trigger: Trigger
) -> None:
    policy = CampaignPolicy()
    save_new_campaign(tmp_path / "camp-1", policy.idea_count)
    launcher = FakeLauncher(policy, tmp_path / "sessions")
    with open_campaign_repo(tmp_path / "camp-1", now=fixed_now) as repo:
        saved_count = 0
        while saved_count < 40 and save_next_transition(
            repo, launcher, GroupTriggerJudge(policy, trigger)
        ):
            saved_count += 1
        events = repo.writer.read_saved_state().events
    refusals = [event for event in events if event.reason and "refused" in event.reason]
    assert saved_count < 40
    assert len(refusals) == 1
    assert refusals[0].step is None
    assert "portfolio-v1-probe-v1" in (refusals[0].reason or "")


@dataclass(frozen=True)
class StaleReviewJudge(FakeJudge):
    """Cites a review task the open review step never committed."""

    def build_trigger(
        self,
        open_step: OpenStep,
        snapshot: CampaignSnapshot,
        events: tuple[CampaignEvent, ...],
    ) -> Trigger | None:
        if open_step.scope.kind is not StepKind.KILL_REVIEW:
            return super().build_trigger(open_step, snapshot, events)
        return KillReviewed(
            direction_id=open_step.scope.direction_ids[0],
            review_task_id=f"{open_step.scope.step_id}-s1-a9",
            review_trigger=KillReviewTrigger.NOT_PROMOTED,
        )


def test_a_kill_review_citing_a_task_its_step_did_not_commit_is_refused(tmp_path: Path) -> None:
    policy = CampaignPolicy(leader_id="none")
    save_new_campaign(tmp_path / "camp-1", policy.idea_count)
    launcher = FakeLauncher(policy, tmp_path / "sessions")
    with open_campaign_repo(tmp_path / "camp-1", now=fixed_now) as repo:
        while save_next_transition(repo, launcher, StaleReviewJudge(policy)):
            pass
        saved = repo.writer.read_saved_state()
    refusal = saved.events[-1]
    assert refusal.step == "d001-paused-v1-review"
    assert "is no result of d001-paused-v1-review" in (refusal.reason or "")
    assert not any(isinstance(entry, KillVerdictRecorded) for entry in saved.ledger_entries)
