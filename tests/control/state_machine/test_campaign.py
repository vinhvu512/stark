import itertools

import pytest

from arf.control.state_machine.campaign import (
    IllegalTransitionError,
    build_campaign_transition,
    to_stable_text,
)
from arf.control.state_machine.campaign_rules import build_snapshot_transition
from arf.control.state_machine.snapshot import CampaignSnapshot
from arf.control.state_machine.triggers import (
    AuditFinding,
    AuditOutcome,
    BudgetSpent,
    CampaignTrigger,
    ConfirmationHeld,
    ContractReady,
    DraftComplete,
    ExploreExhausted,
    Gate,
    GateDecision,
    LeaderFailed,
    ShortlistApproved,
    ShortlistDry,
    ShortlistReady,
    Trigger,
)
from arf.schemas.campaign_state import CampaignStage, CampaignState, DirectionStage

from .conftest import REASON, build_campaign, build_direction, build_idea, build_snapshot

Stage = CampaignStage


def gate(gate_id: Gate, *, is_approved: bool) -> GateDecision:
    return GateDecision(gate=gate_id, is_approved=is_approved, reason=REASON)


def audit(kind: AuditOutcome) -> AuditFinding:
    return AuditFinding(kind=kind, reason=REASON)


SHORTLIST = ShortlistApproved(ideas=(build_idea(1), build_idea(2)), reason=REASON)
WIN = ConfirmationHeld(direction_id="d001", reason=REASON)
# SD §4.1, campaign transitions, in the SD's order.
SD_CAMPAIGN_ROWS: list[tuple[CampaignStage, Trigger, CampaignStage]] = [
    (Stage.INTAKE, ContractReady(reason=REASON), Stage.AWAITING_G0),
    (Stage.AWAITING_G0, gate(Gate.G0, is_approved=True), Stage.EXPLORE),
    (Stage.AWAITING_G0, gate(Gate.G0, is_approved=False), Stage.INTAKE),
    (Stage.EXPLORE, ShortlistReady(reason=REASON), Stage.AWAITING_G1),
    (Stage.EXPLORE, ExploreExhausted(reason=REASON), Stage.STOPPED),
    (Stage.AWAITING_G1, SHORTLIST, Stage.PORTFOLIO),
    (Stage.AWAITING_G1, gate(Gate.G1, is_approved=False), Stage.EXPLORE),
    (Stage.PORTFOLIO, WIN, Stage.WRITING),
    (Stage.PORTFOLIO, ShortlistDry(reason=REASON), Stage.EXPLORE),
    (Stage.PORTFOLIO, BudgetSpent(reason=REASON), Stage.STOPPED),
    (Stage.WRITING, DraftComplete(reason=REASON), Stage.AUDIT),
    (Stage.AUDIT, audit(AuditOutcome.REWRITE), Stage.WRITING),
    (Stage.AUDIT, audit(AuditOutcome.RERUN), Stage.PORTFOLIO),
    (Stage.AUDIT, audit(AuditOutcome.PASSED), Stage.AWAITING_G2),
    (Stage.AWAITING_G2, gate(Gate.G2, is_approved=True), Stage.SUBMITTED),
    (Stage.AWAITING_G2, gate(Gate.G2, is_approved=False), Stage.WRITING),
]
CAMPAIGN_TRIGGERS: list[CampaignTrigger] = [
    ContractReady(reason=REASON),
    ShortlistReady(reason=REASON),
    ExploreExhausted(reason=REASON),
    ShortlistDry(reason=REASON),
    BudgetSpent(reason=REASON),
    DraftComplete(reason=REASON),
    *(gate(gate_id, is_approved=is_approved) for gate_id in Gate for is_approved in (True, False)),
    SHORTLIST,
    *(audit(kind) for kind in AuditOutcome),
]
LEGAL_PAIRS = [(from_stage, trigger) for from_stage, trigger, _ in SD_CAMPAIGN_ROWS]
ILLEGAL_PAIRS = [
    (stage, trigger)
    for stage, trigger in itertools.product(Stage, CAMPAIGN_TRIGGERS)
    if (stage, trigger) not in LEGAL_PAIRS
]


