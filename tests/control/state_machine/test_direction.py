import itertools
from collections.abc import Callable

import pytest

from arf.control.state_machine.campaign import IllegalTransitionError
from arf.control.state_machine.direction import (
    DirectionCause,
    build_caused_direction_transition,
    build_direction_transition,
)
from arf.control.state_machine.triggers import (
    AllocatorDecision,
    ConfirmationFailed,
    ConfirmationHeld,
    DirectionTrigger,
    InfrastructureFailed,
    KillReviewed,
    LeaderFailed,
    ResourcesAllocated,
    SeedsPassed,
)
from arf.schemas.campaign_state import LADDER_STAGES, DirectionStage, DirectionState
from arf.schemas.tasks.task_types.kill_review import KillReviewTrigger, KillVerdict

from .conftest import REASON, build_direction

Stage = DirectionStage
DIRECTION_ID = "d001"
NEXT_LEVELS = [(Stage.PROBE, Stage.SUBSET), (Stage.SUBSET, Stage.FULL), (Stage.FULL, Stage.SEEDS)]
LIVE_STAGES = [stage for stage in Stage if stage is not Stage.KILLED]


def at_level(stage: DirectionStage) -> DirectionStage:
    """The decision's level: the direction's own stage on the ladder, else Probe."""
    return stage if stage in LADDER_STAGES else Stage.PROBE


def promote(stage: DirectionStage) -> AllocatorDecision:
    promoted = frozenset({DIRECTION_ID})
    return AllocatorDecision(
        level=at_level(stage), promoted=promoted, paused=frozenset(), reason=REASON
    )


def hold_back(stage: DirectionStage) -> AllocatorDecision:
    paused = frozenset({DIRECTION_ID})
    return AllocatorDecision(
        level=at_level(stage), promoted=frozenset(), paused=paused, reason=REASON
    )


def review(_stage: DirectionStage) -> KillReviewed:
    return KillReviewed(
        direction_id=DIRECTION_ID,
        review_task_id="portfolio-v1-d001-review-v1-s1-a1",
        review_trigger=KillReviewTrigger.NOT_PROMOTED,
    )


# Each kind of direction trigger, built for a direction at a given stage, and its verdict.
TRIGGER_KINDS: dict[
    str, tuple[Callable[[DirectionStage], DirectionTrigger], KillVerdict | None]
] = {
    "allocated": (lambda _: ResourcesAllocated(direction_id=DIRECTION_ID, reason=REASON), None),
    "promoted": (promote, None),
    "not_promoted": (hold_back, None),
    "leader_failed": (
        lambda _: LeaderFailed(direction_ids=frozenset({DIRECTION_ID}), reason=REASON),
        None,
    ),
    "kill": (review, KillVerdict.KILL),
    "keep": (review, KillVerdict.KEEP),
    "seeds_passed": (lambda _: SeedsPassed(direction_id=DIRECTION_ID, reason=REASON), None),
    "confirmation_held": (
        lambda _: ConfirmationHeld(direction_id=DIRECTION_ID, reason=REASON),
        None,
    ),
    "confirmation_failed": (
        lambda _: ConfirmationFailed(direction_id=DIRECTION_ID, reason=REASON),
        None,
    ),
    "infrastructure_failed": (
        lambda _: InfrastructureFailed(direction_id=DIRECTION_ID, reason=REASON),
        None,
    ),
}
# SD §4.1, direction transitions, each row expanded over the stages it names:
# (from stage, paused_at of the source, trigger kind, to stage, paused_at of the target).
SD_DIRECTION_ROWS = [
    (Stage.PROPOSED, None, "allocated", Stage.PROBE, None),
    *((level, None, "promoted", to_level, None) for level, to_level in NEXT_LEVELS),
    *((level, None, "not_promoted", Stage.PAUSED, level) for level in LADDER_STAGES),
    *((Stage.PAUSED, level, "leader_failed", level, None) for level in LADDER_STAGES),
    *((stage, None, "kill", Stage.KILLED, None) for stage in LIVE_STAGES),
    (Stage.SEEDS, None, "seeds_passed", Stage.CONFIRM, None),
    (Stage.CONFIRM, None, "confirmation_held", Stage.WON, None),
    (Stage.CONFIRM, None, "kill", Stage.KILLED, None),
]
# The trigger-driven rows of the derived table; the win and audit rows are cross-level and
# walked in test_campaign_rules.
DERIVED_DIRECTION_ROWS = [
    (Stage.CONFIRM, None, "keep", Stage.PAUSED, Stage.CONFIRM),
    (Stage.PAUSED, Stage.CONFIRM, "leader_failed", Stage.CONFIRM, None),
    *(
        (stage, None, "infrastructure_failed", Stage.PAUSED, stage)
        for stage in (*LADDER_STAGES, Stage.CONFIRM)
    ),
]
# Rows that record the trigger without moving: a keep verdict, and a failed confirmation that
# waits for its kill review.
RECORDED_ROWS = [
    *((stage, "keep") for stage in LIVE_STAGES if stage is not Stage.CONFIRM),
    (Stage.CONFIRM, "confirmation_failed"),
]
LEGAL_PAIRS = {
    *((from_stage, kind) for from_stage, _, kind, _, _ in SD_DIRECTION_ROWS),
    *((from_stage, kind) for from_stage, _, kind, _, _ in DERIVED_DIRECTION_ROWS),
    *RECORDED_ROWS,
}
ILLEGAL_PAIRS = sorted(
    (stage, kind)
    for stage, kind in itertools.product(Stage, TRIGGER_KINDS)
    if (stage, kind) not in LEGAL_PAIRS
)


