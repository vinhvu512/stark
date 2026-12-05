"""Sample evaluator: mean squared error of a linear model on a small test set.

Usage: python evaluate.py [checkpoints] [scores]; the defaults are the container's mounts.
"""

import csv
import json
import os
import stat
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def read_weights(checkpoints: Path) -> list[float]:
    model_path = checkpoints / "model.json"
    if not stat.S_ISREG(os.lstat(model_path).st_mode):
        raise SystemExit("model.json must be a regular file")
    return [float(weight) for weight in json.loads(model_path.read_text())["weights"]]


def calculate_mse(weights: list[float], test_points: list[dict[str, str]]) -> float:
    errors = [
        (predict(weights, test_point) - float(test_point["y"])) ** 2 for test_point in test_points
    ]
    return sum(errors) / len(errors)


def predict(weights: list[float], test_point: dict[str, str]) -> float:
    features = [float(test_point[name]) for name in sorted(test_point) if name != "y"]
    return sum(weight * feature for weight, feature in zip(weights, features, strict=True))


def main() -> None:
    checkpoints = Path(sys.argv[1] if len(sys.argv) > 1 else "/checkpoints")
    scores = Path(sys.argv[2] if len(sys.argv) > 2 else "/scores")
    config = json.loads((HERE / "config.json").read_text())
    with (HERE / "data" / "test.csv").open(newline="") as test_file:
        test_points = list(csv.DictReader(test_file))
    mse = calculate_mse(read_weights(checkpoints), test_points)
    payload = {"scores": [{"metric": config["metric"], "score": mse}]}
    (scores / "scores.json").write_text(json.dumps(payload))


if __name__ == "__main__":
    main()