def build_row_snapshot(stage: CampaignStage) -> CampaignSnapshot:
    """A snapshot the row's stage accepts: a winner after Portfolio, one confirming in it."""
    if stage in {Stage.WRITING, Stage.AUDIT, Stage.AWAITING_G2}:
        return build_snapshot(stage, build_direction("d001", DirectionStage.WON))
    if stage is Stage.PORTFOLIO:
        return build_snapshot(stage, build_direction("d001", DirectionStage.CONFIRM))
    return build_snapshot(stage)


@pytest.mark.parametrize(("from_stage", "trigger", "to_stage"), SD_CAMPAIGN_ROWS)
def test_each_sd_campaign_row_moves_the_campaign(
    from_stage: CampaignStage, trigger: Trigger, to_stage: CampaignStage
) -> None:
    change = build_snapshot_transition(build_row_snapshot(from_stage), trigger)

    assert change.snapshot.campaign == CampaignState(
        stage=to_stage, visits=sorted_visits(from_stage, to_stage)
    )
    campaign_transition = change.changes[0].transition
    assert campaign_transition is not None
    assert (campaign_transition.from_state, campaign_transition.to_state) == (from_stage, to_stage)


@pytest.mark.parametrize(
    ("from_stage", "trigger", "to_stage"),
    [row for row in SD_CAMPAIGN_ROWS if row[1] is not WIN],
)
def test_each_campaign_trigger_row_is_a_row_of_the_campaign_machine(
    from_stage: CampaignStage, trigger: CampaignTrigger, to_stage: CampaignStage
) -> None:
    moved_state = build_campaign_transition(build_campaign(from_stage), trigger)

    assert moved_state.stage is to_stage


@pytest.mark.parametrize(("stage", "trigger"), ILLEGAL_PAIRS)
def test_every_other_stage_and_trigger_pair_is_illegal(
    stage: CampaignStage, trigger: CampaignTrigger
) -> None:
    with pytest.raises(IllegalTransitionError):
        build_campaign_transition(build_campaign(stage), trigger)


def test_a_g1_approval_sent_as_a_gate_decision_is_illegal() -> None:
    with pytest.raises(IllegalTransitionError, match="awaiting_g1"):
        build_campaign_transition(
            build_campaign(Stage.AWAITING_G1), gate(Gate.G1, is_approved=True)
        )


def test_a_gate_decision_for_another_gate_is_illegal() -> None:
    with pytest.raises(IllegalTransitionError, match="awaiting_g0 does not accept GateDecision"):
        build_campaign_transition(
            build_campaign(Stage.AWAITING_G0), gate(Gate.G1, is_approved=False)
        )


@pytest.mark.parametrize("stage", [Stage.SUBMITTED, Stage.STOPPED])
@pytest.mark.parametrize("trigger", [*CAMPAIGN_TRIGGERS, WIN])
def test_terminal_stages_accept_nothing(stage: CampaignStage, trigger: Trigger) -> None:
    snapshot = build_snapshot(stage, build_direction("d001", DirectionStage.CONFIRM))

    with pytest.raises(IllegalTransitionError):
        build_snapshot_transition(snapshot, trigger)


def test_visits_count_up_on_each_entry() -> None:
    rejected = build_campaign_transition(
        build_campaign_transition(build_campaign(Stage.INTAKE), ContractReady(reason=REASON)),
        gate(Gate.G0, is_approved=False),
    )
    resubmitted = build_campaign_transition(rejected, ContractReady(reason=REASON))

    assert rejected.visits == ((Stage.AWAITING_G0, 1), (Stage.INTAKE, 2))
    assert resubmitted.visits == ((Stage.AWAITING_G0, 2), (Stage.INTAKE, 2))


def test_a_blank_reason_is_refused() -> None:
    with pytest.raises(ValueError, match="reason"):
        ContractReady(reason=" ")


def sorted_visits(
    from_stage: CampaignStage, to_stage: CampaignStage
) -> tuple[tuple[CampaignStage, int], ...]:
    return tuple(sorted({from_stage: 1, to_stage: 1}.items()))


def test_the_stable_text_of_a_trigger_lists_set_members_in_sorted_order() -> None:
    trigger = LeaderFailed(reason="r", direction_ids=frozenset({"d003", "d001", "d002"}))
    assert to_stable_text(trigger) == (
        "LeaderFailed(reason='r', direction_ids=['d001', 'd002', 'd003'])"
    )
