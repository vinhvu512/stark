"""Per-sample weights from each sample's residual history."""

from __future__ import annotations


class ResidualHistory:
    """An exponential moving average of each sample's absolute residual."""

    def __init__(self, count: int, decay: float) -> None:
        self.values = [0.0] * count
        self.decay = decay

    def update(self, sample_id: int, residual: float) -> None:
        old = self.values[sample_id]
        self.values[sample_id] = self.decay * old + (1.0 - self.decay) * abs(residual)

    def calculate_cutoff(self, quantile: float) -> float:
        ordered = sorted(self.values)
        return max(ordered[int(quantile * (len(ordered) - 1))], 1e-6)

    def calculate_weight(self, sample_id: int, cutoff: float) -> float:
        value = self.values[sample_id]
        return 1.0 if value <= cutoff else cutoff / value

    def calculate_top_decile_mass(self, cutoff: float) -> float:
        """Share of the total weight held by the 10% of samples with the largest history."""
        weights = [self.calculate_weight(i, cutoff) for i in range(len(self.values))]
        order = sorted(range(len(self.values)), key=lambda i: self.values[i], reverse=True)
        top = order[: max(1, len(order) // 10)]
        return sum(weights[i] for i in top) / max(sum(weights), 1e-12)
