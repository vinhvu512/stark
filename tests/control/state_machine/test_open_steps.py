from datetime import UTC, datetime

import pytest

from arf.control.config.merged_file import read_merged_config
from arf.control.state_machine.open_steps import (
    StepKind,
    StepScope,
    TaskAttempt,
    build_open_steps,
    build_slot,
    build_step_id,
    build_step_scopes,
    build_task_id,
    parse_task_id,
)
from arf.control.state_machine.snapshot import CampaignSnapshot
from arf.schemas.campaign_events import CampaignEvent, CampaignEventType
from arf.schemas.campaign_state import (
    CampaignStage,
    CampaignState,
    DirectionStage,
    DirectionState,
    Transition,
    TransitionLevel,
)
from arf.schemas.tasks.result import ResultStatus
from arf.schemas.tasks.task import TaskType

from .conftest import build_direction, build_idea, build_snapshot
from .fake_campaign import MERGED_CONFIG

Campaign = CampaignStage
Direction = DirectionStage
Event = CampaignEventType
SAVED_AT = datetime(2026, 12, 2, 6, 0, tzinfo=UTC)
CONFIG = read_merged_config(MERGED_CONFIG)
PROPOSED_STEP = "portfolio-v1-d001-proposed-v1"


def build_event(event_id: int, event_type: Event, **fields: object) -> CampaignEvent:
    return CampaignEvent.model_validate(
        {
            "event_id": event_id,
            "timestamp": SAVED_AT,
            "campaign_id": "camp-1",
            "event_type": event_type,
            "step_sha256": "0" * 64,
            **fields,
        }
    )


def build_result_event(
    event_id: int, task_id: str, status: ResultStatus, *, is_accepted: bool = True
) -> CampaignEvent:
    event_type = Event.RESULT_ACCEPTED if is_accepted else Event.RESULT_REJECTED
    return build_event(
        event_id, event_type, task_id=task_id, result_status=status, reason="rejected"
    )


def build_pause_event(event_id: int, direction_id: str, step: str) -> CampaignEvent:
    transition = Transition(
        level=TransitionLevel.DIRECTION,
        from_state=Direction.PROBE,
        to_state=Direction.PAUSED,
        paused_at=Direction.PROBE,
    )
    return build_event(
        event_id,
        Event.PAUSE,
        step=step,
        direction_id=direction_id,
        transition=transition,
        reason="behind",
    )


def build_decision_event(
    event_id: int, step: str, direction_id: str | None = None
) -> CampaignEvent:
    return build_event(
        event_id, Event.DECISION, step=step, direction_id=direction_id, reason="decided"
    )


def build_visited_direction(direction_id: str, stage: Direction, visit: int) -> DirectionState:
    return DirectionState(
        direction_id=direction_id,
        idea=build_idea(int(direction_id.removeprefix("d"))),
        stage=stage,
        paused_at=Direction.PROBE if stage is Direction.PAUSED else None,
        visits=((Direction.PROPOSED, 1), (stage, visit)),
    )


def to_step_ids(scopes: tuple[StepScope, ...]) -> list[str]:
    return [scope.step_id for scope in scopes]


class OneSlotPlanner:
    def build_slot_task_types(self, scope: StepScope) -> tuple[TaskType, ...]:
        return (TaskType.HYPERPARAMETER_TUNING,) if scope.kind is StepKind.DIRECTION else ()


@pytest.mark.parametrize(
    ("work_id", "slot", "attempt"),
    [("intake-v1", 1, 1), ("portfolio-v2-d003-probe-v1", 2, 3), ("d001-seeds-v1-review", 10, 12)],
)
def test_a_task_id_parses_back_to_its_work_slot_and_attempt(
    work_id: str, slot: int, attempt: int
) -> None:
    task_id = build_task_id(work_id, slot, attempt)
    assert parse_task_id(task_id) == TaskAttempt(
        task_id=task_id, work_id=work_id, slot=slot, attempt=attempt
    )


@pytest.mark.parametrize(
    "task_id", ["task-003", "rev1", "intake-v1-s0-a1", "intake-v1-s1-a01", "Intake-v1-s1-a1"]
)
def test_an_id_the_controller_did_not_mint_parses_to_none(task_id: str) -> None:
    assert parse_task_id(task_id) is None


