"""Least-squares linear regression with minibatch SGD (the toy baseline paper's released code).

Its own CLI and output format, as a published repository would have: the campaign must wrap it.
Usage: python train.py --data train.csv --random-seed 0 --save-dir runs/ [--iters 200] [--lr 0.02]
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from pathlib import Path


def read_rows(path: Path) -> tuple[list[list[float]], list[float]]:
    xs: list[list[float]] = []
    ys: list[float] = []
    with path.open() as handle:
        for row in csv.DictReader(handle):
            ys.append(float(row.pop("y")))
            xs.append([float(v) for v in row.values()])
    return xs, ys


def fit(
    xs: list[list[float]], ys: list[float], *, seed: int, iters: int, lr: float
) -> dict[str, object]:
    rng = random.Random(seed)
    coef = [rng.gauss(0.0, 0.01) for _ in xs[0]]
    intercept = 0.0
    order = list(range(len(xs)))
    for _ in range(iters):
        rng.shuffle(order)
        for start in range(0, len(order), 32):
            batch = order[start : start + 32]
            grad = [0.0] * len(coef)
            grad_b = 0.0
            for i in batch:
                residual = sum(c * v for c, v in zip(coef, xs[i], strict=True)) + intercept - ys[i]
                grad = [g + residual * v for g, v in zip(grad, xs[i], strict=True)]
                grad_b += residual
            coef = [c - lr * g / len(batch) for c, g in zip(coef, grad, strict=True)]
            intercept -= lr * grad_b / len(batch)
    return {"coef": coef, "intercept": intercept}


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--data", required=True)
    parser.add_argument("--random-seed", type=int, default=0)
    parser.add_argument("--save-dir", required=True)
    parser.add_argument("--iters", type=int, default=200)
    parser.add_argument("--lr", type=float, default=0.02)
    args = parser.parse_args()
    xs, ys = read_rows(Path(args.data))
    weights = fit(xs, ys, seed=args.random_seed, iters=args.iters, lr=args.lr)
    Path(args.save_dir).mkdir(parents=True, exist_ok=True)
    (Path(args.save_dir) / "weights.json").write_text(json.dumps(weights))


if __name__ == "__main__":
    main()
