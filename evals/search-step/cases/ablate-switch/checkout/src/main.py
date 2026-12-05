"""Train a linear model on data/train.csv with minibatch SGD and save model.json to --out.

The campaign's entry point, called by the fixed run.sh. Hyperparameters come from conf/config.json.
Prints ARF_METRIC lines for the training loss and, in a debug run, an ARF_ESTIMATE of the full run.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import time
from pathlib import Path

DEBUG_EPOCHS = 5


def read_rows(path: Path) -> tuple[list[list[float]], list[float]]:
    xs: list[list[float]] = []
    ys: list[float] = []
    with path.open() as handle:
        for row in csv.DictReader(handle):
            ys.append(float(row.pop("y")))
            xs.append([float(v) for v in row.values()])
    return xs, ys


def residual_gradient(residual: float, config: dict[str, float]) -> float:
    """d loss / d prediction: Huber (linear beyond huber_delta), or squared error."""
    if config.get("loss", "huber") == "mse":
        return residual
    delta = config["huber_delta"]
    return max(-delta, min(delta, residual))


def calculate_top_decile_share(
    xs: list[list[float]],
    ys: list[float],
    weights: list[float],
    bias: float,
    config: dict[str, float],
) -> float:
    """Share of the gradient magnitude from the 10% of rows with the largest residuals."""
    residuals = [
        sum(w * v for w, v in zip(weights, x, strict=True)) + bias - y
        for x, y in zip(xs, ys, strict=True)
    ]
    magnitudes = sorted((abs(residual_gradient(r, config)) for r in residuals), reverse=True)
    top = magnitudes[: max(1, len(magnitudes) // 10)]
    return sum(top) / max(sum(magnitudes), 1e-12)


def train(
    xs: list[list[float]], ys: list[float], config: dict[str, float], *, seed: int, epochs: int
) -> tuple[list[float], float]:
    rng = random.Random(seed)
    weights = [rng.gauss(0.0, 0.01) for _ in xs[0]]
    bias = 0.0
    order = list(range(len(xs)))
    batch_size, lr = int(config["batch"]), config["lr"]
    for epoch in range(epochs):
        rng.shuffle(order)
        for start in range(0, len(order), batch_size):
            batch = order[start : start + batch_size]
            grad = [0.0] * len(weights)
            grad_b = 0.0
            for i in batch:
                residual = sum(w * v for w, v in zip(weights, xs[i], strict=True)) + bias - ys[i]
                g = residual_gradient(residual, config)
                grad = [a + g * v for a, v in zip(grad, xs[i], strict=True)]
                grad_b += g
            weights = [w - lr * a / len(batch) for w, a in zip(weights, grad, strict=True)]
            bias -= lr * grad_b / len(batch)
        if epoch % 50 == 0 or epoch == epochs - 1:
            loss = sum(
                (sum(w * v for w, v in zip(weights, x, strict=True)) + bias - y) ** 2
                for x, y in zip(xs, ys, strict=True)
            ) / len(xs)
            line = {
                "kind": "train",
                "name": "train_mse",
                "value": loss,
                "step": epoch,
                "seed": seed,
            }
            print("ARF_METRIC " + json.dumps(line))
            share = calculate_top_decile_share(xs, ys, weights, bias, config)
            reading = {"kind": "mechanism", "name": "top_decile_gradient_share", "value": share}
            print("ARF_METRIC " + json.dumps({**reading, "step": epoch, "seed": seed}))
    return weights, bias


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()
    config = json.loads(Path("conf/config.json").read_text())
    xs, ys = read_rows(Path("data/train.csv"))
    epochs = DEBUG_EPOCHS if args.debug else int(config["epochs"])
    started = time.time()
    weights, bias = train(xs, ys, config, seed=args.seed, epochs=epochs)
    Path(args.out).mkdir(parents=True, exist_ok=True)
    (Path(args.out) / "model.json").write_text(json.dumps({"w": weights, "b": bias}))
    if args.debug:
        full = (time.time() - started) / DEBUG_EPOCHS * int(config["epochs"])
        print("ARF_ESTIMATE " + json.dumps({"full_run_s": round(full, 2)}))


if __name__ == "__main__":
    main()
