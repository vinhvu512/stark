import datetime
from typing import Any

import pytest

from arf.jobrunner.evaluator_run import (
    assert_files_unchanged,
    calculate_scored_files_sha256,
    to_attempt_name,
    to_evaluator_snapshot,
    to_job_scores,
)
from arf.jobrunner.job_end import StoredTree
from arf.jobrunner.settings import EvaluatorSettings
from arf.schemas.job_runner import ScoringError
from arf.schemas.jobs import JobReport, StoredFile

EVALUATOR = EvaluatorSettings(
    folder="/srv/evaluator",
    image="python:3.12-slim@sha256:" + "a" * 64,
    command=("python3", "evaluate.py"),
)
CHECKPOINT = StoredFile(path="jobs/job-1/checkpoints/model.json", sha256="b" * 64, size_bytes=4)
NOW = datetime.datetime(2026, 12, 5, tzinfo=datetime.UTC)


def to_report(**changes: Any) -> JobReport:
    fields: dict[str, Any] = {
        "job_id": "job-1",
        "campaign_id": "campaign-1",
        "direction_id": None,
        "state": "succeeded",
        "failure_reason": None,
        "exit_code": 0,
        "started_at": NOW,
        "finished_at": NOW,
        "gpu_indices": (),
        "gpu_hours": 0.0,
        "checkpoints": (CHECKPOINT,),
        "outputs": (),
        "skipped_paths": (),
        "unlisted_path_count": 0,
        "log_path": "jobs/job-1/log.txt",
    }
    return JobReport.model_validate({**fields, **changes})


def to_tree(snapshot: str | None, tree_sha256: str, **changes: Any) -> dict[str, object]:
    entry = {"path": "evaluate.py", "sha256": "c" * 64, "size_bytes": 3, "is_executable": False}
    tree: dict[str, object] = {"files": [entry], "skipped": [], "unlisted": 0}
    return {**tree, "snapshot": snapshot, "tree_sha256": tree_sha256, **changes}


def test_a_snapshot_named_after_its_tree_gives_the_evaluator_hash() -> None:
    snapshot = to_evaluator_snapshot(
        to_tree("/srv/arf/evaluators/" + "d" * 64, "d" * 64), EVALUATOR
    )

    assert snapshot.path.endswith("d" * 64)
    assert len(snapshot.evaluator_hash) == 64


def test_a_snapshot_changed_after_it_was_made_is_refused() -> None:
    with pytest.raises(ScoringError, match="changed after it was made"):
        to_evaluator_snapshot(to_tree("/srv/arf/evaluators/" + "d" * 64, "e" * 64), EVALUATOR)


def test_an_incomplete_snapshot_is_refused() -> None:
    with pytest.raises(ScoringError, match="caps"):
        to_evaluator_snapshot(to_tree(None, "d" * 64, skipped=["big.bin"]), EVALUATOR)


def test_files_must_match_the_report_exactly() -> None:
    report = to_report()
    same = StoredTree(files=(CHECKPOINT,), skipped_paths=(), unlisted_count=0)
    empty = StoredTree(files=(), skipped_paths=(), unlisted_count=0)
    assert_files_unchanged(report, (same, empty))
    changed = same._replace(files=(CHECKPOINT.model_copy(update={"sha256": "f" * 64}),))

    with pytest.raises(ScoringError, match="changed"):
        assert_files_unchanged(report, (changed, empty))
    with pytest.raises(ScoringError, match="changed"):
        assert_files_unchanged(report, (same, empty._replace(unlisted_count=1)))


def test_the_scored_files_digest_follows_the_files() -> None:
    other = CHECKPOINT.model_copy(update={"sha256": "f" * 64})

    assert calculate_scored_files_sha256(to_report()) != calculate_scored_files_sha256(
        to_report(checkpoints=(other,))
    )


def test_a_container_of_another_runner_names_no_attempt() -> None:
    labels = {"arf.root": "abc", "arf.job_id": "job-1", "arf.attempt": "x"}

    assert to_attempt_name(labels, root_tag="abc", job_id="job-1") == "x"
    with pytest.raises(ScoringError, match="another job runner"):
        to_attempt_name(labels, root_tag="other", job_id="job-1")


def test_output_breaking_the_contract_is_a_scoring_error() -> None:
    report = to_report()
    with pytest.raises(ScoringError, match="wrote no scores"):
        to_job_scores(report, None, evaluator_hash="e" * 64, scored_at=NOW)
    with pytest.raises(ScoringError, match="scores.json"):
        to_job_scores(report, b"[]", evaluator_hash="e" * 64, scored_at=NOW)
    job_scores = to_job_scores(
        report,
        b'{"scores": [{"metric": "mse", "score": 1.0}]}',
        evaluator_hash="e" * 64,
        scored_at=NOW,
    )
    assert job_scores.scored_files_sha256 == calculate_scored_files_sha256(report)
