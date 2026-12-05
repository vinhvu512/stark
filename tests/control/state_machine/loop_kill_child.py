"""Drive a fake campaign in a child process that SIGKILLs itself where the parent asks.

Run by `test_resume_kill.py` as `python -m tests.control.state_machine.loop_kill_child` from the
repo root; `sys.argv[1]` is a JSON object of `ChildArguments` fields. It prints `READY_LINE` once
the campaign is open, so the parent never times the start-up.
"""

import json
import os
import signal
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

from arf.control.repo import writer as writer_module
from arf.control.repo.campaign import open_campaign_repo
from arf.control.repo.layout import EVENT_LOG
from arf.control.repo.logs import to_jsonl_line
from arf.control.state_machine.loop import ResultSaver, TaskLauncher, save_transitions_until_idle
from arf.control.state_machine.open_steps import OpenStep, Slot, StepKind
from arf.schemas.campaign_events import CampaignEvent
from arf.schemas.ledger import LedgerEntry
from tests.control.state_machine.fake_campaign import (
    CampaignPolicy,
    FakeJudge,
    FakeLauncher,
    fixed_now,
)

READY_LINE = "ready"
AFTER_RESULT = "after_result"
DURING_TRANSITION = "during_transition"
# The writer appends every log line through this function.
APPEND_LINES_NAME = "_append_lines"
# One direction with a two-slot step, a group pause, a kill review, and the stop that follows.
KILL_POLICY = CampaignPolicy(
    leader_id="none", slot_counts={StepKind.DIRECTION: 2, StepKind.KILL_REVIEW: 1}
)


@dataclass(frozen=True)
class ChildArguments:
    campaign_path: str
    session_root: str
    kill_point: str
    kill_number: int


def post_kill_signal() -> NoReturn:
    os.kill(os.getpid(), signal.SIGKILL)
    raise AssertionError("SIGKILL did not stop the process")


@dataclass
class KillingLauncher:
    """Dies right after the `kill_number`-th result commit, before any transition uses it."""

    launcher: FakeLauncher
    kill_number: int
    saved_count: int = 0

    def save_attempt(self, slot: Slot, open_step: OpenStep, saver: ResultSaver) -> None:
        self.launcher.save_attempt(slot, open_step, saver)
        self.saved_count += 1
        if self.saved_count == self.kill_number:
            post_kill_signal()


@dataclass
class TransitionKiller:
    """Dies half way through the event lines of the `kill_number`-th decided step."""

    kill_number: int
    decided_count: int = 0

    def save_lines_or_die(
        self, log_path: Path, lines: Sequence[CampaignEvent | LedgerEntry]
    ) -> None:
        content = b"".join(to_jsonl_line(line) for line in lines)
        if log_path.name == EVENT_LOG and is_decided_step(lines):
            self.decided_count += 1
            if self.decided_count == self.kill_number:
                save_log_content(log_path, content[: len(content) // 2])
                post_kill_signal()
        save_log_content(log_path, content)


def is_decided_step(lines: Sequence[CampaignEvent | LedgerEntry]) -> bool:
    return any(isinstance(line, CampaignEvent) and line.step is not None for line in lines)


def save_log_content(log_path: Path, content: bytes) -> None:
    with log_path.open("ab") as log_file:
        log_file.write(content)


def resolve_launcher(arguments: ChildArguments, launcher: FakeLauncher) -> TaskLauncher:
    """Patches the writer for a kill during a transition; wraps the launcher for the other."""
    if arguments.kill_point == DURING_TRANSITION:
        killer = TransitionKiller(arguments.kill_number)
        setattr(writer_module, APPEND_LINES_NAME, killer.save_lines_or_die)
        return launcher
    if arguments.kill_point == AFTER_RESULT:
        return KillingLauncher(launcher, arguments.kill_number)
    raise ValueError(f"unhandled {arguments.kill_point!r}")


def save_child_campaign(arguments: ChildArguments) -> None:
    launcher = FakeLauncher(KILL_POLICY, Path(arguments.session_root))
    with open_campaign_repo(Path(arguments.campaign_path), now=fixed_now) as repo:
        killing_launcher = resolve_launcher(arguments, launcher)
        print(READY_LINE, flush=True)
        save_transitions_until_idle(repo, killing_launcher, FakeJudge(KILL_POLICY))


if __name__ == "__main__":
    save_child_campaign(ChildArguments(**json.loads(sys.argv[1])))
