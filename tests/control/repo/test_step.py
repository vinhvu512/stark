import dataclasses
import hashlib
import unicodedata
from pathlib import Path
from typing import Any

import pytest

from arf.control.repo import step as step_module
from arf.control.repo.step import (
    EventDraft,
    RepoFile,
    Step,
    build_result_step,
    calculate_step_sha256,
    merge_steps,
)
from arf.schemas.campaign_events import CampaignEventType
from arf.schemas.campaign_state import DirectionStage, Transition, TransitionLevel
from arf.schemas.ledger import DirectionOpened, IdeaKey

from .conftest import build_proposed_file, build_session_folder, read_sample

METHOD = b"\\section{Method}\n"
METHOD_PATH = "paper/sections/method.tex"
FAILED_FIELDS: dict[str, Any] = {
    "status": "error",
    "failure_reason": "the session crashed",
    "failure_kind": "session_failed",
    "output": None,
}


def build_writing_step(tmp_path: Path, extra_files: dict[str, bytes], **edits: Any) -> Step:
    """The sample's output names its method section, so that file is always proposed."""
    files_by_path = {METHOD_PATH: METHOD, **extra_files}
    proposed = [build_proposed_file(path, content) for path, content in files_by_path.items()]
    task, task_result = read_sample("writing", files=proposed, **edits)
    workspace_files = {
        f"workspace/files/{path}": content for path, content in files_by_path.items()
    }
    folder = build_session_folder(tmp_path / "s", workspace_files)
    return build_result_step(task, task_result, folder)


def test_a_success_stores_task_result_and_files_with_their_hashes(tmp_path: Path) -> None:
    step = build_writing_step(tmp_path, {})
    assert [repo_file.path for repo_file in step.files] == [
        "tasks/task-011/task.json",
        "tasks/task-011/result.json",
        "paper/sections/method.tex",
    ]
    (accepted,) = step.events
    assert accepted.event_type is CampaignEventType.RESULT_ACCEPTED
    assert (accepted.task_id, accepted.direction_id) == ("task-011", "dir-01")
    assert accepted.input_sha256 == hashlib.sha256(step.files[0].content).hexdigest()
    assert [output.path for output in accepted.outputs] == [f.path for f in step.files]
    assert accepted.outputs[2].sha256 == hashlib.sha256(METHOD).hexdigest()
    assert step.quarantine is None


@pytest.mark.parametrize("status", ["error", "timeout"])
def test_a_failure_is_stored_without_files(tmp_path: Path, status: str) -> None:
    task, task_result = read_sample("writing", files=[], **{**FAILED_FIELDS, "status": status})
    step = build_result_step(task, task_result, tmp_path)
    assert [repo_file.path for repo_file in step.files] == [
        "tasks/task-011/task.json",
        "tasks/task-011/result.json",
    ]
    assert step.events[0].result_status == status


def test_a_schema_mismatch_keeps_the_raw_output_only_in_quarantine(tmp_path: Path) -> None:
    fields = {**FAILED_FIELDS, "status": "schema_mismatch", "failure_kind": "wrong_shape"}
    task, task_result = read_sample("writing", files=[], **fields)
    folder = build_session_folder(tmp_path / "s", {"raw_output.json": b'{"worker": "text"}'})
    step = build_result_step(task, task_result, folder)
    assert step.files == ()
    assert step.quarantine == b'{"worker": "text"}'
    (rejected,) = step.events
    assert rejected.event_type is CampaignEventType.RESULT_REJECTED
    assert rejected.has_quarantine
    assert "worker" not in (rejected.reason or "")


def test_a_schema_mismatch_without_raw_output_is_still_rejected(tmp_path: Path) -> None:
    fields = {**FAILED_FIELDS, "status": "schema_mismatch", "failure_kind": "wrong_shape"}
    task, task_result = read_sample("writing", files=[], **fields)
    step = build_result_step(task, task_result, build_session_folder(tmp_path / "s", {}))
    assert step.quarantine is None
    assert not step.events[0].has_quarantine
    assert "no raw output" in (step.events[0].reason or "")


