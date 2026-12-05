"""The campaign state machine of SD §4.1: one table row per transition, checked against triggers."""

import dataclasses
from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import assert_never, cast

from arf.control.state_machine.triggers import (
    AuditFinding,
    AuditOutcome,
    BudgetSpent,
    CampaignTrigger,
    ContractReady,
    DraftComplete,
    ExploreExhausted,
    Gate,
    GateDecision,
    ShortlistApproved,
    ShortlistDry,
    ShortlistReady,
)
from arf.schemas.campaign_state import CampaignStage, CampaignState


class IllegalTransitionError(ValueError):
    """A trigger the current state does not accept; the message names the state and the trigger."""

    def __init__(self, stage: StrEnum, trigger: object, *, detail: str = "") -> None:
        suffix = f": {detail}" if detail else ""
        super().__init__(f"{stage} does not accept {to_stable_text(trigger)}{suffix}")
        self.stage = stage
        self.trigger = trigger


def to_stable_text(trigger: object) -> str:
    """Return the trigger's repr with set fields sorted, so it reads the same in every run."""
    if not dataclasses.is_dataclass(trigger) or isinstance(trigger, type):
        return repr(trigger)
    field_texts = (
        f"{field.name}={_to_member_text(getattr(trigger, field.name))}"
        for field in dataclasses.fields(trigger)
    )
    return f"{type(trigger).__name__}({', '.join(field_texts)})"


def _to_member_text(member: object) -> str:
    if not isinstance(member, frozenset):
        return repr(member)
    set_members: frozenset[object] = cast("frozenset[object]", member)
    return repr(sorted(set_members, key=str))


class CampaignCause(StrEnum):
    """Why the campaign moves; the last two come from directions, never from a campaign trigger."""

    CONTRACT_READY = "contract_ready"
    G0_APPROVED = "g0_approved"
    G0_REJECTED = "g0_rejected"
    SHORTLIST_READY = "shortlist_ready"
    EXPLORE_EXHAUSTED = "explore_exhausted"
    G1_APPROVED = "g1_approved"
    G1_REJECTED = "g1_rejected"
    SHORTLIST_DRY = "shortlist_dry"
    BUDGET_SPENT = "budget_spent"
    DRAFT_COMPLETE = "draft_complete"
    AUDIT_REWRITE = "audit_rewrite"
    AUDIT_RERUN = "audit_rerun"
    AUDIT_PASSED = "audit_passed"
    G2_APPROVED = "g2_approved"
    G2_REJECTED = "g2_rejected"
    DIRECTION_WON = "direction_won"
    WINNER_KILLED = "winner_killed"


