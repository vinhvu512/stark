"""A stand-in training job: fits y = a*x + b with SGD, checkpointing like a real one would.

Standard library only, so it runs in a plain Python image. Folders default to the job's mounts.
"""

import argparse
import json
import os
import random
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import FrameType
from typing import TextIO

TRUE_SLOPE = 3.0
TRUE_INTERCEPT = -1.0
LEARNING_RATE = 0.05
SIGTERM_EXIT_CODE = 143


class Model:
    def __init__(self, step: int = 0, slope: float = 0.0, intercept: float = 0.0) -> None:
        self.step = step
        self.slope = slope
        self.intercept = intercept

    def to_checkpoint(self) -> dict[str, float]:
        return {"step": self.step, "slope": self.slope, "intercept": self.intercept}


def read_arguments(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--steps", type=int, default=20)
    parser.add_argument("--checkpoint-every", type=int, default=5)
    parser.add_argument("--step-seconds", type=float, default=0.0)
    parser.add_argument("--fail-at-step", type=int)
    parser.add_argument("--ignore-sigterm", action="store_true")
    parser.add_argument("--spam-log-bytes", type=int, default=0)
    parser.add_argument("--many-files", type=int, default=0)
    parser.add_argument("--unreadable-checkpoint", action="store_true")
    parser.add_argument("--write-resume", action="store_true")
    parser.add_argument("--plant-link", help="link /checkpoints/link to this path")
    parser.add_argument("--probe-isolation", action="store_true")
    parser.add_argument("--checkpoints", type=Path, default=Path("/checkpoints"))
    parser.add_argument("--outputs", type=Path, default=Path("/outputs"))
    parser.add_argument("--resume", type=Path, default=Path("/resume"))
    return parser.parse_args(argv)


def find_newest_checkpoint(folder: Path) -> Model | None:
    if not folder.is_dir():
        return None
    checkpoints = sorted(folder.glob("step-*.json"), key=lambda path: int(path.stem[5:]))
    if not checkpoints:
        return None
    saved = json.loads(checkpoints[-1].read_text())
    return Model(int(saved["step"]), float(saved["slope"]), float(saved["intercept"]))


def save_checkpoint(model: Model, folder: Path) -> None:
    temporary = folder / f".step-{model.step}.json.tmp"
    temporary.write_text(json.dumps(model.to_checkpoint()))
    os.replace(temporary, folder / f"step-{model.step}.json")


def calculate_loss_and_update(model: Model, rng: random.Random) -> float:
    x = rng.uniform(-1, 1)
    error = model.slope * x + model.intercept - (TRUE_SLOPE * x + TRUE_INTERCEPT)
    model.slope -= LEARNING_RATE * 2 * error * x
    model.intercept -= LEARNING_RATE * 2 * error
    return error * error


def save_side_effects(arguments: argparse.Namespace) -> None:
    """The heavy or hostile things some tests ask a job to do before training."""
    if arguments.spam_log_bytes:
        line = "x" * 1023
        for _ in range(arguments.spam_log_bytes // 1024):
            print(line)
    for index in range(arguments.many_files):
        (arguments.outputs / f"file-{index}.txt").write_text(str(index))
    if arguments.unreadable_checkpoint:
        locked = arguments.checkpoints / "locked.bin"
        locked.write_bytes(b"secret")
        locked.chmod(0)
    if arguments.plant_link:
        (arguments.checkpoints / "link").symlink_to(arguments.plant_link)
    if arguments.write_resume:
        (arguments.resume / "planted.txt").write_text("should not be possible")
    if arguments.probe_isolation:
        save_isolation_probe(arguments.outputs)


def save_isolation_probe(outputs: Path) -> None:
    probe = {
        "uid": os.getuid(),
        "cap_eff": _read_effective_capabilities(),
        "network": _try_network(),
        "root_writable": _is_writable(Path("/")),
        "code_writable": _is_writable(Path("/code")),
        "tmp_mount": _read_mount_options("/tmp"),
    }
    (outputs / "isolation.json").write_text(json.dumps(probe))


def _read_effective_capabilities() -> str:
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith("CapEff:"):
            return line.split()[1]
    return "unknown"


def _try_network() -> str:
    try:
        socket.create_connection(("1.1.1.1", 53), timeout=2).close()
    except OSError as error:
        return type(error).__name__
    return "connected"


def _is_writable(folder: Path) -> bool:
    try:
        (folder / ".probe").write_text("x")
    except OSError:
        return False
    return True


def _read_mount_options(target: str) -> str:
    for line in Path("/proc/mounts").read_text().splitlines():
        fields = line.split()
        if fields[1] == target:
            return fields[3]
    return ""


def save_gpu_names(outputs: Path) -> None:
    try:
        names = subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return
    (outputs / "gpus.txt").write_text(names.stdout)


def post_training(arguments: argparse.Namespace) -> int:
    model = (
        find_newest_checkpoint(arguments.checkpoints)
        or find_newest_checkpoint(arguments.resume)
        or Model()
    )
    stop_requested: list[bool] = []

    def request_stop(_signal: int, _frame: FrameType | None) -> None:
        stop_requested.append(True)

    if not arguments.ignore_sigterm:
        signal.signal(signal.SIGTERM, request_stop)
    save_side_effects(arguments)
    save_gpu_names(arguments.outputs)
    print(f"starting at step {model.step}", flush=True)
    with (arguments.outputs / "metrics.jsonl").open("a") as metrics:
        exit_code = post_steps(model, arguments, metrics, stop_requested)
    if exit_code == 0:
        print(f"done at step {model.step}", flush=True)
    return exit_code


def post_steps(
    model: Model, arguments: argparse.Namespace, metrics: TextIO, stop_requested: list[bool]
) -> int:
    rng = random.Random(model.step)
    while model.step < arguments.steps:
        if stop_requested:
            save_checkpoint(model, arguments.checkpoints)
            return SIGTERM_EXIT_CODE
        if arguments.fail_at_step == model.step:
            print(f"failing at step {model.step}", file=sys.stderr, flush=True)
            return 1
        model.step += 1
        loss = calculate_loss_and_update(model, rng)
        metrics.write(json.dumps({"step": model.step, "loss": loss}) + "\n")
        metrics.flush()
        if model.step % arguments.checkpoint_every == 0:
            save_checkpoint(model, arguments.checkpoints)
        time.sleep(arguments.step_seconds)
    save_checkpoint(model, arguments.checkpoints)
    return 0


if __name__ == "__main__":
    sys.exit(post_training(read_arguments(sys.argv[1:])))
