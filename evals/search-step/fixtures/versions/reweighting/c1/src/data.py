"""Read the training split and cut it into shuffled minibatches."""

from __future__ import annotations

import csv
import random
from collections.abc import Iterator
from pathlib import Path

Batch = tuple[list[list[float]], list[float], list[int]]


def read_rows(path: Path) -> tuple[list[list[float]], list[float]]:
    xs: list[list[float]] = []
    ys: list[float] = []
    with path.open() as handle:
        for row in csv.DictReader(handle):
            ys.append(float(row.pop("y")))
            xs.append([float(v) for v in row.values()])
    return xs, ys


def iterate_batches(
    xs: list[list[float]], ys: list[float], size: int, rng: random.Random
) -> Iterator[Batch]:
    """One epoch of shuffled minibatches of features, targets and sample ids."""
    order = list(range(len(xs)))
    rng.shuffle(order)
    for start in range(0, len(order), size):
        batch = order[start : start + size]
        yield [xs[i] for i in batch], [ys[i] for i in batch], batch
