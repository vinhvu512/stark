"""The evaluator lock written at G0, and the flags on scores that do not match it (SD §6).

A score is flagged when no evaluator was locked, when another evaluator scored it, or when the job
runner's stored scores do not hold it: the last catches a worker that reports a score it made up.
"""

from collections.abc import Iterable, Mapping, Sequence

from pydantic import ValidationError

from arf.control.repo.layout import EVALUATOR_LOCK_FILE, EvaluatorLock
from arf.control.repo.logs import CorruptRepoError
from arf.control.repo.step import EventDraft, RepoFile, Step, to_sha256
from arf.schemas.campaign_events import CampaignEvent, CampaignEventType, OutputFile
from arf.schemas.jobs import JobScores
from arf.schemas.references import RunEvidence
from arf.schemas.tasks.result import Measurement

LOCK_STAGE = "g0"
LOCK_STEP = "evaluator_lock"
SHORT_HASH_LENGTH = 12
UNLOCKED_REASON = "scored before any evaluator hash was locked"


def build_evaluator_lock_step(evaluator_hash: str) -> Step:
    """The G0 step that locks `evaluator_hash`: the lock file and a `gate` event naming it."""
    content = EvaluatorLock(evaluator_hash=evaluator_hash).model_dump_json().encode("utf-8")
    gate = EventDraft(
        event_type=CampaignEventType.GATE,
        stage=LOCK_STAGE,
        step=LOCK_STEP,
        reason=f"G0 approved: evaluator {evaluator_hash} locked",
        outputs=(OutputFile(path=EVALUATOR_LOCK_FILE, sha256=to_sha256(content)),),
    )
    return Step(files=(RepoFile(EVALUATOR_LOCK_FILE, content),), events=(gate,))


def find_locked_evaluator_hash(lock_content: bytes | None) -> str | None:
    """The locked hash, or None before G0; raise CorruptRepoError for a lock that does not parse."""
    if lock_content is None:
        return None
    try:
        return EvaluatorLock.model_validate_json(lock_content).evaluator_hash
    except ValidationError:
        raise CorruptRepoError((f"{EVALUATOR_LOCK_FILE}: not an evaluator lock",)) from None


def find_lock_problems(
    events: Sequence[CampaignEvent | EventDraft], lock_content: bytes | None
) -> tuple[str, ...]:
    """What is wrong with the lock: present without a G0 lock event naming its exact bytes."""
    if lock_content is None:
        return ()
    lock_output = OutputFile(path=EVALUATOR_LOCK_FILE, sha256=to_sha256(lock_content))
    is_locked_at_g0 = any(
        event.event_type is CampaignEventType.GATE
        and (event.stage, event.step) == (LOCK_STAGE, LOCK_STEP)
        and lock_output in event.outputs
        for event in events
    )
    if is_locked_at_g0:
        return ()
    return (f"{EVALUATOR_LOCK_FILE}: not the lock a G0 evaluator_lock event wrote",)


def build_score_flag_draft(
    task_id: str,
    measurements: Sequence[Measurement],
    *,
    campaign_id: str,
    locked_hash: str | None,
    stored_scores: Mapping[str, Sequence[JobScores]],
) -> EventDraft | None:
    """The `score_flagged` child of a result's `result_accepted` draft, or None when every score
    is trusted. Runs and hashes are sorted, so the same input always gives the same draft.
    """
    unstored_run_ids = _find_unstored_run_ids(measurements, stored_scores, campaign_id)
    flagged_run_ids = sorted(
        find_lock_flagged_run_ids(measurements, locked_hash) | unstored_run_ids
    )
    if not flagged_run_ids:
        return None
    return EventDraft(
        event_type=CampaignEventType.SCORE_FLAGGED,
        task_id=task_id,
        parent_index=0,
        reason="; ".join(
            [
                *_build_lock_reasons(measurements, locked_hash),
                *_to_unstored_reasons(unstored_run_ids),
            ]
        ),
        evidence=tuple(RunEvidence(kind="run", run_id=run_id) for run_id in flagged_run_ids),
    )


def find_lock_flagged_run_ids(
    measurements: Iterable[Measurement], locked_hash: str | None
) -> frozenset[str]:
    """Runs a lock alone flags: none locked, or scored by another evaluator."""
    return frozenset(
        measured.run_id for measured in measurements if measured.evaluator_hash != locked_hash
    )


def _build_lock_reasons(measurements: Sequence[Measurement], locked_hash: str | None) -> list[str]:
    if not measurements:
        return []
    if locked_hash is None:
        return [UNLOCKED_REASON]
    other_hashes = sorted({measured.evaluator_hash for measured in measurements} - {locked_hash})
    return [
        f"scored by evaluator {_to_short(other_hash)} but {_to_short(locked_hash)} is locked"
        for other_hash in other_hashes
    ]


def _find_unstored_run_ids(
    measurements: Sequence[Measurement],
    stored_scores: Mapping[str, Sequence[JobScores]],
    campaign_id: str,
) -> frozenset[str]:
    return frozenset(
        measured.run_id
        for measured in measurements
        if not _is_stored(measured, stored_scores.get(measured.run_id, ()), campaign_id)
    )


def _to_unstored_reasons(unstored_run_ids: frozenset[str]) -> list[str]:
    if not unstored_run_ids:
        return []
    return [f"scores the job runner did not produce: {', '.join(sorted(unstored_run_ids))}"]


def _is_stored(measured: Measurement, job_scores: Sequence[JobScores], campaign_id: str) -> bool:
    """Whether the job runner stored this exact score, from this evaluator, for this run of this
    campaign: a score copied from another job or campaign is not this run's."""
    return any(
        (stored.job_id, stored.campaign_id) == (measured.run_id, campaign_id)
        and stored.evaluator_hash == measured.evaluator_hash
        and any(
            run_score.metric == measured.metric and run_score.score == measured.score
            for run_score in stored.scores
        )
        for stored in job_scores
    )


def _to_short(evaluator_hash: str) -> str:
    return evaluator_hash[:SHORT_HASH_LENGTH]
