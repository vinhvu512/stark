"""Save campaign steps in a child process that SIGKILLs itself where the parent asks.

Run by `test_kill.py` as a script; `sys.argv[1]` is a JSON object of `ChildArguments` fields.
It prints `READY_LINE` once the campaign is open, so the parent never times the start-up.
"""

import json
import os
import signal
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import NoReturn

from pydantic import TypeAdapter

from arf.control.config.merged_file import read_merged_config
from arf.control.repo import writer as writer_module
from arf.control.repo.campaign import create_campaign_repo, open_campaign_repo
from arf.control.repo.git import GitRepo
from arf.control.repo.layout import EVENT_LOG
from arf.control.repo.logs import to_jsonl_line
from arf.control.repo.step import EventDraft, RepoFile, Step
from arf.schemas.campaign_events import CampaignEvent, CampaignEventType
from arf.schemas.ledger import LedgerEntry

SAVED_AT = datetime(2026, 12, 2, 6, tzinfo=UTC)
READY_LINE = "ready"
SAMPLES = resources.files("arf.schemas.tasks") / "samples"
IDEA = json.loads((SAMPLES / "idea_generation" / "result.json").read_bytes())["output"]["ideas"][0]
LEDGER_ADAPTER: TypeAdapter[LedgerEntry] = TypeAdapter(LedgerEntry)


@dataclass(frozen=True)
class ChildArguments:
    campaign_path: str
    kill_point: str
    label: str
    step_count: int = 1
    git_executable: str = "git"
    config_path: str | None = None


def post_kill_signal() -> NoReturn:
    os.kill(os.getpid(), signal.SIGKILL)
    raise AssertionError("SIGKILL did not stop the process")


def get_saved_at() -> datetime:
    return SAVED_AT


def build_kill_step(label: str, index: int) -> Step:
    """Writes at every stage: a new file, a rewritten file, a Ledger line and an event."""
    recorded = LEDGER_ADAPTER.validate_json(
        json.dumps(
            {
                "kind": "idea_recorded",
                "event_id": 1,
                "source_task_id": "task-003",
                "idea": {**IDEA, "idea_id": f"{label}-{index}"},
            }
        )
    )
    draft = EventDraft(
        event_type=CampaignEventType.DECISION,
        reason=f"{label} {index}",
        ledger_entries=(recorded,),
    )
    files = (
        RepoFile(f"state/{label}-{index}.json", b"{}"),
        RepoFile("state/latest.json", f"{label} {index}".encode()),
    )
    return Step(files=files, events=(draft,))


def save_log_lines(log_path: Path, lines: Sequence[CampaignEvent | LedgerEntry]) -> None:
    with log_path.open("ab") as log_file:
        log_file.write(b"".join(to_jsonl_line(line) for line in lines))


def save_nothing_then_die(log_path: Path, lines: Sequence[CampaignEvent | LedgerEntry]) -> None:
    post_kill_signal()


def save_ledger_then_die(log_path: Path, lines: Sequence[CampaignEvent | LedgerEntry]) -> None:
    if log_path.name == EVENT_LOG:
        post_kill_signal()
    save_log_lines(log_path, lines)


def save_half_event_line_then_die(
    log_path: Path, lines: Sequence[CampaignEvent | LedgerEntry]
) -> None:
    if log_path.name != EVENT_LOG:
        save_log_lines(log_path, lines)
        return
    content = b"".join(to_jsonl_line(line) for line in lines)
    with log_path.open("ab") as log_file:
        log_file.write(content[: len(content) // 2])
    post_kill_signal()


def save_no_commit_then_die(git: GitRepo, message: str) -> str:
    post_kill_signal()


SAVE_COMMIT = GitRepo.save_commit


def save_commit_then_die(git: GitRepo, message: str) -> str:
    SAVE_COMMIT(git, message)
    post_kill_signal()


def save_no_rename_then_die(folder: Path, target: Path) -> Path:
    post_kill_signal()


KILL_PATCHES: dict[str, tuple[object, str, Callable[..., object]]] = {
    "before_ledger": (writer_module, "_append_lines", save_nothing_then_die),
    "between_ledger_and_events": (writer_module, "_append_lines", save_ledger_then_die),
    "mid_event_line": (writer_module, "_append_lines", save_half_event_line_then_die),
    "before_commit": (GitRepo, "save_commit", save_no_commit_then_die),
    "after_commit": (GitRepo, "save_commit", save_commit_then_die),
    "before_rename": (Path, "rename", save_no_rename_then_die),
}


def resolve_kill_patch(kill_point: str) -> tuple[object, str, Callable[..., object]] | None:
    """`none` saves every step unpatched: the parent does the killing."""
    if kill_point == "none":
        return None
    return KILL_PATCHES[kill_point]


def save_child_steps(arguments: ChildArguments) -> None:
    campaign_path = Path(arguments.campaign_path)
    kill_patch = resolve_kill_patch(arguments.kill_point)
    if arguments.config_path is not None:
        config = read_merged_config(Path(arguments.config_path))
        if kill_patch is not None:
            setattr(*kill_patch)
        print(READY_LINE, flush=True)
        create_campaign_repo(campaign_path, campaign_id="camp-1", config=config, now=get_saved_at)
        return
    with open_campaign_repo(
        campaign_path, now=get_saved_at, git_executable=arguments.git_executable
    ) as repo:
        if kill_patch is not None:
            setattr(*kill_patch)
        print(READY_LINE, flush=True)
        for index in range(arguments.step_count):
            repo.writer.save_step(build_kill_step(arguments.label, index))


if __name__ == "__main__":
    save_child_steps(ChildArguments(**json.loads(sys.argv[1])))
