import pytest

from arf.control.state_machine.campaign import IllegalTransitionError
from arf.control.state_machine.campaign_rules import (
    ChangeKind,
    SnapshotChange,
    StateChange,
    build_snapshot_transition,
)
from arf.control.state_machine.snapshot import (
    CampaignSnapshot,
    build_starting_snapshot,
    find_snapshot_problem,
)
from arf.control.state_machine.triggers import (
    AllocatorDecision,
    AuditFinding,
    AuditOutcome,
    ConfirmationFailed,
    ConfirmationHeld,
    DraftComplete,
    InfrastructureFailed,
    KillReviewed,
    LeaderFailed,
    ResourcesAllocated,
    ShortlistApproved,
    Trigger,
)
from arf.schemas.campaign_state import (
    LADDER_STAGES,
    CampaignStage,
    CampaignState,
    DirectionStage,
    DirectionState,
    Transition,
    TransitionLevel,
)
from arf.schemas.tasks.task_types.kill_review import KillReviewTrigger, KillVerdict

from .conftest import REASON, build_direction, build_idea, build_snapshot

Campaign = CampaignStage
Direction = DirectionStage
PAUSABLE = (*LADDER_STAGES, Direction.CONFIRM)
WINNER_STAGES = (Campaign.WRITING, Campaign.AUDIT, Campaign.AWAITING_G2)


def review(direction_id: str, review_trigger: KillReviewTrigger) -> KillReviewed:
    return KillReviewed(
        direction_id=direction_id,
        review_task_id=f"portfolio-v1-{direction_id}-review-v1-s1-a1",
        review_trigger=review_trigger,
    )


def find_direction_change(change: SnapshotChange, direction_id: str) -> StateChange:
    return next(item for item in change.changes if item.direction_id == direction_id)


def find_stages(snapshot: CampaignSnapshot) -> dict[str, DirectionStage]:
    return {state.direction_id: state.stage for state in snapshot.directions}


Move = tuple[str | None, object, object, object]


def to_moves(change: SnapshotChange) -> list[Move]:
    """Each change as (direction id, from state, to state, paused_at), in order."""
    return [to_move(state_change) for state_change in change.changes]


def to_move(state_change: StateChange) -> Move:
    transition = state_change.transition
    if transition is None:
        return (state_change.direction_id, None, None, None)
    return (
        state_change.direction_id,
        transition.from_state,
        transition.to_state,
        transition.paused_at,
    )


# The derived-transitions table: rows the SD implies but does not list, as
# (snapshot before, trigger, verdict, expected moves in order).
DERIVED_ROWS: list[tuple[str, CampaignSnapshot, Trigger, KillVerdict | None, list[object]]] = [
    (
        "none to proposed when g1 approves",
        build_snapshot(Campaign.AWAITING_G1),
        ShortlistApproved(ideas=(build_idea(1),), reason=REASON),
        None,
        [
            (None, Campaign.AWAITING_G1, Campaign.PORTFOLIO, None),
            ("d001", None, Direction.PROPOSED, None),
        ],
    ),
    *(
        (
            f"{stage} to paused when another wins",
            build_snapshot(
                Campaign.PORTFOLIO,
                build_direction("d001", Direction.CONFIRM),
                build_direction("d002", stage),
            ),
            ConfirmationHeld(direction_id="d001", reason=REASON),
            None,
            [
                (None, Campaign.PORTFOLIO, Campaign.WRITING, None),
                ("d001", Direction.CONFIRM, Direction.WON, None),
                ("d002", stage, Direction.PAUSED, stage),
            ],
        )
        for stage in PAUSABLE
    ),
    (
        "confirm to paused at confirm when the review keeps it",
        build_snapshot(Campaign.PORTFOLIO, build_direction("d001", Direction.CONFIRM)),
        review("d001", KillReviewTrigger.CONFIRMATION_FAILED),
        KillVerdict.KEEP,
        [("d001", Direction.CONFIRM, Direction.PAUSED, Direction.CONFIRM)],
    ),
    *(
        (
            f"{stage} to paused on an infrastructure failure",
            build_snapshot(Campaign.PORTFOLIO, build_direction("d001", stage)),
            InfrastructureFailed(direction_id="d001", reason=REASON),
            None,
            [("d001", stage, Direction.PAUSED, stage)],
        )
        for stage in PAUSABLE
    ),
    *(
        (
            f"{stage} to portfolio when the winner is killed",
            build_snapshot(stage, build_direction("d001", Direction.WON)),
            review("d001", KillReviewTrigger.AUDIT_FAILED),
            KillVerdict.KILL,
            [
                (None, stage, Campaign.PORTFOLIO, None),
                ("d001", Direction.WON, Direction.KILLED, None),
            ],
        )
        for stage in WINNER_STAGES
    ),
    (
        "won to confirm when the audit asks for reruns",
        build_snapshot(Campaign.AUDIT, build_direction("d001", Direction.WON)),
        AuditFinding(kind=AuditOutcome.RERUN, reason=REASON),
        None,
        [
            (None, Campaign.AUDIT, Campaign.PORTFOLIO, None),
            ("d001", Direction.WON, Direction.CONFIRM, None),
        ],
    ),
]


