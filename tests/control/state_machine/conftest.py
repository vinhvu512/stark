from arf.control.state_machine.direction import to_resumable_stage
from arf.control.state_machine.snapshot import CampaignSnapshot
from arf.schemas.campaign_state import (
    CampaignStage,
    CampaignState,
    DirectionStage,
    DirectionState,
)
from arf.schemas.ledger import IdeaKey

REASON = "The step's evidence says so."


def build_idea(number: int) -> IdeaKey:
    return IdeaKey(source_task_id="task-003", idea_id=f"idea-{number:02d}")


def build_campaign(stage: CampaignStage) -> CampaignState:
    """A campaign that entered `stage` once and no other stage."""
    return CampaignState(stage=stage, visits=((stage, 1),))


def build_direction(
    direction_id: str, stage: DirectionStage, *, paused_at: DirectionStage | None = None
) -> DirectionState:
    """A direction that entered `stage` once; a paused one stopped at `paused_at`, else Probe."""
    is_paused = stage is DirectionStage.PAUSED
    stopped_at = to_resumable_stage(paused_at or DirectionStage.PROBE)
    return DirectionState(
        direction_id=direction_id,
        idea=build_idea(int(direction_id.removeprefix("d"))),
        stage=stage,
        paused_at=stopped_at if is_paused else None,
        visits=((stage, 1),),
    )


def build_snapshot(stage: CampaignStage, *directions: DirectionState) -> CampaignSnapshot:
    return CampaignSnapshot(campaign=build_campaign(stage), directions=directions)