@pytest.mark.parametrize("parts", [("portfolio", "d-1"), ("Portfolio",), ()])
def test_a_step_id_part_with_a_separator_or_capital_is_refused(parts: tuple[str, ...]) -> None:
    with pytest.raises(ValueError, match="step id parts"):
        build_step_id(*parts)


@pytest.mark.parametrize("stage", [Campaign.SUBMITTED, Campaign.STOPPED])
def test_a_terminal_campaign_has_no_open_step(stage: Campaign) -> None:
    snapshot = build_snapshot(stage, build_direction("d001", Direction.WON))
    assert build_step_scopes(snapshot, ()) == ()


@pytest.mark.parametrize(
    ("stage", "kind"),
    [
        (Campaign.INTAKE, StepKind.CAMPAIGN),
        (Campaign.AWAITING_G0, StepKind.GATE),
        (Campaign.EXPLORE, StepKind.CAMPAIGN),
        (Campaign.AWAITING_G1, StepKind.GATE),
    ],
)
def test_a_campaign_stage_gives_one_step_named_by_its_visit(
    stage: Campaign, kind: StepKind
) -> None:
    (scope,) = build_step_scopes(build_snapshot(stage), ())
    assert (scope.step_id, scope.kind, scope.direction_ids) == (f"{stage}-v1", kind, ())


def test_portfolio_gives_a_group_per_level_and_a_step_per_proposed_or_confirming_direction() -> (
    None
):
    snapshot = build_snapshot(
        Campaign.PORTFOLIO,
        build_direction("d001", Direction.PROBE),
        build_direction("d002", Direction.PROPOSED),
        build_direction("d003", Direction.PROBE),
        build_direction("d004", Direction.CONFIRM),
        build_direction("d005", Direction.SUBSET),
        build_direction("d006", Direction.KILLED),
    )
    scopes = build_step_scopes(snapshot, ())
    assert [(scope.step_id, scope.kind, scope.direction_ids) for scope in scopes] == [
        ("portfolio-v1-d002-proposed-v1", StepKind.DIRECTION, ("d002",)),
        ("portfolio-v1-d004-confirm-v1", StepKind.DIRECTION, ("d004",)),
        ("portfolio-v1-probe-v1", StepKind.GROUP, ("d001", "d003")),
        ("portfolio-v1-r1", StepKind.CAMPAIGN, ()),
        ("portfolio-v1-subset-v1", StepKind.GROUP, ("d005",)),
    ]


def test_a_decided_group_opens_its_next_round_and_a_decided_step_stays_closed() -> None:
    snapshot = build_snapshot(
        Campaign.PORTFOLIO,
        build_direction("d001", Direction.PROBE),
        build_direction("d002", Direction.PROPOSED),
    )
    events = (
        build_decision_event(1, "portfolio-v1-probe-v1"),
        build_decision_event(2, "portfolio-v1-probe-v2"),
        build_decision_event(3, "portfolio-v1-d002-proposed-v1"),
    )
    assert to_step_ids(build_step_scopes(snapshot, events)) == [
        "portfolio-v1-probe-v3",
        "portfolio-v1-r1",
    ]


def test_a_direction_paused_by_its_group_needs_a_review_until_a_verdict_closes_it() -> None:
    snapshot = build_snapshot(Campaign.PORTFOLIO, build_direction("d001", Direction.PAUSED))
    paused = (build_pause_event(1, "d001", "portfolio-v1-probe-v1"),)
    (review, _) = build_step_scopes(snapshot, paused)
    assert (review.step_id, review.kind, review.direction_stage) == (
        "d001-paused-v1-review",
        StepKind.KILL_REVIEW,
        Direction.PAUSED,
    )
    kept = (*paused, build_decision_event(2, "d001-paused-v1-review", "d001"))
    assert to_step_ids(build_step_scopes(snapshot, kept)) == ["portfolio-v1-r1"]


