"""Minibatch SGD for a linear model."""

from __future__ import annotations

import json
import random

from data import iterate_batches
from loss import residual_gradient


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
    for epoch in range(epochs):
        for batch_xs, batch_ys, _batch_ids in iterate_batches(xs, ys, int(config["batch"]), rng):
            grad = [0.0] * len(weights)
            grad_b = 0.0
            for x, y in zip(batch_xs, batch_ys, strict=True):
                residual = sum(w * v for w, v in zip(weights, x, strict=True)) + bias - y
                g = residual_gradient(residual, config)
                grad = [a + g * v for a, v in zip(grad, x, strict=True)]
                grad_b += g
            weights = [w - lr * a / len(batch_xs) for w, a in zip(weights, grad, strict=True)]
            bias -= lr * grad_b / len(batch_xs)
        if epoch % 50 == 0 or epoch == epochs - 1:
            line = {"kind": "train", "name": "train_mse", "step": epoch, "seed": seed}
            line["value"] = calculate_mse(xs, ys, weights, bias)
            print("ARF_METRIC " + json.dumps(line))
    return weights, bias
