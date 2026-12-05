import json
import subprocess
import sys
from pathlib import Path

import pytest

from arf.evaluator.scores import MAX_SCORES_BYTES, to_run_scores

SAMPLE = Path(__file__).parent / "sample_evaluator"


def test_scores_are_read_from_the_contract_shape() -> None:
    run_scores = to_run_scores(b'{"scores": [{"metric": "mse", "score": 0.5}]}')

    assert [(run_score.metric, run_score.score) for run_score in run_scores] == [("mse", 0.5)]


@pytest.mark.parametrize(
    "content",
    [
        b"not json",
        b'{"scores": []}',
        b'{"scores": [{"metric": "mse"}]}',
        b'{"scores": [{"metric": "mse", "score": NaN}]}',
        b'{"scores": [{"metric": "mse", "score": 1.0}], "extra": 1}',
    ],
)
def test_output_that_breaks_the_contract_is_refused(content: bytes) -> None:
    with pytest.raises(ValueError, match="scores.json"):
        to_run_scores(content)


def test_oversize_output_is_refused_before_parsing() -> None:
    with pytest.raises(ValueError, match="over"):
        to_run_scores(b" " * (MAX_SCORES_BYTES + 1))


def test_the_sample_evaluator_writes_scores_the_contract_accepts(tmp_path: Path) -> None:
    checkpoints, scores = tmp_path / "checkpoints", tmp_path / "scores"
    checkpoints.mkdir()
    scores.mkdir()
    (checkpoints / "model.json").write_text(json.dumps({"weights": [2.0]}))

    subprocess.run(
        [sys.executable, "-I", str(SAMPLE / "evaluate.py"), str(checkpoints), str(scores)],
        check=True,
    )

    run_scores = to_run_scores((scores / "scores.json").read_bytes())
    assert [(run_score.metric, run_score.score) for run_score in run_scores] == [("mse", 0.0)]


def test_the_sample_evaluator_refuses_a_linked_checkpoint(tmp_path: Path) -> None:
    (tmp_path / "model.json").symlink_to(SAMPLE / "config.json")

    completed = subprocess.run(
        [sys.executable, "-I", str(SAMPLE / "evaluate.py"), str(tmp_path), str(tmp_path)],
        capture_output=True,
        text=True,
    )

    assert completed.returncode != 0
    assert "regular file" in completed.stderr
