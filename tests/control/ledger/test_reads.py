import json
from importlib import resources
from pathlib import Path

from arf.control.ledger.reads import (
    find_direction_verdicts,
    find_idea_history,
    is_idea_stopped,
    read_ledger,
)
from arf.control.repo.campaign import CampaignRepo, open_campaign_repo
from arf.control.repo.step import EventDraft, Step, build_result_step, merge_steps
from arf.schemas.campaign_events import CampaignEventType
from arf.schemas.campaign_state import DirectionStage, Transition, TransitionLevel
from arf.schemas.ledger import KillVerdictRecorded, LedgerEntry
from arf.schemas.tasks.task_types.kill_review import KillReviewResult, KillReviewTask, KillVerdict
from arf.schemas.tasks.validation import to_result, to_task

from .conftest import build_opened, build_recorded, build_verdict, fixed_now, to_key

SAMPLES = resources.files("arf.schemas.tasks") / "samples"


def save_ledger_step(repo: CampaignRepo, *entries: LedgerEntry) -> str:
    draft = EventDraft(event_type=CampaignEventType.DECISION, reason="test", ledger_entries=entries)
    return repo.writer.save_step(Step(events=(draft,))).commit


def test_two_tasks_proposing_idea_01_are_both_found(campaign_path: Path) -> None:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        save_ledger_step(repo, build_recorded("task-003"), build_recorded("task-004"))
        entries = read_ledger(repo)
    first = find_idea_history(entries, to_key("task-003"))
    second = find_idea_history(entries, to_key("task-004"))
    assert first is not None and second is not None
    assert first.recorded.source_task_id == "task-003"
    assert second.recorded.source_task_id == "task-004"
    assert find_idea_history(entries, to_key("task-005")) is None


def test_entries_get_their_events_id_and_are_found_after_reopening(campaign_path: Path) -> None:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        save_ledger_step(repo, build_recorded(), build_opened())
        save_ledger_step(repo, build_verdict("keep"))
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        entries = read_ledger(repo)
    assert [entry.event_id for entry in entries] == [2, 2, 3]
    history = find_idea_history(entries, to_key())
    assert history is not None
    assert [direction.direction_id for direction in history.directions] == ["dir-01"]
    assert [verdict.verdict for verdict in history.verdicts] == [KillVerdict.KEEP]
    assert not is_idea_stopped(history)


def test_a_kill_review_saves_result_kill_event_and_verdict_in_one_commit(
    campaign_path: Path, tmp_path: Path
) -> None:
    task = to_task((SAMPLES / "kill_review" / "task.json").read_bytes())
    result_fields = json.loads((SAMPLES / "kill_review" / "result.json").read_bytes())
    result_fields["output"]["verdict"] = "kill"
    task_result = to_result(json.dumps(result_fields), task=task)
    assert isinstance(task, KillReviewTask)
    assert isinstance(task_result, KillReviewResult) and task_result.output is not None
    review = task_result.output
    verdict = KillVerdictRecorded(
        kind="kill_verdict",
        event_id=1,
        direction_id="dir-01",
        trigger=task.input.trigger,
        verdict=review.verdict,
        reason=review.reason,
        evidence=review.evidence,
    )
    kill = EventDraft(
        event_type=CampaignEventType.KILL,
        direction_id="dir-01",
        reason=review.reason,
        evidence=review.evidence,
        transition=Transition(
            level=TransitionLevel.DIRECTION,
            from_state=DirectionStage.PROBE,
            to_state=DirectionStage.KILLED,
        ),
        ledger_entries=(verdict,),
    )
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        save_ledger_step(repo, build_recorded(), build_opened())
        before = repo.git.read_head()
        result_step = build_result_step(task, task_result, tmp_path / "session")
        kill_step = merge_steps(result_step, Step(events=(kill,)))
        head = repo.writer.save_step(kill_step).commit
        assert repo.writer.save_step(kill_step) == (head, False)
        saved = repo.writer.read_saved_state()
        entries = read_ledger(repo)
    assert [event.event_type for event in saved.events[-2:]] == [
        CampaignEventType.RESULT_ACCEPTED,
        CampaignEventType.KILL,
    ]
    assert {event.step_sha256 for event in saved.events[-2:]} == {saved.events[-1].step_sha256}
    assert head != before
    history = find_idea_history(entries, to_key())
    assert history is not None and is_idea_stopped(history)
    assert find_direction_verdicts(entries, "dir-01")[0].event_id == saved.events[-1].event_id
