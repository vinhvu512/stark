"""Typed triggers: what the controller observed that may move the campaign or a direction.

Each trigger checks only its own fields; whether the current state accepts it is the machines' call.
"""

from dataclasses import dataclass
from enum import StrEnum

from arf.schemas.campaign_state import LADDER_STAGES, DirectionStage
from arf.schemas.ledger import IdeaKey
from arf.schemas.tasks.task_types.kill_review import KillReviewTrigger


class Gate(StrEnum):
    """The three points where the user decides."""

    G0 = "g0"
    G1 = "g1"
    G2 = "g2"


class AuditOutcome(StrEnum):
    """What the audit found: a fixable claim, numbers that need new runs, or nothing."""

    REWRITE = "rewrite"
    RERUN = "rerun"
    PASSED = "passed"


@dataclass(frozen=True, kw_only=True)
class ReasonedTrigger:
    """A trigger whose `reason` becomes the reason of the events it causes."""

    reason: str

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ValueError(f"{type(self).__name__}.reason: must not be blank")


@dataclass(frozen=True, kw_only=True)
class ContractReady(ReasonedTrigger):
    """The contract and the resource estimate are ready for G0."""


@dataclass(frozen=True, kw_only=True)
class ShortlistReady(ReasonedTrigger):
    """Enough ideas cleared the bar to form a shortlist for G1."""


@dataclass(frozen=True, kw_only=True)
class ExploreExhausted(ReasonedTrigger):
    """The exploration budget ran out and no idea cleared the bar."""


@dataclass(frozen=True, kw_only=True)
class ShortlistDry(ReasonedTrigger):
    """The shortlist ran dry with no winner."""


@dataclass(frozen=True, kw_only=True)
class BudgetSpent(ReasonedTrigger):
    """The approved budget is spent."""


@dataclass(frozen=True, kw_only=True)
class DraftComplete(ReasonedTrigger):
    """A complete draft exists."""


@dataclass(frozen=True, kw_only=True)
class GateDecision(ReasonedTrigger):
    """The user's decision at G0 or G2, or a G1 rejection; `reason` holds the user's notes.

    A G1 approval is `ShortlistApproved`, because it must carry the approved ideas.
    """

    gate: Gate
    is_approved: bool


@dataclass(frozen=True, kw_only=True)
class ShortlistApproved(ReasonedTrigger):
    """The user approved the shortlist at G1; each idea opens one direction, in this order."""

    ideas: tuple[IdeaKey, ...]

    def __post_init__(self) -> None:
        super().__post_init__()
        if not self.ideas:
            raise ValueError("ShortlistApproved.ideas: must not be empty")
        if len(set(self.ideas)) != len(self.ideas):
            raise ValueError("ShortlistApproved.ideas: an idea appears twice")


@dataclass(frozen=True, kw_only=True)
class AuditFinding(ReasonedTrigger):
    """What the audit of the frozen draft found."""

    kind: AuditOutcome


@dataclass(frozen=True, kw_only=True)
class ResourcesAllocated(ReasonedTrigger):
    """The Scheduler can start a proposed direction on the ladder."""

    direction_id: str


@dataclass(frozen=True, kw_only=True)
class AllocatorDecision(ReasonedTrigger):
    """The DirectionAllocator's outcome for every direction at one ladder level, as one step.

    Raises ValueError when `level` is not a ladder level, the sets overlap, or both are empty.
    """

    level: DirectionStage
    promoted: frozenset[str]
    paused: frozenset[str]

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.level not in LADDER_STAGES:
            raise ValueError(f"AllocatorDecision.level: {self.level} is not a ladder level")
        if self.promoted & self.paused:
            raise ValueError("AllocatorDecision: a direction is both promoted and paused")
        if not self.promoted | self.paused:
            raise ValueError("AllocatorDecision: decides for no direction")


@dataclass(frozen=True, kw_only=True)
class LeaderFailed(ReasonedTrigger):
    """The leading direction failed and budget remains: resume these paused directions."""

    direction_ids: frozenset[str]

    def __post_init__(self) -> None:
        super().__post_init__()
        if not self.direction_ids:
            raise ValueError("LeaderFailed.direction_ids: must not be empty")


@dataclass(frozen=True, kw_only=True)
class KillReviewed:
    """The kill reviewer's result for a direction is committed as `review_task_id`.

    The verdict, reason and evidence are read from that committed result, never carried here.
    """

    direction_id: str
    review_task_id: str
    review_trigger: KillReviewTrigger


@dataclass(frozen=True, kw_only=True)
class SeedsPassed(ReasonedTrigger):
    """The direction passed the seeds level."""

    direction_id: str


@dataclass(frozen=True, kw_only=True)
class ConfirmationHeld(ReasonedTrigger):
    """The direction's result held with new seeds."""

    direction_id: str


@dataclass(frozen=True, kw_only=True)
class ConfirmationFailed(ReasonedTrigger):
    """The direction's result did not hold with new seeds; a kill review follows."""

    direction_id: str


@dataclass(frozen=True, kw_only=True)
class InfrastructureFailed(ReasonedTrigger):
    """Every retry of a task of this direction failed: pause it, never kill it."""

    direction_id: str


CampaignTrigger = (
    ContractReady
    | ShortlistReady
    | ExploreExhausted
    | ShortlistDry
    | BudgetSpent
    | DraftComplete
    | GateDecision
    | ShortlistApproved
    | AuditFinding
)
ReasonedDirectionTrigger = (
    ResourcesAllocated
    | AllocatorDecision
    | LeaderFailed
    | SeedsPassed
    | ConfirmationHeld
    | ConfirmationFailed
    | InfrastructureFailed
)
DirectionTrigger = ReasonedDirectionTrigger | KillReviewed
Trigger = CampaignTrigger | DirectionTrigger
