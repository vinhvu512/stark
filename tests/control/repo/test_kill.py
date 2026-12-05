import contextlib
import itertools
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Generator
from datetime import datetime
from pathlib import Path

import pytest

from arf.control.repo.campaign import (
    NEW_REPO_PREFIX,
    RepoLockedError,
    create_campaign_repo,
    open_campaign_repo,
)
from arf.control.repo.consistency import find_repo_problems
from arf.control.repo.git import GitRepo
from arf.control.repo.layout import LEDGER_FILE
from arf.schemas.campaign_events import CampaignEvent, CampaignEventType
from arf.schemas.config import CampaignConfig

from .conftest import MERGED_CONFIG, fixed_now
from .kill_child import READY_LINE, build_kill_step

CHILD_SCRIPT = Path(__file__).with_name("kill_child.py")
CHILD_TIMEOUT_SECONDS = 60
SLOW_COMMIT_SECONDS = 2
# Long enough for the parent to try an open while the orphaned git still holds the lock.
ORPHAN_COMMIT_SECONDS = 5
RANDOM_ROUNDS = 10
RANDOM_ROUND_STEPS = 200
# Set it to the seed a failed run printed to replay the same kill delays.
SEED_VARIABLE = "ARF_KILL_SEED"


@pytest.fixture
def saved_campaign(campaign_path: Path) -> Path:
    """A campaign whose last step, `baseline 0`, every kill must leave in place."""
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        repo.writer.save_step(build_kill_step("baseline", 0))
    return campaign_path