def test_a_direction_paused_by_another_step_needs_no_review() -> None:
    snapshot = build_snapshot(Campaign.PORTFOLIO, build_direction("d001", Direction.PAUSED))
    events = (build_pause_event(1, "d001", "portfolio-v1-d002-confirm-v1"),)
    assert to_step_ids(build_step_scopes(snapshot, events)) == ["portfolio-v1-r1"]


def test_a_pending_review_stays_open_after_the_campaign_moves_on() -> None:
    snapshot = build_snapshot(
        Campaign.WRITING,
        build_direction("d001", Direction.PAUSED),
        build_direction("d002", Direction.WON),
    )
    events = (build_pause_event(1, "d001", "portfolio-v1-probe-v1"),)
    assert to_step_ids(build_step_scopes(snapshot, events)) == [
        "d001-paused-v1-review",
        "writing-v1",
    ]


def test_a_failed_confirmation_opens_a_review_instead_of_the_confirm_step() -> None:
    snapshot = build_snapshot(Campaign.PORTFOLIO, build_direction("d001", Direction.CONFIRM))
    confirm_step = "portfolio-v1-d001-confirm-v1"
    failed = (build_decision_event(1, confirm_step, "d001"),)
    assert to_step_ids(build_step_scopes(snapshot, failed)) == [
        "d001-confirm-v1-review",
        "portfolio-v1-r1",
    ]
    refused = (build_decision_event(1, confirm_step),)
    assert to_step_ids(build_step_scopes(snapshot, refused)) == ["portfolio-v1-r1"]


def test_a_later_visit_of_the_same_stage_is_a_new_step() -> None:
    campaign = CampaignState(
        stage=Campaign.PORTFOLIO, visits=((Campaign.AUDIT, 1), (Campaign.PORTFOLIO, 2))
    )
    snapshot = CampaignSnapshot(
        campaign=campaign, directions=(build_visited_direction("d001", Direction.CONFIRM, 2),)
    )
    assert to_step_ids(build_step_scopes(snapshot, ())) == [
        "portfolio-v2-d001-confirm-v2",
        "portfolio-v2-r1",
    ]


def test_slots_count_every_attempt_and_only_an_accepted_success_settles_one() -> None:
    events = (
        build_result_event(1, f"{PROPOSED_STEP}-s1-a1", ResultStatus.SUCCESS, is_accepted=False),
        build_result_event(2, f"{PROPOSED_STEP}-s1-a2", ResultStatus.TIMEOUT),
        build_result_event(3, f"{PROPOSED_STEP}-s1-a3", ResultStatus.ERROR),
        build_result_event(4, f"{PROPOSED_STEP}-s2-a1", ResultStatus.SUCCESS),
        build_result_event(5, "portfolio-v1-d001-proposed-v2-s1-a7", ResultStatus.TIMEOUT),
    )
    first, second, third = (
        build_slot(
            PROPOSED_STEP, number, TaskType.SEARCH_STEP, events, config=CONFIG, direction_id="d001"
        )
        for number in (1, 2, 3)
    )
    assert (first.attempts_used, first.has_succeeded, first.is_exhausted) == (3, False, True)
    assert first.next_task_id == f"{PROPOSED_STEP}-s1-a4"
    assert (second.succeeded_task_id, second.is_settled) == (f"{PROPOSED_STEP}-s2-a1", True)
    assert (third.attempts_used, third.is_settled, third.next_task_id) == (
        0,
        False,
        f"{PROPOSED_STEP}-s3-a1",
    )


def test_the_retry_cap_is_read_from_the_slot_task_type() -> None:
    no_retries = CONFIG.tasks[TaskType.KILL_REVIEW].model_copy(update={"max_retries": 0})
    config = CONFIG.model_copy(update={"tasks": {**CONFIG.tasks, TaskType.KILL_REVIEW: no_retries}})
    events = (build_result_event(1, f"{PROPOSED_STEP}-s1-a1", ResultStatus.TIMEOUT),)
    review_slot = build_slot(
        PROPOSED_STEP, 1, TaskType.KILL_REVIEW, events, config=config, direction_id="d001"
    )
    search_slot = build_slot(
        PROPOSED_STEP, 1, TaskType.SEARCH_STEP, events, config=config, direction_id="d001"
    )
    assert (review_slot.is_exhausted, search_slot.is_exhausted) == (True, False)