def build_moved(
    from_stage: DirectionStage, from_paused_at: DirectionStage | None, kind: str
) -> tuple[DirectionState, DirectionState]:
    """The direction before and after the trigger of `kind`."""
    build_trigger, verdict = TRIGGER_KINDS[kind]
    before = build_direction(DIRECTION_ID, from_stage, paused_at=from_paused_at)
    return before, build_direction_transition(before, build_trigger(from_stage), verdict=verdict)


def is_accepted(stage: DirectionStage, kind: str) -> bool:
    try:
        build_moved(stage, None, kind)
    except IllegalTransitionError:
        return False
    return True


@pytest.mark.parametrize(
    ("from_stage", "from_paused_at", "kind", "to_stage", "to_paused_at"), SD_DIRECTION_ROWS
)
def test_each_sd_direction_row_moves_the_direction(
    from_stage: DirectionStage,
    from_paused_at: DirectionStage | None,
    kind: str,
    to_stage: DirectionStage,
    to_paused_at: DirectionStage | None,
) -> None:
    before, after = build_moved(from_stage, from_paused_at, kind)

    assert (after.stage, after.paused_at) == (to_stage, to_paused_at)
    assert dict(after.visits) == {**dict(before.visits), to_stage: 1}


@pytest.mark.parametrize(
    ("from_stage", "from_paused_at", "kind", "to_stage", "to_paused_at"), DERIVED_DIRECTION_ROWS
)
def test_each_derived_trigger_row_moves_the_direction(
    from_stage: DirectionStage,
    from_paused_at: DirectionStage | None,
    kind: str,
    to_stage: DirectionStage,
    to_paused_at: DirectionStage | None,
) -> None:
    _, after = build_moved(from_stage, from_paused_at, kind)

    assert (after.stage, after.paused_at) == (to_stage, to_paused_at)


@pytest.mark.parametrize(("from_stage", "kind"), RECORDED_ROWS)
def test_a_recorded_row_returns_the_same_state(from_stage: DirectionStage, kind: str) -> None:
    before, after = build_moved(from_stage, None, kind)

    assert after is before


@pytest.mark.parametrize(("stage", "kind"), ILLEGAL_PAIRS)
def test_every_other_stage_and_trigger_pair_is_illegal(stage: DirectionStage, kind: str) -> None:
    with pytest.raises(IllegalTransitionError, match=str(stage)):
        build_moved(stage, None, kind)


@pytest.mark.parametrize(
    ("stage", "cause"),
    [
        (stage, cause)
        for stage in Stage
        for cause, from_stages in (
            (DirectionCause.OTHER_WON, {*LADDER_STAGES, Stage.CONFIRM}),
            (DirectionCause.AUDIT_RERUN, {Stage.WON}),
        )
        if stage not in from_stages
    ],
)
def test_a_cross_level_cause_outside_its_rows_is_illegal(
    stage: DirectionStage, cause: DirectionCause
) -> None:
    with pytest.raises(IllegalTransitionError):
        build_caused_direction_transition(build_direction(DIRECTION_ID, stage), cause, cause)


def test_killed_accepts_nothing() -> None:
    for kind in TRIGGER_KINDS:
        with pytest.raises(IllegalTransitionError, match="killed"):
            build_moved(Stage.KILLED, None, kind)


def test_won_accepts_only_a_kill_review() -> None:
    accepted_kinds = [kind for kind in TRIGGER_KINDS if is_accepted(Stage.WON, kind)]

    assert accepted_kinds == ["kill", "keep"]


def test_pause_resume_pause_gives_distinct_visit_counts() -> None:
    _, paused = build_moved(Stage.PROBE, None, "infrastructure_failed")
    resumed = build_direction_transition(paused, TRIGGER_KINDS["leader_failed"][0](Stage.PAUSED))
    paused_again = build_direction_transition(
        resumed, TRIGGER_KINDS["infrastructure_failed"][0](Stage.PROBE)
    )

    visit_counts = [dict(state.visits) for state in (paused, resumed, paused_again)]
    assert visit_counts == [
        {Stage.PROBE: 1, Stage.PAUSED: 1},
        {Stage.PROBE: 2, Stage.PAUSED: 1},
        {Stage.PROBE: 2, Stage.PAUSED: 2},
    ]


def test_a_kill_review_without_its_verdict_is_refused() -> None:
    with pytest.raises(ValueError, match="verdict"):
        build_direction_transition(build_direction(DIRECTION_ID, Stage.PROBE), review(Stage.PROBE))


def test_a_verdict_with_another_trigger_is_refused() -> None:
    with pytest.raises(ValueError, match="verdict"):
        build_direction_transition(
            build_direction(DIRECTION_ID, Stage.PROBE),
            hold_back(Stage.PROBE),
            verdict=KillVerdict.KILL,
        )


def test_a_trigger_for_another_direction_is_illegal() -> None:
    other = SeedsPassed(direction_id="d002", reason=REASON)

    with pytest.raises(IllegalTransitionError, match="not for d001"):
        build_direction_transition(build_direction(DIRECTION_ID, Stage.SEEDS), other)


def test_an_allocator_decision_with_overlapping_sets_is_refused() -> None:
    both = frozenset({DIRECTION_ID})

    with pytest.raises(ValueError, match="both promoted and paused"):
        AllocatorDecision(level=Stage.PROBE, promoted=both, paused=both, reason=REASON)


def test_an_allocator_decision_off_the_ladder_is_refused() -> None:
    with pytest.raises(ValueError, match="not a ladder level"):
        AllocatorDecision(
            level=Stage.CONFIRM,
            promoted=frozenset({DIRECTION_ID}),
            paused=frozenset(),
            reason=REASON,
        )
