"""The whole state at one commit: the campaign and every direction."""

from dataclasses import dataclass

from arf.schemas.campaign_state import CampaignStage, CampaignState, DirectionState


@dataclass(frozen=True)
class CampaignSnapshot:
    """The campaign state and the directions, sorted by id; raises ValueError on an unsorted or
    repeated id. The winner is the direction whose stage is Won.
    """

    campaign: CampaignState
    directions: tuple[DirectionState, ...] = ()

    def __post_init__(self) -> None:
        direction_ids = [direction.direction_id for direction in self.directions]
        if direction_ids != sorted(set(direction_ids)):
            raise ValueError("directions: must be sorted by id, each id once")

    def find_direction(self, direction_id: str) -> DirectionState | None:
        """Return the direction with this id, or None."""
        return next(
            (state for state in self.directions if state.direction_id == direction_id), None
        )


def build_starting_snapshot() -> CampaignSnapshot:
    """Return the one starting state: Intake at visit 1, no directions."""
    starting_campaign = CampaignState(
        stage=CampaignStage.INTAKE, visits=((CampaignStage.INTAKE, 1),)
    )
    return CampaignSnapshot(campaign=starting_campaign)
