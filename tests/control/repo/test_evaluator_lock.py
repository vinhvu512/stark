import json
from pathlib import Path

import pytest

from arf.control.repo.campaign import CampaignRepo, open_campaign_repo
from arf.control.repo.consistency import find_repo_problems
from arf.control.repo.evaluator_lock import (
    UNLOCKED_REASON,
    build_evaluator_lock_step,
    build_score_flag_draft,
    find_locked_evaluator_hash,
)
from arf.control.repo.layout import EVALUATOR_LOCK_FILE, is_writable_by
from arf.control.repo.logs import CorruptRepoError, to_jsonl_line
from arf.control.repo.step import (
    EventDraft,
    RepoFile,
    Step,
    build_result_step,
    calculate_step_sha256,
)
from arf.control.repo.writer import StepRefusedError
from arf.schemas.campaign_events import CampaignEvent, CampaignEventType, OutputFile
from arf.schemas.jobs import JobScores
from arf.schemas.references import RunEvidence
from arf.schemas.tasks.result import Measurement
from arf.schemas.tasks.task import TaskType

from .conftest import build_session_folder, fixed_now, read_sample
from .test_consistency import save_raw_commit

LOCKED = "a" * 64
OTHER = "b" * 64


def to_measurement(run_id: str, score: float, evaluator_hash: str = LOCKED) -> Measurement:
    return Measurement.model_validate_json(
        json.dumps(
            {
                "run_id": run_id,
                "metric": "accuracy",
                "score": score,
                "fidelity_level": "probe",
                "evaluator_hash": evaluator_hash,
            }
        )
    )


def to_job_scores(
    run_id: str, score: float, evaluator_hash: str = LOCKED, *, campaign_id: str = "camp-1"
) -> JobScores:
    return JobScores.model_validate_json(
        json.dumps(
            {
                "job_id": run_id,
                "campaign_id": campaign_id,
                "evaluator_hash": evaluator_hash,
                "scored_files_sha256": "c" * 64,
                "scores": [{"metric": "accuracy", "score": score}],
                "scored_at": "2026-12-05T00:00:00Z",
            }
        )
    )


def to_stored(*measurements: Measurement) -> dict[str, tuple[JobScores, ...]]:
    return {
        measured.run_id: (to_job_scores(measured.run_id, measured.score, measured.evaluator_hash),)
        for measured in measurements
    }


def test_scores_matching_the_lock_and_the_job_runner_are_not_flagged() -> None:
    measured = to_measurement("run-1", 0.8)

    draft = build_score_flag_draft(
        "task-1",
        [measured],
        campaign_id="camp-1",
        locked_hash=LOCKED,
        stored_scores=to_stored(measured),
    )

    assert draft is None


def test_a_score_from_another_evaluator_names_both_hashes() -> None:
    measured = to_measurement("run-1", 0.8, OTHER)

    draft = build_score_flag_draft(
        "task-1",
        [measured],
        campaign_id="camp-1",
        locked_hash=LOCKED,
        stored_scores=to_stored(measured),
    )

    assert draft is not None
    assert draft.event_type is CampaignEventType.SCORE_FLAGGED
    assert draft.parent_index == 0
    assert draft.reason == f"scored by evaluator {OTHER[:12]} but {LOCKED[:12]} is locked"
    assert draft.evidence == (RunEvidence(kind="run", run_id="run-1"),)


def test_a_score_before_any_lock_is_flagged() -> None:
    measured = to_measurement("run-1", 0.8)

    draft = build_score_flag_draft(
        "task-1",
        [measured],
        campaign_id="camp-1",
        locked_hash=None,
        stored_scores=to_stored(measured),
    )

    assert draft is not None
    assert draft.reason == UNLOCKED_REASON


@pytest.mark.parametrize(
    "stored_scores",
    [
        {},
        {"run-1": (to_job_scores("run-1", 0.9),)},
        {"run-1": (to_job_scores("run-1", 0.8, OTHER),)},
        {"run-1": (to_job_scores("run-2", 0.8),)},
        {"run-1": (to_job_scores("run-1", 0.8, campaign_id="camp-2"),)},
    ],
    ids=["missing", "other value", "other evaluator", "other job", "other campaign"],
)
def test_a_score_the_job_runner_did_not_produce_is_flagged_even_with_the_locked_hash(
    stored_scores: dict[str, tuple[JobScores, ...]],
) -> None:
    draft = build_score_flag_draft(
        "task-1",
        [to_measurement("run-1", 0.8)],
        campaign_id="camp-1",
        locked_hash=LOCKED,
        stored_scores=stored_scores,
    )

    assert draft is not None
    assert draft.reason == "scores the job runner did not produce: run-1"


