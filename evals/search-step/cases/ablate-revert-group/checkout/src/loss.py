"""The training objective."""

from __future__ import annotations


def residual_gradient(residual: float, config: dict[str, float]) -> float:
    """d loss / d prediction for squared error."""
    del config
    return residual