@pytest.mark.parametrize(
    ("snapshot", "trigger", "verdict", "expected_moves"),
    [row[1:] for row in DERIVED_ROWS],
    ids=[row[0] for row in DERIVED_ROWS],
)
def test_each_derived_row_moves_the_snapshot(
    snapshot: CampaignSnapshot,
    trigger: Trigger,
    verdict: KillVerdict | None,
    expected_moves: list[object],
) -> None:
    change = build_snapshot_transition(snapshot, trigger, verdict=verdict)

    assert to_moves(change) == expected_moves


def test_a_win_pauses_the_ladder_and_confirm_and_leaves_the_rest() -> None:
    snapshot = build_snapshot(
        Campaign.PORTFOLIO,
        build_direction("d001", Direction.PROBE),
        build_direction("d002", Direction.CONFIRM),
        build_direction("d003", Direction.CONFIRM),
        build_direction("d004", Direction.PROPOSED),
        build_direction("d005", Direction.PAUSED, paused_at=Direction.FULL),
        build_direction("d006", Direction.KILLED),
    )

    change = build_snapshot_transition(
        snapshot, ConfirmationHeld(direction_id="d002", reason=REASON)
    )

    assert find_stages(change.snapshot) == {
        "d001": Direction.PAUSED,
        "d002": Direction.WON,
        "d003": Direction.PAUSED,
        "d004": Direction.PROPOSED,
        "d005": Direction.PAUSED,
        "d006": Direction.KILLED,
    }
    assert [(item.kind, item.direction_id) for item in change.changes] == [
        (ChangeKind.CAMPAIGN_DECISION, None),
        (ChangeKind.PAUSE, "d001"),
        (ChangeKind.PROMOTION, "d002"),
        (ChangeKind.PAUSE, "d003"),
    ]
    assert find_direction_change(change, "d001").reason == f"d002 won: {REASON}"


def test_a_second_winner_is_refused() -> None:
    snapshot = build_snapshot(
        Campaign.PORTFOLIO,
        build_direction("d001", Direction.WON),
        build_direction("d002", Direction.CONFIRM),
    )

    with pytest.raises(IllegalTransitionError, match="more than one direction won"):
        build_snapshot_transition(snapshot, ConfirmationHeld(direction_id="d002", reason=REASON))


def test_a_killed_winner_sends_the_campaign_to_portfolio_with_the_backups_paused() -> None:
    snapshot = build_snapshot(
        Campaign.WRITING,
        build_direction("d001", Direction.WON),
        build_direction("d002", Direction.PAUSED, paused_at=Direction.SEEDS),
    )

    change = build_snapshot_transition(
        snapshot, review("d001", KillReviewTrigger.AUDIT_FAILED), verdict=KillVerdict.KILL
    )

    assert change.snapshot.campaign.stage is Campaign.PORTFOLIO
    assert find_stages(change.snapshot) == {"d001": Direction.KILLED, "d002": Direction.PAUSED}
    assert [item.kind for item in change.changes] == [ChangeKind.CAMPAIGN_DECISION, ChangeKind.KILL]


def test_a_kept_winner_changes_nothing_but_is_recorded() -> None:
    snapshot = build_snapshot(Campaign.AUDIT, build_direction("d001", Direction.WON))

    change = build_snapshot_transition(
        snapshot, review("d001", KillReviewTrigger.AUDIT_FAILED), verdict=KillVerdict.KEEP
    )

    assert change.snapshot == snapshot
    assert change.changes == (
        StateChange(
            kind=ChangeKind.VERDICT_KEPT,
            direction_id="d001",
            transition=None,
            reason="kill review portfolio-v1-d001-review-v1-s1-a1 (audit_failed) of d001",
        ),
    )


@pytest.mark.parametrize("stage", WINNER_STAGES)
def test_writing_audit_and_g2_need_exactly_one_winner(stage: CampaignStage) -> None:
    assert (
        find_snapshot_problem(build_snapshot(stage)) == f"{stage} needs exactly one won direction"
    )


def test_a_move_into_writing_without_a_winner_is_refused() -> None:
    snapshot = build_snapshot(Campaign.WRITING, build_direction("d001", Direction.WON))
    lost_winner = CampaignSnapshot(campaign=snapshot.campaign)

    with pytest.raises(IllegalTransitionError, match="audit needs exactly one won direction"):
        build_snapshot_transition(lost_winner, DraftComplete(reason=REASON))


