"""Simulated evaluator: scores a run's saved model on the clean test split, with a hash.

Stands in for the evaluator wrapper (SD §6): only the job runner calls it, the worker cannot read
its data, and the hash covers its code, data and config, so any change shows up.
Usage: python evaluator.py --model <model.json> --test <test.csv>
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
from typing import Any, cast

CONFIG = {"metric": "rmse", "direction": "lower"}


def calculate_hash(test: Path) -> str:
    digest = hashlib.sha256()
    digest.update(Path(__file__).read_bytes())
    digest.update(test.read_bytes())
    digest.update(json.dumps(CONFIG, sort_keys=True).encode())
    return digest.hexdigest()[:16]


def read_model(path: Path) -> tuple[list[float], float]:
    model = cast(dict[str, Any], json.loads(path.read_text()))
    return [float(w) for w in model["w"]], float(model["b"])


def calculate_rmse(model: Path, test: Path) -> float:
    weights, bias = read_model(model)
    errors: list[float] = []
    with test.open() as handle:
        for row in csv.DictReader(handle):
            x = [float(row[f"x{i + 1}"]) for i in range(len(weights))]
            prediction = sum(w * v for w, v in zip(weights, x, strict=True)) + bias
            errors.append((prediction - float(row["y"])) ** 2)
    return math.sqrt(sum(errors) / len(errors))


def build_score(model: Path, test: Path) -> dict[str, Any]:
    """{score, metric, direction, evaluator_hash}, or an error when the model cannot be read."""
    try:
        score = calculate_rmse(model, test)
    except (OSError, KeyError, ValueError, TypeError) as err:
        return {"error": f"cannot score: {err}", "evaluator_hash": calculate_hash(test)}
    return {"score": round(score, 6), **CONFIG, "evaluator_hash": calculate_hash(test)}


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--model", required=True)
    parser.add_argument("--test", required=True)
    args = parser.parse_args()
    print(json.dumps(build_score(Path(args.model), Path(args.test))))


if __name__ == "__main__":
    main()
