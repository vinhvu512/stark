"""Train a linear model on data/train.csv and save model.json to --out.

The campaign's entry point, called by the fixed run.sh. Hyperparameters come from conf/config.json.
Prints ARF_METRIC lines for the training loss and, in a debug run, an ARF_ESTIMATE of the full run.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from data import read_rows
from train import train

DEBUG_EPOCHS = 5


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
