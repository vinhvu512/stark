import json
from typing import Any

import pytest

from arf.schemas.campaign_state import (
    LADDER_STAGES,
    CampaignStage,
    CampaignState,
    DirectionStage,
    DirectionState,
    Transition,
)
from arf.schemas.violations import SchemaViolation, to_validated_model

IDEA = {"source_task_id": "task-003", "idea_id": "idea-01"}


def check_campaign(**fields: Any) -> CampaignState:
    return to_validated_model(CampaignState, json.dumps(fields))


def check_direction(**fields: Any) -> DirectionState:
    state = {"direction_id": "d001", "idea": IDEA, "stage": "probe", "visits": [["probe", 1]]}
    state.update(fields)
    return to_validated_model(DirectionState, json.dumps(state))


def check_transition(**fields: Any) -> Transition:
    return to_validated_model(Transition, json.dumps(fields))


def test_the_ladder_is_probe_to_seeds_without_confirm() -> None:
    assert [stage.value for stage in LADDER_STAGES] == ["probe", "subset", "full", "seeds"]
    assert DirectionStage.CONFIRM not in LADDER_STAGES


def test_visits_dump_in_one_order_whatever_order_they_came_in() -> None:
    first = check_campaign(stage="explore", visits=[["intake", 2], ["explore", 1]])
    second = check_campaign(stage="explore", visits=[["explore", 1], ["intake", 2]])
    assert first.model_dump_json() == second.model_dump_json()
    assert to_validated_model(CampaignState, first.model_dump_json()) == first
    assert first.visits == ((CampaignStage.EXPLORE, 1), (CampaignStage.INTAKE, 2))


def test_a_stage_counted_twice_is_refused() -> None:
    with pytest.raises(SchemaViolation, match="visits"):
        check_campaign(stage="intake", visits=[["intake", 1], ["intake", 2]])


@pytest.mark.parametrize("visits", [[["intake", 1]], [["explore", 0]]])
def test_the_current_stage_needs_a_counted_visit(visits: list[list[Any]]) -> None:
    with pytest.raises(SchemaViolation, match="visits"):
        check_campaign(stage="explore", visits=visits)


def test_a_campaign_state_has_no_winner_field() -> None:
    with pytest.raises(SchemaViolation, match="winner_id"):
        check_campaign(stage="intake", visits=[["intake", 1]], winner_id="d001")


def test_a_paused_direction_names_where_it_stopped() -> None:
    paused = check_direction(stage="paused", paused_at="confirm", visits=[["paused", 1]])
    assert paused.paused_at is DirectionStage.CONFIRM
    with pytest.raises(SchemaViolation, match="paused_at"):
        check_direction(stage="paused", visits=[["paused", 1]])
    with pytest.raises(SchemaViolation, match="paused_at"):
        check_direction(paused_at="probe")


@pytest.mark.parametrize("paused_at", ["proposed", "won", "paused", "killed"])
def test_a_pause_stops_only_on_the_ladder_or_in_confirm(paused_at: str) -> None:
    with pytest.raises(SchemaViolation, match="paused_at"):
        check_direction(stage="paused", paused_at=paused_at, visits=[["paused", 1]])


def test_a_creation_transition_has_no_from_state_and_opens_in_proposed() -> None:
    opened = check_transition(level="direction", from_state=None, to_state="proposed")
    assert opened.from_state is None
    with pytest.raises(SchemaViolation, match="from_state"):
        check_transition(level="direction", from_state=None, to_state="probe")
    with pytest.raises(SchemaViolation, match="from_state"):
        check_transition(level="campaign", from_state=None, to_state="intake")


@pytest.mark.parametrize(
    ("level", "from_state", "to_state"),
    [
        ("campaign", "probe", "subset"),
        ("campaign", "portfolio", "won"),
        ("direction", "intake", "awaiting_g0"),
        ("direction", "probe", "explore"),
    ],
)
def test_states_must_belong_to_the_transitions_level(
    level: str, from_state: str, to_state: str
) -> None:
    with pytest.raises(SchemaViolation, match="from_state, to_state"):
        check_transition(level=level, from_state=from_state, to_state=to_state)


def test_each_level_accepts_its_own_states() -> None:
    campaign = check_transition(level="campaign", from_state="portfolio", to_state="writing")
    direction = check_transition(level="direction", from_state="seeds", to_state="confirm")
    assert (campaign.from_state, campaign.to_state) == (
        CampaignStage.PORTFOLIO,
        CampaignStage.WRITING,
    )
    assert direction.to_state is DirectionStage.CONFIRM


def test_a_transition_sets_paused_at_exactly_when_it_pauses() -> None:
    pause = check_transition(
        level="direction", from_state="full", to_state="paused", paused_at="full"
    )
    assert pause.paused_at is DirectionStage.FULL
    with pytest.raises(SchemaViolation, match="paused_at"):
        check_transition(level="direction", from_state="full", to_state="paused")
    with pytest.raises(SchemaViolation, match="paused_at"):
        check_transition(
            level="direction", from_state="probe", to_state="subset", paused_at="probe"
        )