def test_the_group_allocator_decision_is_applied_whole() -> None:
    snapshot = build_snapshot(
        Campaign.PORTFOLIO,
        build_direction("d001", Direction.PROBE),
        build_direction("d002", Direction.PROBE),
        build_direction("d003", Direction.PROBE),
        build_direction("d004", Direction.SUBSET),
    )
    decision = AllocatorDecision(
        level=Direction.PROBE,
        promoted=frozenset({"d003", "d001"}),
        paused=frozenset({"d002"}),
        reason=REASON,
    )

    change = build_snapshot_transition(snapshot, decision)

    assert to_moves(change) == [
        ("d001", Direction.PROBE, Direction.SUBSET, None),
        ("d002", Direction.PROBE, Direction.PAUSED, Direction.PROBE),
        ("d003", Direction.PROBE, Direction.SUBSET, None),
    ]
    assert find_stages(change.snapshot)["d004"] is Direction.SUBSET


@pytest.mark.parametrize(
    ("promoted", "paused"),
    [({"d001"}, {"d002"}), ({"d001", "d002"}, {"d003", "d009"})],
    ids=["a direction at the level is left out", "an unknown direction is named"],
)
def test_an_allocator_decision_that_does_not_cover_its_level_is_refused(
    promoted: set[str], paused: set[str]
) -> None:
    snapshot = build_snapshot(
        Campaign.PORTFOLIO, *(build_direction(f"d00{n}", Direction.PROBE) for n in (1, 2, 3))
    )
    decision = AllocatorDecision(
        level=Direction.PROBE, promoted=frozenset(promoted), paused=frozenset(paused), reason=REASON
    )

    with pytest.raises(
        IllegalTransitionError, match=r"must decide for exactly \['d001', 'd002', 'd003'\]"
    ):
        build_snapshot_transition(snapshot, decision)


def test_a_shortlist_opens_one_proposed_direction_per_idea_in_order() -> None:
    snapshot = build_snapshot(Campaign.AWAITING_G1)
    trigger = ShortlistApproved(ideas=(build_idea(7), build_idea(3)), reason=REASON)

    change = build_snapshot_transition(snapshot, trigger)

    assert [(state.direction_id, state.idea) for state in change.snapshot.directions] == [
        ("d001", build_idea(7)),
        ("d002", build_idea(3)),
    ]
    assert [(item.kind, item.direction_id) for item in change.changes] == [
        (ChangeKind.CAMPAIGN_GATE, None),
        (ChangeKind.OPENED, "d001"),
        (ChangeKind.OPENED, "d002"),
    ]


def test_direction_ids_continue_past_existing_directions() -> None:
    snapshot = build_snapshot(
        Campaign.AWAITING_G1,
        build_direction("d001", Direction.KILLED),
        build_direction("d002", Direction.PAUSED),
    )

    change = build_snapshot_transition(
        snapshot, ShortlistApproved(ideas=(build_idea(5), build_idea(6)), reason=REASON)
    )

    assert [state.direction_id for state in change.snapshot.directions] == [
        "d001",
        "d002",
        "d003",
        "d004",
    ]


def test_an_idea_that_already_has_a_direction_is_refused() -> None:
    snapshot = build_snapshot(Campaign.AWAITING_G1, build_direction("d002", Direction.PAUSED))

    with pytest.raises(IllegalTransitionError, match="already has a direction"):
        build_snapshot_transition(
            snapshot, ShortlistApproved(ideas=(build_idea(1), build_idea(2)), reason=REASON)
        )


def test_the_audit_rerun_confirms_the_winner_again_then_returns_to_writing() -> None:
    winner = DirectionState(
        direction_id="d001",
        idea=build_idea(1),
        stage=Direction.WON,
        visits=((Direction.CONFIRM, 1), (Direction.WON, 1)),
    )
    backup = build_direction("d002", Direction.PAUSED, paused_at=Direction.FULL)
    campaign = CampaignState(
        stage=Campaign.AUDIT,
        visits=((Campaign.PORTFOLIO, 1), (Campaign.WRITING, 1), (Campaign.AUDIT, 1)),
    )
    audited = CampaignSnapshot(campaign=campaign, directions=(winner, backup))

    rerun = build_snapshot_transition(audited, AuditFinding(kind=AuditOutcome.RERUN, reason=REASON))
    held = build_snapshot_transition(
        rerun.snapshot, ConfirmationHeld(direction_id="d001", reason=REASON)
    )

    assert to_moves(rerun) == [
        (None, Campaign.AUDIT, Campaign.PORTFOLIO, None),
        ("d001", Direction.WON, Direction.CONFIRM, None),
    ]
    assert [item.kind for item in rerun.changes] == [ChangeKind.CAMPAIGN_DECISION, ChangeKind.RERUN]
    assert dict(rerun.snapshot.campaign.visits)[Campaign.PORTFOLIO] == 2
    assert dict(rerun.snapshot.directions[0].visits)[Direction.CONFIRM] == 2
    assert to_moves(held) == [
        (None, Campaign.PORTFOLIO, Campaign.WRITING, None),
        ("d001", Direction.CONFIRM, Direction.WON, None),
    ]
    assert find_stages(held.snapshot) == {"d001": Direction.WON, "d002": Direction.PAUSED}


