"""The campaign's state and each direction's state, and one move between two states."""

from collections.abc import Sequence
from enum import StrEnum
from typing import Literal, Self

from pydantic import field_validator, model_validator

from arf.schemas.base import Identifier, PositiveCount, SchemaModel, assert_unique
from arf.schemas.ledger import IdeaKey


class CampaignStage(StrEnum):
    """Where the whole campaign is."""

    INTAKE = "intake"
    AWAITING_G0 = "awaiting_g0"
    EXPLORE = "explore"
    AWAITING_G1 = "awaiting_g1"
    PORTFOLIO = "portfolio"
    WRITING = "writing"
    AUDIT = "audit"
    AWAITING_G2 = "awaiting_g2"
    SUBMITTED = "submitted"
    STOPPED = "stopped"


class DirectionStage(StrEnum):
    """Where one direction is: proposed, on a ladder level, confirming, or an outcome."""

    PROPOSED = "proposed"
    PROBE = "probe"
    SUBSET = "subset"
    FULL = "full"
    SEEDS = "seeds"
    CONFIRM = "confirm"
    WON = "won"
    PAUSED = "paused"
    KILLED = "killed"


LADDER_STAGES = (
    DirectionStage.PROBE,
    DirectionStage.SUBSET,
    DirectionStage.FULL,
    DirectionStage.SEEDS,
)
ResumableStage = Literal[
    DirectionStage.PROBE,
    DirectionStage.SUBSET,
    DirectionStage.FULL,
    DirectionStage.SEEDS,
    DirectionStage.CONFIRM,
]


class TransitionLevel(StrEnum):
    """Which state machine a transition belongs to."""

    CAMPAIGN = "campaign"
    DIRECTION = "direction"


def _to_sorted_visits[Stage: StrEnum](
    visits: Sequence[tuple[Stage, int]],
) -> tuple[tuple[Stage, int], ...]:
    """One state always dumps to the same bytes; raise ValueError when a stage repeats."""
    assert_unique((stage for stage, _ in visits), field_name="visits")
    return tuple(sorted(visits))


def _assert_stage_visited[Stage: StrEnum](
    stage: Stage, visits: Sequence[tuple[Stage, int]]
) -> None:
    if stage not in {visited for visited, _ in visits}:
        raise ValueError(f"visits: the current stage {stage} has no visit")


class CampaignState(SchemaModel):
    """The campaign's stage and how often it entered each stage; the winner is the Won direction."""

    stage: CampaignStage
    visits: tuple[tuple[CampaignStage, PositiveCount], ...]

    @field_validator("visits")
    @classmethod
    def to_canonical_visits(
        cls, visits: tuple[tuple[CampaignStage, int], ...]
    ) -> tuple[tuple[CampaignStage, int], ...]:
        return _to_sorted_visits(visits)

    @model_validator(mode="after")
    def assert_stage_visited(self) -> Self:
        _assert_stage_visited(self.stage, self.visits)
        return self


class DirectionState(SchemaModel):
    """One direction: the idea it tries, its stage, and the stage a pause stopped it at."""

    direction_id: Identifier
    idea: IdeaKey
    stage: DirectionStage
    paused_at: ResumableStage | None = None
    visits: tuple[tuple[DirectionStage, PositiveCount], ...]

    @field_validator("visits")
    @classmethod
    def to_canonical_visits(
        cls, visits: tuple[tuple[DirectionStage, int], ...]
    ) -> tuple[tuple[DirectionStage, int], ...]:
        return _to_sorted_visits(visits)

    @model_validator(mode="after")
    def assert_paused_at_matches_stage(self) -> Self:
        if (self.stage is DirectionStage.PAUSED) != (self.paused_at is not None):
            raise ValueError("paused_at: required when paused, not allowed otherwise")
        _assert_stage_visited(self.stage, self.visits)
        return self


class Transition(SchemaModel):
    """One move of the campaign or of a direction; `from_state` is None only when a direction opens.

    A new direction opens in Proposed. `paused_at` is set exactly when `to_state` is Paused.
    """

    level: TransitionLevel
    from_state: CampaignStage | DirectionStage | None
    to_state: CampaignStage | DirectionStage
    paused_at: ResumableStage | None = None

    @model_validator(mode="after")
    def assert_states_belong_to_level(self) -> Self:
        is_campaign = self.level is TransitionLevel.CAMPAIGN
        states = (self.to_state,) if self.from_state is None else (self.from_state, self.to_state)
        if any(isinstance(state, CampaignStage) != is_campaign for state in states):
            raise ValueError(f"from_state, to_state: not {self.level} states")
        return self

    @model_validator(mode="after")
    def assert_opening_is_proposed(self) -> Self:
        if self.from_state is not None:
            return self
        if self.to_state is not DirectionStage.PROPOSED:
            raise ValueError("from_state: None only when a direction opens in proposed")
        return self

    @model_validator(mode="after")
    def assert_paused_at_matches_to_state(self) -> Self:
        if (self.to_state is DirectionStage.PAUSED) != (self.paused_at is not None):
            raise ValueError("paused_at: required when pausing, not allowed otherwise")
        return self