def test_open_steps_carry_the_slots_their_planner_declares() -> None:
    snapshot = build_snapshot(
        Campaign.PORTFOLIO,
        build_direction("d001", Direction.PROPOSED),
        build_direction("d002", Direction.PROBE),
    )
    events = (build_result_event(1, f"{PROPOSED_STEP}-s1-a1", ResultStatus.SUCCESS),)
    open_steps = build_open_steps(snapshot, events, config=CONFIG, slot_planner=OneSlotPlanner())
    assert [(step.scope.step_id, len(step.slots)) for step in open_steps] == [
        (PROPOSED_STEP, 1),
        ("portfolio-v1-probe-v1", 0),
        ("portfolio-v1-r1", 0),
    ]
    assert open_steps[0].slots[0].has_succeeded


def test_the_portfolio_campaign_step_opens_its_next_round_once_one_is_closed() -> None:
    snapshot = build_snapshot(Campaign.PORTFOLIO, build_direction("d001", Direction.PROBE))
    events = (build_decision_event(1, "portfolio-v1-r1"),)
    assert to_step_ids(build_step_scopes(snapshot, events)) == [
        "portfolio-v1-probe-v1",
        "portfolio-v1-r2",
    ]


class GroupSlotPlanner:
    def build_slot_task_types(self, scope: StepScope) -> tuple[TaskType, ...]:
        return (TaskType.HYPERPARAMETER_TUNING,) if scope.kind is StepKind.GROUP else ()


def test_a_group_slot_belongs_to_its_member_work_whatever_the_round_and_other_members() -> None:
    both = build_snapshot(
        Campaign.PORTFOLIO,
        build_direction("d001", Direction.SEEDS),
        build_direction("d002", Direction.SEEDS),
    )
    planner = GroupSlotPlanner()
    first_round = build_open_steps(both, (), config=CONFIG, slot_planner=planner)
    first_group = next(step for step in first_round if step.scope.kind is StepKind.GROUP)
    assert [(slot.direction_id, slot.work_id, slot.next_task_id) for slot in first_group.slots] == [
        ("d001", "portfolio-v1-d001-seeds-v1", "portfolio-v1-d001-seeds-v1-s1-a1"),
        ("d002", "portfolio-v1-d002-seeds-v1", "portfolio-v1-d002-seeds-v1-s1-a1"),
    ]
    one_left = build_snapshot(
        Campaign.PORTFOLIO,
        build_direction("d001", Direction.CONFIRM),
        build_direction("d002", Direction.SEEDS),
    )
    events = (
        build_result_event(1, "portfolio-v1-d002-seeds-v1-s1-a1", ResultStatus.SUCCESS),
        build_decision_event(2, "portfolio-v1-seeds-v1", "d001"),
    )
    second_round = build_open_steps(one_left, events, config=CONFIG, slot_planner=planner)
    group = next(step for step in second_round if step.scope.kind is StepKind.GROUP)
    (slot,) = group.slots
    assert (group.scope.step_id, slot.direction_id, slot.succeeded_task_id) == (
        "portfolio-v1-seeds-v2",
        "d002",
        "portfolio-v1-d002-seeds-v1-s1-a1",
    )


def test_a_failed_confirmation_keeps_its_review_when_the_campaign_returns_to_portfolio() -> None:
    campaign = CampaignState(
        stage=Campaign.PORTFOLIO,
        visits=((Campaign.EXPLORE, 1), (Campaign.AWAITING_G1, 1), (Campaign.PORTFOLIO, 2)),
    )
    snapshot = CampaignSnapshot(
        campaign=campaign, directions=(build_direction("d001", Direction.CONFIRM),)
    )
    failed_in_first_visit = (build_decision_event(1, "portfolio-v1-d001-confirm-v1", "d001"),)
    assert to_step_ids(build_step_scopes(snapshot, failed_in_first_visit)) == [
        "d001-confirm-v1-review",
        "portfolio-v2-r1",
    ]
