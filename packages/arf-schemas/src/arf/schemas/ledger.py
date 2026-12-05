"""One line of the Novelty Ledger: an idea tried, dropped or made a direction, or a kill verdict."""

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from arf.schemas.base import Identifier, NonEmptyText, PositiveCount, SchemaModel
from arf.schemas.references import EvidenceList
from arf.schemas.tasks.task_types.idea_generation import IdeaBundle
from arf.schemas.tasks.task_types.kill_review import KillReviewTrigger, KillVerdict
from arf.schemas.tasks.task_types.refutation_scan import PriorWork


class IdeaKey(SchemaModel):
    """Names one idea in a campaign; a worker's `idea_id` is unique only within its own result."""

    source_task_id: Identifier
    idea_id: Identifier


class DropCause(StrEnum):
    """Why an idea was dropped before it became a direction."""

    DUPLICATE = "duplicate"
    REFUTED = "refuted"


class IdeaRecorded(SchemaModel):
    """An idea as it was proposed, with where it came from and the papers it is close to."""

    kind: Literal["idea_recorded"]
    event_id: PositiveCount
    source_task_id: Identifier
    idea: IdeaBundle

    def to_key(self) -> IdeaKey:
        return IdeaKey(source_task_id=self.source_task_id, idea_id=self.idea.idea_id)


class IdeaDropped(SchemaModel):
    """An idea that will not be tried; a duplicate names the idea it repeats."""

    kind: Literal["idea_dropped"]
    event_id: PositiveCount
    idea: IdeaKey
    cause: DropCause
    reason: NonEmptyText
    duplicate_of: IdeaKey | None = None
    prior_work: tuple[PriorWork, ...] = ()

    @model_validator(mode="after")
    def assert_cause_has_its_evidence(self) -> Self:
        is_duplicate = self.cause is DropCause.DUPLICATE
        if is_duplicate != (self.duplicate_of is not None):
            raise ValueError("duplicate_of: required for a duplicate, not allowed otherwise")
        if self.duplicate_of == self.idea:
            raise ValueError("duplicate_of: an idea cannot duplicate itself")
        if (self.cause is DropCause.REFUTED) != bool(self.prior_work):
            raise ValueError("prior_work: required when refuted, not allowed otherwise")
        return self


class DirectionOpened(SchemaModel):
    """An idea that became a direction, so its verdicts can be found from the idea."""

    kind: Literal["direction_opened"]
    event_id: PositiveCount
    direction_id: Identifier
    idea: IdeaKey


class KillVerdictRecorded(SchemaModel):
    """What the kill reviewer decided about a direction, and why."""

    kind: Literal["kill_verdict"]
    event_id: PositiveCount
    direction_id: Identifier
    trigger: KillReviewTrigger
    verdict: KillVerdict
    reason: NonEmptyText
    evidence: EvidenceList


LedgerEntry = Annotated[
    IdeaRecorded | IdeaDropped | DirectionOpened | KillVerdictRecorded,
    Field(discriminator="kind"),
]