def test_a_raw_output_over_the_cap_is_cut(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(step_module, "MAX_QUARANTINE_BYTES", 4)
    fields = {**FAILED_FIELDS, "status": "schema_mismatch", "failure_kind": "wrong_shape"}
    task, task_result = read_sample("writing", files=[], **fields)
    folder = build_session_folder(tmp_path / "s", {"raw_output.json": b"0123456789"})
    step = build_result_step(task, task_result, folder)
    assert step.quarantine == b"0123"
    assert "cut at 4 bytes" in (step.events[0].reason or "")


@pytest.mark.parametrize(
    ("repo_path", "check"),
    [
        ("tasks/task-011/result.json", "not writable"),
        (".gitignore", "not writable"),
        ("events.jsonl", "not writable"),
        ("contract/contract.toml", "not writable"),
        (unicodedata.normalize("NFD", "paper/café.tex"), "not writable"),
    ],
)
def test_a_file_outside_the_workers_area_rejects_the_result(
    tmp_path: Path, repo_path: str, check: str
) -> None:
    step = build_writing_step(tmp_path, {repo_path: b"x"})
    assert step.files == ()
    (rejected,) = step.events
    assert rejected.event_type is CampaignEventType.RESULT_REJECTED
    assert check in (rejected.reason or "")


def test_the_contract_is_writable_by_intake(tmp_path: Path) -> None:
    content = b'title = "x"\n'
    task, task_result = read_sample(
        "intake", files=[build_proposed_file("contract/contract.toml", content)]
    )
    folder = build_session_folder(
        tmp_path / "s", {"workspace/files/contract/contract.toml": content}
    )
    step = build_result_step(task, task_result, folder)
    assert step.events[0].event_type is CampaignEventType.RESULT_ACCEPTED


def test_a_hash_that_does_not_match_rejects_the_result(tmp_path: Path) -> None:
    proposed = [build_proposed_file(METHOD_PATH, b"declared")]
    task, task_result = read_sample("writing", files=proposed)
    folder = build_session_folder(tmp_path / "s", {f"workspace/files/{METHOD_PATH}": b"on disk"})
    step = build_result_step(task, task_result, folder)
    assert "does not match its sha256" in (step.events[0].reason or "")


def test_a_linked_workspace_file_rejects_the_result(tmp_path: Path) -> None:
    secret = tmp_path / "host-secret"
    secret.write_bytes(METHOD)
    proposed = [build_proposed_file(METHOD_PATH, METHOD)]
    task, task_result = read_sample("writing", files=proposed)
    folder = build_session_folder(tmp_path / "s", {})
    (folder / "workspace" / "files" / "paper" / "sections").mkdir(parents=True)
    (folder / "workspace" / "files" / METHOD_PATH).symlink_to(secret)
    step = build_result_step(task, task_result, folder)
    assert step.files == ()
    assert step.events[0].event_type is CampaignEventType.RESULT_REJECTED


def test_too_many_files_reject_the_result(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(step_module, "MAX_FILES", 1)
    step = build_writing_step(tmp_path, {"paper/b.tex": b"b"})
    assert "2 files, at most 1" in (step.events[0].reason or "")


def test_a_file_over_the_cap_rejects_the_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(step_module, "MAX_FILE_BYTES", len(METHOD) - 1)
    step = build_writing_step(tmp_path, {})
    assert "larger than" in (step.events[0].reason or "")


def test_files_over_the_step_cap_reject_the_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(step_module, "MAX_STEP_BYTES", len(METHOD) + 2)
    step = build_writing_step(tmp_path, {"paper/b.tex": b"def"})
    assert "bytes in all" in (step.events[0].reason or "")


def test_a_failed_result_with_files_is_rejected(tmp_path: Path) -> None:
    proposed = [build_proposed_file("paper/a.tex", b"a")]
    task, task_result = read_sample("writing", files=proposed, **FAILED_FIELDS)
    step = build_result_step(task, task_result, tmp_path)
    assert "a failed result proposes no files" in (step.events[0].reason or "")


def test_a_result_of_another_task_is_a_controller_bug(tmp_path: Path) -> None:
    task, _ = read_sample("writing")
    _, other_result = read_sample("kill_review")
    with pytest.raises(ValueError, match="task-009"):
        build_result_step(task, other_result, tmp_path)


def test_a_task_id_that_is_not_lowercase_is_a_controller_bug(tmp_path: Path) -> None:
    task, task_result = read_sample("writing")
    upper_task = task.model_copy(update={"task_id": "Task-009"})
    upper_result = task_result.model_copy(update={"task_id": "Task-009"})
    with pytest.raises(ValueError, match="lowercase"):
        build_result_step(upper_task, upper_result, tmp_path)


def test_the_digest_ignores_ledger_event_ids_but_not_content() -> None:
    def build_step(event_id: int, direction_id: str) -> Step:
        opened = DirectionOpened(
            kind="direction_opened",
            event_id=event_id,
            direction_id=direction_id,
            idea=IdeaKey(source_task_id="task-003", idea_id="idea-01"),
        )
        draft = EventDraft(
            event_type=CampaignEventType.DECISION, reason="open", ledger_entries=(opened,)
        )
        return Step(files=(RepoFile("state/a.json", b"{}"),), events=(draft,))

    assert calculate_step_sha256(build_step(1, "dir-01")) == calculate_step_sha256(
        build_step(7, "dir-01")
    )
    assert calculate_step_sha256(build_step(1, "dir-01")) != calculate_step_sha256(
        build_step(1, "dir-02")
    )


def test_merging_moves_parent_indexes_past_the_first_steps_events() -> None:
    first = Step(events=(EventDraft(event_type=CampaignEventType.DECISION, reason="a"),))
    second = Step(
        events=(
            EventDraft(event_type=CampaignEventType.DECISION, reason="b"),
            EventDraft(event_type=CampaignEventType.DECISION, reason="c", parent_index=0),
        )
    )
    merged = merge_steps(first, second)
    assert [draft.reason for draft in merged.events] == ["a", "b", "c"]
    assert merged.events[2].parent_index == 1


def test_two_quarantines_cannot_merge() -> None:
    with pytest.raises(ValueError, match="quarantine"):
        merge_steps(Step(quarantine=b"a"), Step(quarantine=b"b"))


def test_a_parent_is_named_one_way_only() -> None:
    with pytest.raises(ValueError, match="parent"):
        EventDraft(event_type=CampaignEventType.DECISION, parent_id=1, parent_index=0)


def test_a_path_too_long_to_store_rejects_the_result(tmp_path: Path) -> None:
    long_path = f"paper/{'a' * 300}.tex"
    proposed = [
        build_proposed_file(METHOD_PATH, METHOD),
        {**build_proposed_file(long_path, METHOD), "workspace_path": f"files/{METHOD_PATH}"},
    ]
    task, task_result = read_sample("writing", files=proposed)
    folder = build_session_folder(tmp_path / "s", {f"workspace/files/{METHOD_PATH}": METHOD})
    step = build_result_step(task, task_result, folder)
    assert step.files == ()
    assert step.events[0].event_type is CampaignEventType.RESULT_REJECTED


def test_a_step_without_a_transition_keeps_the_digest_it_had_before_the_field() -> None:
    opened = DirectionOpened(
        kind="direction_opened",
        event_id=1,
        direction_id="d001",
        idea=IdeaKey(source_task_id="task-003", idea_id="idea-1"),
    )
    draft = EventDraft(
        event_type=CampaignEventType.DECISION,
        direction_id="d001",
        reason="shortlist approved",
        ledger_entries=(opened,),
    )
    step = Step(files=(RepoFile("state/campaign.json", b"{}"),), events=(draft,))
    assert (
        calculate_step_sha256(step)
        == "c38726eb5846ecdf894af38289ec290d4688ef3ce81ae43404643faf1b709b1e"
    )


def test_a_transition_changes_the_digest() -> None:
    plain = EventDraft(event_type=CampaignEventType.PAUSE, direction_id="d001", reason="lost")
    paused = dataclasses.replace(
        plain,
        transition=Transition(
            level=TransitionLevel.DIRECTION,
            from_state=DirectionStage.FULL,
            to_state=DirectionStage.PAUSED,
            paused_at=DirectionStage.FULL,
        ),
    )
    assert calculate_step_sha256(Step(events=(plain,))) != calculate_step_sha256(
        Step(events=(paused,))
    )
