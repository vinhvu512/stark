import pytest
from pydantic import ValidationError

from arf.schemas.cost import Cost, ResourceEstimate, RungEstimate
from arf.schemas.levels import FidelityLevel

PROBE = RungEstimate(
    fidelity_level=FidelityLevel.PROBE,
    gpu_hours=1.0,
    minimum_gpu_type=None,
    tokens=10,
    usd=0.5,
    wall_hours=1.0,
)


def test_estimate_rejects_two_entries_for_one_level() -> None:
    with pytest.raises(ValidationError, match="rungs"):
        ResourceEstimate(rungs=(PROBE, PROBE))


def test_estimate_needs_at_least_one_level() -> None:
    with pytest.raises(ValidationError, match="rungs"):
        ResourceEstimate(rungs=())


def test_cost_rejects_negative_spend() -> None:
    with pytest.raises(ValidationError, match="usd"):
        Cost(input_tokens=0, output_tokens=0, usd=-1.0, gpu_hours=0.0)


def test_cost_rejects_nan() -> None:
    with pytest.raises(ValidationError, match="gpu_hours"):
        Cost(input_tokens=0, output_tokens=0, usd=0.0, gpu_hours=float("nan"))