def test_a_failed_rerun_is_killed_and_the_backup_resumes() -> None:
    snapshot = build_snapshot(
        Campaign.PORTFOLIO,
        build_direction("d001", Direction.CONFIRM),
        build_direction("d002", Direction.PAUSED, paused_at=Direction.FULL),
    )

    failed = build_snapshot_transition(
        snapshot, ConfirmationFailed(direction_id="d001", reason=REASON)
    )
    killed = build_snapshot_transition(
        failed.snapshot,
        review("d001", KillReviewTrigger.CONFIRMATION_FAILED),
        verdict=KillVerdict.KILL,
    )
    resumed = build_snapshot_transition(
        killed.snapshot, LeaderFailed(direction_ids=frozenset({"d002"}), reason=REASON)
    )

    assert failed.snapshot == snapshot
    assert [(item.kind, item.transition) for item in failed.changes] == [
        (ChangeKind.CONFIRMATION_FAILED, None)
    ]
    assert killed.snapshot.campaign.stage is Campaign.PORTFOLIO
    assert to_moves(resumed) == [("d002", Direction.PAUSED, Direction.FULL, None)]
    assert [item.kind for item in resumed.changes] == [ChangeKind.RESUME]


def test_directions_move_only_while_the_campaign_is_in_portfolio() -> None:
    snapshot = build_snapshot(
        Campaign.WRITING,
        build_direction("d001", Direction.WON),
        build_direction("d002", Direction.PROPOSED),
    )

    with pytest.raises(IllegalTransitionError, match="directions do not move now"):
        build_snapshot_transition(snapshot, ResourcesAllocated(direction_id="d002", reason=REASON))


def test_a_backup_can_be_reviewed_while_the_winner_is_written_up() -> None:
    snapshot = build_snapshot(
        Campaign.WRITING,
        build_direction("d001", Direction.WON),
        build_direction("d002", Direction.PAUSED),
    )

    change = build_snapshot_transition(
        snapshot, review("d002", KillReviewTrigger.NOT_PROMOTED), verdict=KillVerdict.KILL
    )

    assert change.snapshot.campaign == snapshot.campaign
    assert to_moves(change) == [("d002", Direction.PAUSED, Direction.KILLED, None)]


def test_an_unknown_direction_is_refused() -> None:
    snapshot = build_snapshot(Campaign.PORTFOLIO)

    with pytest.raises(IllegalTransitionError, match="no direction d001"):
        build_snapshot_transition(snapshot, ResourcesAllocated(direction_id="d001", reason=REASON))


def test_a_verdict_with_a_campaign_trigger_is_refused() -> None:
    snapshot = build_snapshot(Campaign.WRITING, build_direction("d001", Direction.WON))

    with pytest.raises(ValueError, match="verdict"):
        build_snapshot_transition(snapshot, DraftComplete(reason=REASON), verdict=KillVerdict.KEEP)


def test_the_starting_snapshot_is_intake_at_visit_one() -> None:
    starting_snapshot = build_starting_snapshot()

    assert starting_snapshot == CampaignSnapshot(
        campaign=CampaignState(stage=Campaign.INTAKE, visits=((Campaign.INTAKE, 1),))
    )


def test_a_snapshot_with_unsorted_directions_is_refused() -> None:
    with pytest.raises(ValueError, match="sorted by id"):
        build_snapshot(
            Campaign.PORTFOLIO,
            build_direction("d002", Direction.PROBE),
            build_direction("d001", Direction.PROBE),
        )


def test_the_campaign_change_carries_its_transition() -> None:
    change = build_snapshot_transition(
        build_snapshot(Campaign.WRITING, build_direction("d001", Direction.WON)),
        DraftComplete(reason=REASON),
    )

    assert change.changes == (
        StateChange(
            kind=ChangeKind.CAMPAIGN_DECISION,
            direction_id=None,
            transition=Transition(
                level=TransitionLevel.CAMPAIGN,
                from_state=Campaign.WRITING,
                to_state=Campaign.AUDIT,
            ),
            reason=REASON,
        ),
    )