@contextlib.contextmanager
def start_child(**arguments: object) -> Generator[subprocess.Popen[str]]:
    """The child leads its own process group; whatever is left of the group dies on exit."""
    child = subprocess.Popen(
        [sys.executable, str(CHILD_SCRIPT), json.dumps(arguments)],
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        yield child
    finally:
        # macOS answers EPERM for a group whose members are all zombies: nothing is left to kill.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(child.pid, signal.SIGKILL)
        child.wait(timeout=CHILD_TIMEOUT_SECONDS)
        if child.stdout is not None:
            child.stdout.close()


def assert_child_ready(child: subprocess.Popen[str]) -> None:
    assert child.stdout is not None
    assert child.stdout.readline().strip() == READY_LINE


def assert_child_killed(child: subprocess.Popen[str]) -> None:
    """Proves the kill landed: a child that crashed or finished first fails the test."""
    assert child.wait(timeout=CHILD_TIMEOUT_SECONDS) == -signal.SIGKILL


def assert_whole_history(campaign_path: Path) -> None:
    assert find_repo_problems(GitRepo(campaign_path), campaign_id="camp-1") == ()
    fsck = subprocess.run(
        ["git", "-C", str(campaign_path), "fsck", "--strict", "--no-progress"],
        capture_output=True,
        timeout=CHILD_TIMEOUT_SECONDS,
        check=False,
    )
    assert fsck.returncode == 0, fsck.stderr


def to_decision_reasons(events: tuple[CampaignEvent, ...]) -> list[str]:
    return [
        event.reason or "" for event in events if event.event_type is CampaignEventType.DECISION
    ]


def build_slow_git(folder: Path, marker: Path, sleep_seconds: int) -> Path:
    """Git that marks and sleeps before it starts `commit`, so a kill can land right there."""
    real_git = shutil.which("git")
    assert real_git is not None
    slow_git = folder / "slow-git"
    slow_git.write_text(
        "#!/bin/sh\n"
        'for argument in "$@"; do\n'
        '  if [ "$argument" = commit ]; then\n'
        f'    : > "{marker}"\n'
        f"    /bin/sleep {sleep_seconds}\n"
        "  fi\n"
        "done\n"
        f'exec "{real_git}" "$@"\n'
    )
    slow_git.chmod(0o755)
    return slow_git


def wait_until(is_done: Callable[[], bool], label: str) -> None:
    deadline = time.monotonic() + CHILD_TIMEOUT_SECONDS
    while not is_done():
        assert time.monotonic() < deadline, f"timed out waiting for {label}"
        time.sleep(0.05)


def can_open_campaign(campaign_path: Path) -> bool:
    try:
        with open_campaign_repo(campaign_path, now=fixed_now):
            pass
    except RepoLockedError:
        return False
    return True


@pytest.mark.parametrize(
    ("kill_point", "was_ledger_written"),
    [
        ("before_ledger", False),
        ("between_ledger_and_events", True),
        ("mid_event_line", True),
        ("before_commit", True),
    ],
)
def test_a_kill_before_the_commit_discards_the_step_and_keeps_the_last_one(
    saved_campaign: Path, kill_point: str, was_ledger_written: bool
) -> None:
    baseline_head = GitRepo(saved_campaign).read_head()
    baseline_ledger = (saved_campaign / LEDGER_FILE).read_bytes()
    with start_child(
        campaign_path=str(saved_campaign), kill_point=kill_point, label="killed"
    ) as child:
        assert_child_ready(child)
        assert_child_killed(child)
    with open_campaign_repo(saved_campaign, now=fixed_now) as repo:
        events = repo.writer.read_saved_state().events
        assert "state/killed-0.json" in repo.discarded_paths
        assert (LEDGER_FILE in repo.discarded_paths) == was_ledger_written
        assert events[-1].event_type is CampaignEventType.RESUME
        assert to_decision_reasons(events) == ["baseline 0"]
        assert repo.git.read_commit_ids()[-2] == baseline_head
        assert (saved_campaign / LEDGER_FILE).read_bytes() == baseline_ledger
    assert_whole_history(saved_campaign)


def test_a_kill_after_the_commit_keeps_the_step_and_a_rerun_writes_nothing(
    saved_campaign: Path,
) -> None:
    with start_child(
        campaign_path=str(saved_campaign), kill_point="after_commit", label="killed"
    ) as child:
        assert_child_ready(child)
        assert_child_killed(child)
    with open_campaign_repo(saved_campaign, now=fixed_now) as repo:
        assert repo.discarded_paths == ()
        reasons = to_decision_reasons(repo.writer.read_saved_state().events)
        assert reasons == ["baseline 0", "killed 0"]
        assert repo.writer.save_step(build_kill_step("killed", 0)) == (repo.head, False)
    assert_whole_history(saved_campaign)


def test_killing_the_group_as_git_commit_starts_leaves_a_repo_that_opens(
    saved_campaign: Path, tmp_path: Path
) -> None:
    marker = tmp_path / "commit-started"
    slow_git = build_slow_git(tmp_path, marker, SLOW_COMMIT_SECONDS)
    with start_child(
        campaign_path=str(saved_campaign),
        kill_point="none",
        label="killed",
        git_executable=str(slow_git),
    ) as child:
        assert_child_ready(child)
        wait_until(marker.exists, "git commit to start")
        os.killpg(child.pid, signal.SIGKILL)
        assert_child_killed(child)
    wait_until(lambda: can_open_campaign(saved_campaign), "the killed git to let go")
    with open_campaign_repo(saved_campaign, now=fixed_now) as repo:
        events = repo.writer.read_saved_state().events
        assert to_decision_reasons(events) == ["baseline 0"]
        assert events[-1].event_type is CampaignEventType.RESUME
    assert_whole_history(saved_campaign)


def test_a_git_outliving_its_controller_holds_the_campaign_until_it_exits(
    saved_campaign: Path, tmp_path: Path
) -> None:
    marker = tmp_path / "commit-started"
    slow_git = build_slow_git(tmp_path, marker, ORPHAN_COMMIT_SECONDS)
    with start_child(
        campaign_path=str(saved_campaign),
        kill_point="none",
        label="killed",
        git_executable=str(slow_git),
    ) as child:
        assert_child_ready(child)
        wait_until(marker.exists, "git commit to start")
        os.kill(child.pid, signal.SIGKILL)
        assert_child_killed(child)
        assert not can_open_campaign(saved_campaign)
        wait_until(lambda: can_open_campaign(saved_campaign), "the orphaned git to let go")
    with open_campaign_repo(saved_campaign, now=fixed_now) as repo:
        assert repo.discarded_paths == ()
        reasons = to_decision_reasons(repo.writer.read_saved_state().events)
        assert reasons == ["baseline 0", "killed 0"]
    assert_whole_history(saved_campaign)


def test_a_kill_during_create_leaves_only_a_build_folder_and_create_can_retry(
    tmp_path: Path, config: CampaignConfig, clock: Callable[[], datetime]
) -> None:
    target = tmp_path / "camp-1"
    with start_child(
        campaign_path=str(target),
        kill_point="before_rename",
        label="create",
        config_path=str(MERGED_CONFIG),
    ) as child:
        assert_child_ready(child)
        assert_child_killed(child)
    left_names = [entry.name for entry in tmp_path.iterdir()]
    assert len(left_names) == 1
    assert left_names[0].startswith(NEW_REPO_PREFIX)
    create_campaign_repo(target, campaign_id="camp-1", config=config, now=clock)
    assert_whole_history(target)


def save_random_kill_round(campaign_path: Path, round_number: int, delay_seconds: float) -> None:
    with start_child(
        campaign_path=str(campaign_path),
        kill_point="none",
        label=f"round-{round_number}",
        step_count=RANDOM_ROUND_STEPS,
    ) as child:
        assert_child_ready(child)
        time.sleep(delay_seconds)
        os.killpg(child.pid, signal.SIGKILL)
        assert_child_killed(child)


def find_reopened_campaign(campaign_path: Path) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
    """Return the history after reopening and the paths it discarded; None while still locked."""
    try:
        with open_campaign_repo(campaign_path, now=fixed_now) as repo:
            return repo.git.read_commit_ids(), repo.discarded_paths
    except RepoLockedError:
        return None


def read_reopened_campaign(campaign_path: Path) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Retry while a killed git still holds the lock: Linux lets it finish an fsync first."""
    deadline = time.monotonic() + CHILD_TIMEOUT_SECONDS
    reopened = find_reopened_campaign(campaign_path)
    while reopened is None:
        assert time.monotonic() < deadline, "the campaign stayed locked after the kill"
        time.sleep(0.05)
        reopened = find_reopened_campaign(campaign_path)
    return reopened


def test_random_group_kills_never_lose_a_committed_step(saved_campaign: Path) -> None:
    seed = int(os.environ.get(SEED_VARIABLE) or random.randrange(2**32))
    print(f"random kill seed: {seed}")
    delays = random.Random(seed)
    reopened_campaigns: list[tuple[tuple[str, ...], tuple[str, ...]]] = []
    for round_number in range(RANDOM_ROUNDS):
        save_random_kill_round(saved_campaign, round_number, delays.uniform(0.2, 1.5))
        reopened_campaigns.append(read_reopened_campaign(saved_campaign))
    histories = [history for history, _ in reopened_campaigns]
    for earlier, later in itertools.pairwise(histories):
        assert later[: len(earlier)] == earlier
    assert any(discarded_paths for _, discarded_paths in reopened_campaigns)
    with open_campaign_repo(saved_campaign, now=fixed_now) as repo:
        reasons = to_decision_reasons(repo.writer.read_saved_state().events)
    assert any(reason.startswith("round-") for reason in reasons)
    assert_whole_history(saved_campaign)