_Stage = CampaignStage
_Cause = CampaignCause
# The 16 SD rows, then the derived rows: the winner killed sends Writing, Audit or G2 to Portfolio.
CAMPAIGN_TRANSITIONS: Mapping[tuple[CampaignStage, CampaignCause], CampaignStage] = (
    MappingProxyType(
        {
            (_Stage.INTAKE, _Cause.CONTRACT_READY): _Stage.AWAITING_G0,
            (_Stage.AWAITING_G0, _Cause.G0_APPROVED): _Stage.EXPLORE,
            (_Stage.AWAITING_G0, _Cause.G0_REJECTED): _Stage.INTAKE,
            (_Stage.EXPLORE, _Cause.SHORTLIST_READY): _Stage.AWAITING_G1,
            (_Stage.EXPLORE, _Cause.EXPLORE_EXHAUSTED): _Stage.STOPPED,
            (_Stage.AWAITING_G1, _Cause.G1_APPROVED): _Stage.PORTFOLIO,
            (_Stage.AWAITING_G1, _Cause.G1_REJECTED): _Stage.EXPLORE,
            (_Stage.PORTFOLIO, _Cause.DIRECTION_WON): _Stage.WRITING,
            (_Stage.PORTFOLIO, _Cause.SHORTLIST_DRY): _Stage.EXPLORE,
            (_Stage.PORTFOLIO, _Cause.BUDGET_SPENT): _Stage.STOPPED,
            (_Stage.WRITING, _Cause.DRAFT_COMPLETE): _Stage.AUDIT,
            (_Stage.AUDIT, _Cause.AUDIT_REWRITE): _Stage.WRITING,
            (_Stage.AUDIT, _Cause.AUDIT_RERUN): _Stage.PORTFOLIO,
            (_Stage.AUDIT, _Cause.AUDIT_PASSED): _Stage.AWAITING_G2,
            (_Stage.AWAITING_G2, _Cause.G2_APPROVED): _Stage.SUBMITTED,
            (_Stage.AWAITING_G2, _Cause.G2_REJECTED): _Stage.WRITING,
            (_Stage.WRITING, _Cause.WINNER_KILLED): _Stage.PORTFOLIO,
            (_Stage.AUDIT, _Cause.WINNER_KILLED): _Stage.PORTFOLIO,
            (_Stage.AWAITING_G2, _Cause.WINNER_KILLED): _Stage.PORTFOLIO,
        }
    )
)
# Every (from, to) pair a campaign transition may record, whatever its cause.
CAMPAIGN_MOVES: frozenset[tuple[CampaignStage, CampaignStage]] = frozenset(
    (from_stage, to_stage) for (from_stage, _), to_stage in CAMPAIGN_TRANSITIONS.items()
)
# A G1 approval is absent on purpose: it must come as ShortlistApproved, with the ideas.
_GATE_CAUSES: Mapping[tuple[Gate, bool], CampaignCause] = MappingProxyType(
    {
        (Gate.G0, True): _Cause.G0_APPROVED,
        (Gate.G0, False): _Cause.G0_REJECTED,
        (Gate.G1, False): _Cause.G1_REJECTED,
        (Gate.G2, True): _Cause.G2_APPROVED,
        (Gate.G2, False): _Cause.G2_REJECTED,
    }
)
_AUDIT_CAUSES: Mapping[AuditOutcome, CampaignCause] = MappingProxyType(
    {
        AuditOutcome.REWRITE: _Cause.AUDIT_REWRITE,
        AuditOutcome.RERUN: _Cause.AUDIT_RERUN,
        AuditOutcome.PASSED: _Cause.AUDIT_PASSED,
    }
)


def find_campaign_cause(trigger: CampaignTrigger) -> CampaignCause | None:
    """Return the cause a campaign trigger stands for; None for a G1 approval sent as a gate."""
    match trigger:
        case ContractReady():
            return _Cause.CONTRACT_READY
        case ShortlistReady():
            return _Cause.SHORTLIST_READY
        case ExploreExhausted():
            return _Cause.EXPLORE_EXHAUSTED
        case ShortlistDry():
            return _Cause.SHORTLIST_DRY
        case BudgetSpent():
            return _Cause.BUDGET_SPENT
        case DraftComplete():
            return _Cause.DRAFT_COMPLETE
        case GateDecision():
            return _GATE_CAUSES.get((trigger.gate, trigger.is_approved))
        case ShortlistApproved():
            return _Cause.G1_APPROVED
        case AuditFinding():
            return _AUDIT_CAUSES[trigger.kind]
        case _:
            assert_never(trigger)


def build_campaign_transition(state: CampaignState, trigger: CampaignTrigger) -> CampaignState:
    """Return the state `trigger` moves the campaign to; raise IllegalTransitionError if no row."""
    return build_caused_campaign_transition(state, find_campaign_cause(trigger), trigger)


def build_caused_campaign_transition(
    state: CampaignState, cause: CampaignCause | None, trigger: object
) -> CampaignState:
    """Return the state `cause` moves the campaign to, one visit added; `trigger` names the error.

    Raises IllegalTransitionError when no row starts at the current stage with `cause`.
    """
    to_stage = None if cause is None else CAMPAIGN_TRANSITIONS.get((state.stage, cause))
    if to_stage is None:
        raise IllegalTransitionError(state.stage, trigger)
    return CampaignState(stage=to_stage, visits=build_visits_with_entry(state.visits, to_stage))


def build_visits_with_entry[Stage: StrEnum](
    visits: tuple[tuple[Stage, int], ...], stage: Stage
) -> tuple[tuple[Stage, int], ...]:
    """Return `visits` with one more entry into `stage`, sorted by stage."""
    counts = dict(visits)
    counts[stage] = counts.get(stage, 0) + 1
    return tuple(sorted(counts.items()))
