import pytest
from pydantic import ValidationError

from arf.schemas.cost import UNKNOWN_USD, Cost, ResourceEstimate, RungEstimate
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


@pytest.mark.parametrize("usd", [-0.5, -1.5, -2.0])
def test_cost_rejects_negative_spend(usd: float) -> None:
    with pytest.raises(ValidationError, match="usd"):
        Cost(input_tokens=0, cached_input_tokens=0, output_tokens=0, usd=usd, gpu_hours=0.0)


def test_cost_may_be_unknown() -> None:
    cost = Cost(
        input_tokens=0, cached_input_tokens=0, output_tokens=0, usd=UNKNOWN_USD, gpu_hours=0.0
    )
    assert cost.usd == -1


def test_cost_rejects_nan() -> None:
    with pytest.raises(ValidationError, match="gpu_hours"):
        Cost(
            input_tokens=0, cached_input_tokens=0, output_tokens=0, usd=0.0, gpu_hours=float("nan")
        )
