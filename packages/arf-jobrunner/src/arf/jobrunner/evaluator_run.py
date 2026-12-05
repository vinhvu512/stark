"""The decisions of a scoring run, apart from the I/O: what may be scored and what came back."""

import datetime
import hashlib
import json
import re
import uuid
from collections.abc import Mapping, Sequence
from typing import NamedTuple, cast

from pydantic import ValidationError

from arf.evaluator.evaluator_hash import EvaluatorFile, calculate_evaluator_hash
from arf.evaluator.scores import to_run_scores
from arf.jobrunner.job_end import StoredTree
from arf.jobrunner.job_folder import JobFolder
from arf.jobrunner.settings import EvaluatorSettings
from arf.schemas.job_runner import ScoringError
from arf.schemas.jobs import JobReport, JobScores, JobState

ATTEMPT_NAME_PATTERN = re.compile(r"^[0-9a-f]{12}-[0-9a-f]{32}(?![\s\S])")


class EvaluatorSnapshot(NamedTuple):
    """A verified, read-only copy of the evaluator on the GPU machine."""

    path: str
    evaluator_hash: str


def to_evaluator_snapshot(
    tree: Mapping[str, object], evaluator: EvaluatorSettings
) -> EvaluatorSnapshot:
    """The snapshot the helper answered with; raise ScoringError unless every file was hashed and
    the snapshot is named after its own tree digest.
    """
    snapshot = tree["snapshot"]
    if tree["skipped"] or tree["unlisted"] or snapshot is None:
        raise ScoringError("evaluator folder holds files past its caps or that cannot be read")
    if str(snapshot).rsplit("/", 1)[-1] != tree["tree_sha256"]:
        raise ScoringError(f"evaluator snapshot {snapshot} changed after it was made")
    files = [
        EvaluatorFile(str(entry["path"]), str(entry["sha256"]), bool(entry["is_executable"]))
        for entry in cast(Sequence[Mapping[str, object]], tree["files"])
    ]
    try:
        evaluator_hash = calculate_evaluator_hash(
            image=evaluator.image, command=evaluator.command, files=files
        )
    except ValueError as error:
        raise ScoringError(f"evaluator folder cannot be hashed: {error}") from None
    return EvaluatorSnapshot(path=str(snapshot), evaluator_hash=evaluator_hash)


def assert_scorable(report: JobReport) -> None:
    """Raise ScoringError unless the job succeeded and every file it left was hashed."""
    if report.state is not JobState.SUCCEEDED:
        raise ScoringError(f"job {report.job_id} ended {report.state}; only a success is scored")
    if report.skipped_paths or report.unlisted_path_count:
        raise ScoringError(f"job {report.job_id} left links, special or unhashed files")


def assert_files_unchanged(report: JobReport, trees: tuple[StoredTree, StoredTree]) -> None:
    """Raise ScoringError when the job's files differ from the ones its report lists."""
    checkpoints, outputs = trees
    is_same = checkpoints.files == report.checkpoints and outputs.files == report.outputs
    if not is_same or any(tree.skipped_paths or tree.unlisted_count for tree in trees):
        raise ScoringError(f"files of job {report.job_id} changed after its report")


def calculate_scored_files_sha256(report: JobReport) -> str:
    """Digest of the checkpoints and outputs the report lists: the bytes a score measured."""
    stored_files = sorted(report.checkpoints + report.outputs, key=lambda stored: stored.path)
    entries = [[stored.path, stored.sha256, stored.size_bytes] for stored in stored_files]
    return hashlib.sha256(json.dumps(entries, separators=(",", ":")).encode()).hexdigest()


def build_attempt_name(evaluator_hash: str) -> str:
    return f"{evaluator_hash[:12]}-{uuid.uuid4().hex}"


def to_attempt_name(labels: Mapping[str, str], *, root_tag: str, job_id: str) -> str:
    """The attempt a scoring container records; raise ScoringError for another runner's one."""
    if labels.get("arf.root") != root_tag or labels.get("arf.job_id") != job_id:
        raise ScoringError(f"scoring container of job {job_id} belongs to another job runner")
    return labels.get("arf.attempt", "")


def get_attempt_folder(folder: JobFolder, attempt_name: str) -> str:
    """The attempt's folder; raise ScoringError for a name this runner never makes."""
    if not ATTEMPT_NAME_PATTERN.match(attempt_name):
        raise ScoringError(f"scoring container names an unknown attempt {attempt_name!r}")
    return f"{folder.path}/scoring/{attempt_name}"


def to_scores_path(folder: JobFolder, evaluator_hash: str) -> str:
    return f"{folder.path}/scores-{evaluator_hash}.json"


def to_job_scores(
    report: JobReport,
    content: bytes | None,
    *,
    evaluator_hash: str,
    scored_at: datetime.datetime,
) -> JobScores:
    """The scores of a run that exited 0; raise ScoringError when its output breaks the contract."""
    if content is None:
        raise ScoringError(f"evaluator wrote no scores for job {report.job_id}")
    try:
        run_scores = to_run_scores(content)
    except ValueError as error:
        raise ScoringError(f"evaluator output for job {report.job_id}: {error}") from None
    try:
        return JobScores(
            job_id=report.job_id,
            campaign_id=report.campaign_id,
            evaluator_hash=evaluator_hash,
            scored_files_sha256=calculate_scored_files_sha256(report),
            scores=run_scores,
            scored_at=scored_at,
        )
    except ValidationError as error:
        raise ScoringError(
            f"evaluator scores for job {report.job_id}: {error.error_count()} problems"
        ) from None
