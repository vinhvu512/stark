"""Minibatch SGD for a linear model."""

from __future__ import annotations

import json
import random

from data import iterate_batches
from loss import residual_gradient
from weights import ResidualHistory

WARMUP_EPOCHS = 5


def calculate_mse(
    xs: list[list[float]], ys: list[float], weights: list[float], bias: float
) -> float:
    return sum(
        (sum(w * v for w, v in zip(weights, x, strict=True)) + bias - y) ** 2
        for x, y in zip(xs, ys, strict=True)
    ) / len(xs)


def train(
    xs: list[list[float]], ys: list[float], config: dict[str, float], *, seed: int, epochs: int
) -> tuple[list[float], float]:
    rng = random.Random(seed)
    weights = [rng.gauss(0.0, 0.01) for _ in xs[0]]
    bias, lr = 0.0, config["lr"]
    history = ResidualHistory(len(xs), config["history_decay"])
    for epoch in range(epochs):
        cutoff = history.calculate_cutoff(0.9) if epoch >= WARMUP_EPOCHS else float("inf")
        for batch_xs, batch_ys, batch_ids in iterate_batches(xs, ys, int(config["batch"]), rng):
            grad = [0.0] * len(weights)
            grad_b = 0.0
            for x, y, sample_id in zip(batch_xs, batch_ys, batch_ids, strict=True):
                residual = sum(w * v for w, v in zip(weights, x, strict=True)) + bias - y
                history.update(sample_id, residual)
                weight = history.calculate_weight(sample_id, cutoff)
                g = residual_gradient(residual, config) * weight
                grad = [a + g * v for a, v in zip(grad, x, strict=True)]
                grad_b += g
            weights = [w - lr * a / len(batch_xs) for w, a in zip(weights, grad, strict=True)]
            bias -= lr * grad_b / len(batch_xs)
        if epoch % 50 == 0 or epoch == epochs - 1:
            line = {"kind": "train", "name": "train_mse", "step": epoch, "seed": seed}
            line["value"] = calculate_mse(xs, ys, weights, bias)
            print("ARF_METRIC " + json.dumps(line))
            mass = history.calculate_top_decile_mass(history.calculate_cutoff(0.9))
            reading = {"kind": "mechanism", "name": "top_decile_weight_mass", "value": mass}
            print("ARF_METRIC " + json.dumps({**reading, "step": epoch, "seed": seed}))
    return weights, bias