def test_several_runs_give_one_event_in_a_fixed_order() -> None:
    measurements = [
        to_measurement("run-2", 0.8, OTHER),
        to_measurement("run-1", 0.7, "d" * 64),
        to_measurement("run-3", 0.6),
    ]
    stored = to_stored(*measurements[:2])

    first = build_score_flag_draft(
        "task-1", measurements, campaign_id="camp-1", locked_hash=LOCKED, stored_scores=stored
    )
    second = build_score_flag_draft(
        "task-1", measurements[::-1], campaign_id="camp-1", locked_hash=LOCKED, stored_scores=stored
    )

    assert first is not None
    assert first == second
    assert first.evidence == tuple(
        RunEvidence(kind="run", run_id=run_id) for run_id in ("run-1", "run-2", "run-3")
    )
    assert first.reason == (
        f"scored by evaluator {OTHER[:12]} but {LOCKED[:12]} is locked; "
        f"scored by evaluator {'d' * 12} but {LOCKED[:12]} is locked; "
        "scores the job runner did not produce: run-3"
    )
    assert second is not None
    assert calculate_step_sha256(Step(events=(first,))) == calculate_step_sha256(
        Step(events=(second,))
    )


def test_the_lock_reads_back_and_a_bad_lock_is_corrupt() -> None:
    lock_step = build_evaluator_lock_step(LOCKED)

    assert find_locked_evaluator_hash(lock_step.files[0].content) == LOCKED
    assert find_locked_evaluator_hash(None) is None
    with pytest.raises(CorruptRepoError):
        find_locked_evaluator_hash(b"{}")


def test_no_worker_can_write_the_lock() -> None:
    assert not any(is_writable_by(task_type, EVALUATOR_LOCK_FILE) for task_type in TaskType)


def save_scored_result(repo: CampaignRepo, folder: Path, **result_edits: object) -> bool:
    task, task_result = read_sample("hyperparameter_tuning", **result_edits)
    stored = to_stored(*task_result.measurements)
    session_folder = build_session_folder(folder, {})
    return repo.writer.save_result(
        task, task_result, session_folder, stored_scores=stored
    ).was_saved


def read_flags(repo: CampaignRepo) -> list[CampaignEvent]:
    return [
        event
        for event in repo.writer.read_saved_state().events
        if event.event_type is CampaignEventType.SCORE_FLAGGED
    ]


def read_sample_hash() -> str:
    _, task_result = read_sample("hyperparameter_tuning")
    return task_result.measurements[0].evaluator_hash


def test_a_result_with_the_locked_hash_writes_no_flag(repo: CampaignRepo, tmp_path: Path) -> None:
    repo.writer.save_step(build_evaluator_lock_step(read_sample_hash()))

    assert save_scored_result(repo, tmp_path / "s")

    assert read_flags(repo) == []
    assert find_repo_problems(repo.git, campaign_id="camp-1") == ()


def test_a_result_from_another_evaluator_is_accepted_and_flagged(
    repo: CampaignRepo, tmp_path: Path
) -> None:
    repo.writer.save_step(build_evaluator_lock_step(LOCKED))

    save_scored_result(repo, tmp_path / "s")

    events = repo.writer.read_saved_state().events
    accepted, flag = events[-2:]
    assert accepted.event_type is CampaignEventType.RESULT_ACCEPTED
    assert flag.event_type is CampaignEventType.SCORE_FLAGGED
    assert flag.parent_id == accepted.event_id
    assert read_sample_hash()[:12] in (flag.reason or "")
    assert find_repo_problems(repo.git, campaign_id="camp-1") == ()


def test_a_result_saved_before_the_lock_stays_saved_once(
    repo: CampaignRepo, tmp_path: Path
) -> None:
    assert save_scored_result(repo, tmp_path / "s")
    repo.writer.save_step(build_evaluator_lock_step(read_sample_hash()))

    assert not save_scored_result(repo, tmp_path / "s2")

    assert [flag.reason for flag in read_flags(repo)] == [UNLOCKED_REASON]


