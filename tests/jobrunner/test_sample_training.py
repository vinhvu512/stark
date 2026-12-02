import json
import signal
import subprocess
import sys
import time
from pathlib import Path

SCRIPT = Path(__file__).parent / "sample_training" / "train.py"


def build_folders(root: Path) -> list[str]:
    for name in ("checkpoints", "outputs", "resume"):
        (root / name).mkdir(parents=True, exist_ok=True)
    return [f"--{name}={root / name}" for name in ("checkpoints", "outputs", "resume")]


def train(root: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-I", str(SCRIPT), *build_folders(root), *arguments]
    return subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)


def read_steps(root: Path) -> list[int]:
    lines = (root / "outputs" / "metrics.jsonl").read_text().splitlines()
    return [json.loads(line)["step"] for line in lines]


def test_training_checkpoints_and_learns(tmp_path: Path) -> None:
    finished = train(tmp_path, "--steps", "200", "--checkpoint-every", "50")
    assert finished.returncode == 0
    names = sorted(path.name for path in (tmp_path / "checkpoints").iterdir())
    assert names == ["step-100.json", "step-150.json", "step-200.json", "step-50.json"]
    final = json.loads((tmp_path / "checkpoints" / "step-200.json").read_text())
    assert abs(final["slope"] - 3.0) < 0.5
    assert read_steps(tmp_path) == list(range(1, 201))


def test_training_resumes_from_its_own_checkpoints_first(tmp_path: Path) -> None:
    assert train(tmp_path, "--steps", "10", "--fail-at-step", "7").returncode == 1
    assert train(tmp_path, "--steps", "12").stdout.startswith("starting at step 5")


def test_training_resumes_from_another_jobs_checkpoints(tmp_path: Path) -> None:
    build_folders(tmp_path)
    saved = {"step": 8, "slope": 1.0, "intercept": 0.0}
    (tmp_path / "resume" / "step-8.json").write_text(json.dumps(saved))
    finished = train(tmp_path, "--steps", "10")
    assert finished.stdout.startswith("starting at step 8")
    assert read_steps(tmp_path) == [9, 10]


def test_sigterm_saves_a_checkpoint_and_exits_143(tmp_path: Path) -> None:
    command = [sys.executable, "-I", str(SCRIPT), *build_folders(tmp_path)]
    command += ["--steps", "1000", "--step-seconds", "0.05", "--checkpoint-every", "1000"]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, text=True)
    deadline = time.monotonic() + 30
    while not (tmp_path / "outputs" / "metrics.jsonl").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(0.2)
    process.send_signal(signal.SIGTERM)
    assert process.wait(timeout=30) == 143
    assert list((tmp_path / "checkpoints").glob("step-*.json"))


def test_failure_exits_1_with_a_message(tmp_path: Path) -> None:
    failed = train(tmp_path, "--steps", "10", "--fail-at-step", "3")
    assert failed.returncode == 1
    assert "failing at step 3" in failed.stderr
