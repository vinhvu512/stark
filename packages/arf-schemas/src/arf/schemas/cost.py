"""Resources: what a task spent and what work is expected to need."""

from typing import Annotated, Self

from pydantic import Field, model_validator

from arf.schemas.base import (
    NonEmptyText,
    NonNegativeCount,
    NonNegativeNumber,
    SchemaModel,
    assert_unique,
)
from arf.schemas.levels import FidelityLevel

# A number no session can spend: the session was killed before it reported its cost.
UNKNOWN_USD = -1.0
UnknownUsd = Annotated[float, Field(ge=UNKNOWN_USD, le=UNKNOWN_USD)]


class Cost(SchemaModel):
    """What one task spent; `input_tokens` leaves out what was read from a cache.

    `usd` is at list price, whatever the account pays. It is `UNKNOWN_USD` when a failed task never
    reported it: never add that to a total, and take the token counts beside it as a minimum.
    """

    input_tokens: NonNegativeCount
    cached_input_tokens: NonNegativeCount
    output_tokens: NonNegativeCount
    usd: NonNegativeNumber | UnknownUsd
    gpu_hours: NonNegativeNumber


class RungEstimate(SchemaModel):
    """What one fidelity level is expected to need; no GPU type means no GPU.

    `tokens` leaves out input read from a cache.
    """

    fidelity_level: FidelityLevel
    gpu_hours: NonNegativeNumber
    minimum_gpu_type: NonEmptyText | None = None
    tokens: NonNegativeCount
    usd: NonNegativeNumber
    wall_hours: NonNegativeNumber


class ResourceEstimate(SchemaModel):
    """Expected needs, at most one entry per fidelity level."""

    rungs: Annotated[tuple[RungEstimate, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def assert_one_entry_per_level(self) -> Self:
        assert_unique((rung.fidelity_level for rung in self.rungs), field_name="rungs")
        return self