def test_the_lock_is_written_once(repo: CampaignRepo) -> None:
    lock_step = build_evaluator_lock_step(LOCKED)
    assert repo.writer.save_step(lock_step).was_saved
    assert not repo.writer.save_step(lock_step).was_saved

    with pytest.raises(StepRefusedError, match="written once"):
        repo.writer.save_step(build_evaluator_lock_step(OTHER))
    rewrite = Step(files=(RepoFile(EVALUATOR_LOCK_FILE, b'{"evaluator_hash": "x"}'),))
    with pytest.raises(StepRefusedError, match="written once"):
        repo.writer.save_step(rewrite)


def test_a_lock_written_without_its_g0_event_is_refused(repo: CampaignRepo) -> None:
    lock_file = build_evaluator_lock_step(LOCKED).files[0]
    head = repo.writer.read_saved_state().head
    decision = EventDraft(event_type=CampaignEventType.DECISION, reason="test")

    with pytest.raises(StepRefusedError, match="G0 evaluator_lock event"):
        repo.writer.save_step(Step(files=(lock_file,), events=(decision,)))

    assert repo.writer.read_saved_state().head == head


def test_a_lock_changed_outside_g0_fails_the_open(campaign_path: Path) -> None:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        repo.writer.save_step(build_evaluator_lock_step(LOCKED))
        forged = build_evaluator_lock_step(OTHER).files[0].content
        save_raw_commit(repo.git, {EVALUATOR_LOCK_FILE: forged})

    with (
        pytest.raises(CorruptRepoError, match="evaluator_lock"),
        open_campaign_repo(campaign_path, now=fixed_now),
    ):
        pass


def test_the_audit_finds_a_flag_left_out(repo: CampaignRepo, tmp_path: Path) -> None:
    repo.writer.save_step(build_evaluator_lock_step(LOCKED))
    task, task_result = read_sample("hyperparameter_tuning")
    repo.writer.save_step(build_result_step(task, task_result, build_session_folder(tmp_path, {})))

    problems = find_repo_problems(repo.git, campaign_id="camp-1")

    assert len(problems) == 1
    assert "left scores unflagged: ['run-003']" in problems[0]


def test_the_audit_finds_a_flag_naming_no_score(repo: CampaignRepo, tmp_path: Path) -> None:
    repo.writer.save_step(build_evaluator_lock_step(read_sample_hash()))
    task, task_result = read_sample("hyperparameter_tuning")
    result_step = build_result_step(task, task_result, build_session_folder(tmp_path, {}))
    stray = build_score_flag_draft(
        task.task_id,
        [to_measurement("run-9", 0.1)],
        campaign_id="camp-1",
        locked_hash=None,
        stored_scores={},
    )
    assert stray is not None
    repo.writer.save_step(Step(files=result_step.files, events=(*result_step.events, stray)))

    problems = find_repo_problems(repo.git, campaign_id="camp-1")

    assert len(problems) == 1
    assert "flags for no score: ['run-9']" in problems[0]


@pytest.mark.parametrize(
    "forged_content", [b"not json", b"[]", b'{"measurements": [{"run_id": 1}]}']
)
def test_the_audit_reports_a_forged_result_it_cannot_parse(
    repo: CampaignRepo, tmp_path: Path, forged_content: bytes
) -> None:
    repo.writer.save_step(build_evaluator_lock_step(read_sample_hash()))
    save_scored_result(repo, tmp_path / "s")
    events = repo.writer.read_saved_state().events
    forged_path = "tasks/task-999/result.json"
    forged = events[-1].model_copy(
        update={
            "event_id": len(events) + 1,
            "task_id": "task-999",
            "step_sha256": "f" * 64,
            "outputs": (OutputFile(path=forged_path, sha256="e" * 64),),
        }
    )
    event_log = (repo.git.work_tree / "events.jsonl").read_bytes() + to_jsonl_line(forged)
    save_raw_commit(repo.git, {forged_path: forged_content, "events.jsonl": event_log})

    problems = find_repo_problems(repo.git, campaign_id="camp-1")

    assert len(problems) == 1
    assert f"output {forged_path!r} differs from its hash" in problems[0]
