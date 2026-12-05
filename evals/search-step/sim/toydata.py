"""The toy task's data: a linear target with Gaussian noise; 10% of training rows are outliers.

Deterministic (fixed seed). The training split carries the outliers; the test split is clean and
lives outside every worker's checkout, the way the real evaluator's data does.
Usage: python toydata.py --train <train.csv> --test <test.csv> [--selection <selection.csv>]
"""

from __future__ import annotations

import argparse
import csv
import random
from pathlib import Path

FEATURES = 5
WEIGHTS = (1.5, -2.0, 0.7, 3.1, -0.4)
BIAS = 0.8
NOISE = 0.3
OUTLIER_SHARE, OUTLIER_SHIFT = 0.1, 12.0
DATA_SEED = 2026


def build_rows(count: int, rng: random.Random, *, outliers: bool) -> list[list[float]]:
    rows: list[list[float]] = []
    for _ in range(count):
        x = [rng.uniform(-2.0, 2.0) for _ in range(FEATURES)]
        y = sum(w * v for w, v in zip(WEIGHTS, x, strict=True)) + BIAS + rng.gauss(0.0, NOISE)
        if outliers and rng.random() < OUTLIER_SHARE:
            y += OUTLIER_SHIFT * rng.choice((-1.0, 1.0)) * rng.uniform(0.5, 1.5)
        rows.append([*x, y])
    return rows


def save_rows(path: Path, rows: list[list[float]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([*(f"x{i + 1}" for i in range(FEATURES)), "y"])
        writer.writerows([[f"{v:.6f}" for v in row] for row in rows])


def save_splits(train: Path, test: Path, selection: Path | None = None) -> None:
    """Train (with outliers), the clean report split, and optionally a clean selection split."""
    rng = random.Random(DATA_SEED)
    save_rows(train, build_rows(400, rng, outliers=True))
    save_rows(test, build_rows(200, rng, outliers=False))
    if selection is not None:
        save_rows(selection, build_rows(200, random.Random(DATA_SEED + 1), outliers=False))


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--train", required=True)
    parser.add_argument("--test", required=True)
    parser.add_argument("--selection", help="also write a clean selection split here")
    args = parser.parse_args()
    selection = Path(args.selection) if args.selection else None
    save_splits(Path(args.train), Path(args.test), selection)


if __name__ == "__main__":
    main()
