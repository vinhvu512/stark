import contextlib
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Generator
from dataclasses import dataclass
from pathlib import Path

import pytest

from arf.control.repo.campaign import RepoLockedError, open_campaign_repo
from arf.control.repo.consistency import find_repo_problems
from arf.control.repo.git import GitRepo
from arf.control.repo.layout import EVENT_LOG
from arf.control.repo.logs import to_events
from arf.control.state_machine.loop import save_next_transition, save_transitions_until_idle
from arf.control.state_machine.open_steps import parse_task_id
from arf.control.state_machine.snapshot import read_state_files
from arf.schemas.campaign_events import CampaignEvent, CampaignEventType

from .fake_campaign import (
    CAMPAIGN_ID,
    FakeJudge,
    FakeLauncher,
    FinishedCampaign,
    StopRequestedError,
    fixed_now,
    save_fake_campaign,
    save_new_campaign,
)
from .loop_kill_child import AFTER_RESULT, DURING_TRANSITION, KILL_POLICY, READY_LINE

Event = CampaignEventType
REPO_ROOT = Path(__file__).resolve().parents[3]
CHILD_MODULE = "tests.control.state_machine.loop_kill_child"
CHILD_TIMEOUT_SECONDS = 60
PROPOSED_STEP = "portfolio-v1-d001-proposed-v1"
REVIEW_STEP = "d001-paused-v1-review"
RANDOM_ROUNDS = 10
# Set it to the seed a failed run printed to replay the same kill points.
SEED_VARIABLE = "ARF_LOOP_KILL_SEED"


@pytest.fixture(scope="module")
def portfolio_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A campaign just into Portfolio: d001 is proposed and its step has two open slots."""
    path = tmp_path_factory.mktemp("template") / "camp-1"
    save_new_campaign(path, KILL_POLICY.idea_count)
    judge = FakeJudge(KILL_POLICY)
    with open_campaign_repo(path, now=fixed_now) as repo:
        for _ in range(4):
            assert save_next_transition(repo, FakeLauncher(KILL_POLICY, path), judge)
    return path


@pytest.fixture(scope="module")
def reference_campaign(
    portfolio_template: Path, tmp_path_factory: pytest.TempPathFactory
) -> FinishedCampaign:
    """The same campaign driven from the template with no stop at all."""
    path = copy_campaign(portfolio_template, tmp_path_factory.mktemp("reference"))
    return save_fake_campaign(path, FakeLauncher(KILL_POLICY, path.with_name("sessions")))


def copy_campaign(template: Path, folder: Path) -> Path:
    path = folder / "camp-1"
    shutil.copytree(template, path, symlinks=True)
    return path


def build_launcher(
    folder: Path,
    *,
    statuses: dict[str, str] | None = None,
    stop_before: frozenset[str] = frozenset(),
    stop_after: frozenset[str] = frozenset(),
) -> FakeLauncher:
    return FakeLauncher(
        KILL_POLICY,
        folder / "sessions",
        statuses=statuses or {},
        stop_before=stop_before,
        stop_after=stop_after,
    )


def save_until_stopped(path: Path, launcher: FakeLauncher) -> None:
    with open_campaign_repo(path, now=fixed_now) as repo, pytest.raises(StopRequestedError):
        save_transitions_until_idle(repo, launcher, FakeJudge(KILL_POLICY))


@dataclass(frozen=True)
class Restart:
    discarded_paths: tuple[str, ...]
    events: tuple[CampaignEvent, ...]


def save_restarted_transition(path: Path, launcher: FakeLauncher) -> Restart:
    """Reopen after the stop and save exactly one transition."""
    with open_campaign_repo(path, now=fixed_now) as repo:
        assert save_next_transition(repo, launcher, FakeJudge(KILL_POLICY))
        return Restart(repo.discarded_paths, repo.writer.read_saved_state().events)


def to_step_ids(task_ids: list[str]) -> set[str | None]:
    return {getattr(parse_task_id(task_id), "step_id", None) for task_id in task_ids}


def has_resume_event(events: tuple[CampaignEvent, ...]) -> bool:
    return any(event.event_type is Event.RESUME for event in events)


def test_a_clean_stop_between_slots_resumes_the_step_with_the_slot_left(
    portfolio_template: Path, tmp_path: Path
) -> None:
    path = copy_campaign(portfolio_template, tmp_path)
    first = build_launcher(tmp_path, stop_before=frozenset({f"{PROPOSED_STEP}-s2-a1"}))
    save_until_stopped(path, first)
    second = build_launcher(tmp_path)
    restart = save_restarted_transition(path, second)
    assert first.asked_task_ids == [f"{PROPOSED_STEP}-s1-a1", f"{PROPOSED_STEP}-s2-a1"]
    assert second.asked_task_ids == [f"{PROPOSED_STEP}-s2-a1"]
    assert (restart.discarded_paths, has_resume_event(restart.events)) == ((), False)
    assert (restart.events[-1].event_type, restart.events[-1].step) == (
        Event.PROMOTION,
        PROPOSED_STEP,
    )


@pytest.mark.parametrize("failure", ["rejected", "timeout"])
def test_a_failed_attempt_then_a_restart_retries_the_slot_with_the_next_attempt(
    portfolio_template: Path, tmp_path: Path, failure: str
) -> None:
    path = copy_campaign(portfolio_template, tmp_path)
    failed_task_id = f"{PROPOSED_STEP}-s1-a1"
    first = build_launcher(
        tmp_path,
        statuses={failed_task_id: failure},
        stop_after=frozenset({failed_task_id}),
    )
    save_until_stopped(path, first)
    second = build_launcher(tmp_path)
    restart = save_restarted_transition(path, second)
    failed_event = next(event for event in restart.events if event.task_id == failed_task_id)
    assert failed_event.event_type is (
        Event.RESULT_REJECTED if failure == "rejected" else Event.RESULT_ACCEPTED
    )
    assert first.asked_task_ids == [failed_task_id]
    assert second.asked_task_ids == [f"{PROPOSED_STEP}-s1-a2", f"{PROPOSED_STEP}-s2-a1"]
    assert to_step_ids(first.asked_task_ids + second.asked_task_ids) == {PROPOSED_STEP}
    assert restart.events[-1].step == PROPOSED_STEP


def test_a_committed_kill_review_is_judged_on_restart_without_running_again(
    portfolio_template: Path, tmp_path: Path
) -> None:
    path = copy_campaign(portfolio_template, tmp_path)
    review_task_id = f"{REVIEW_STEP}-s1-a1"
    first = build_launcher(tmp_path, stop_after=frozenset({review_task_id}))
    save_until_stopped(path, first)
    second = build_launcher(tmp_path)
    restart = save_restarted_transition(path, second)
    accepted = next(event for event in restart.events if event.task_id == review_task_id)
    kill = restart.events[-1]
    assert first.asked_task_ids[-1] == review_task_id
    assert second.asked_task_ids == []
    assert (kill.event_type, kill.step, kill.parent_id) == (
        Event.KILL,
        REVIEW_STEP,
        accepted.event_id,
    )


@contextlib.contextmanager
def start_child(**arguments: object) -> Generator[subprocess.Popen[str]]:
    """The child leads its own process group; whatever is left of the group dies on exit."""
    child = subprocess.Popen(
        [sys.executable, "-m", CHILD_MODULE, json.dumps(arguments)],
        cwd=REPO_ROOT,
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        yield child
    finally:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(child.pid, signal.SIGKILL)
        child.wait(timeout=CHILD_TIMEOUT_SECONDS)
        if child.stdout is not None:
            child.stdout.close()


def save_killed_child_campaign(path: Path, kill_point: str, kill_number: int) -> None:
    with start_child(
        campaign_path=str(path),
        session_root=str(path.with_name("child-sessions")),
        kill_point=kill_point,
        kill_number=kill_number,
    ) as child:
        assert child.stdout is not None
        assert child.stdout.readline().strip() == READY_LINE
        assert child.wait(timeout=CHILD_TIMEOUT_SECONDS) == -signal.SIGKILL


def find_reopened_campaign(path: Path) -> Restart | None:
    """Return what reopening discarded and the log after it; None while still locked."""
    try:
        with open_campaign_repo(path, now=fixed_now) as repo:
            return Restart(repo.discarded_paths, repo.writer.read_saved_state().events)
    except RepoLockedError:
        return None


def read_reopened_campaign(path: Path) -> Restart:
    """Retry while a killed git still holds the lock."""
    deadline = time.monotonic() + CHILD_TIMEOUT_SECONDS
    reopened = find_reopened_campaign(path)
    while reopened is None:
        assert time.monotonic() < deadline, "the campaign stayed locked after the kill"
        time.sleep(0.05)
        reopened = find_reopened_campaign(path)
    return reopened


def to_result_task_ids(events: tuple[CampaignEvent, ...]) -> set[str]:
    return {event.task_id for event in events if event.task_id is not None}


def to_decided_moves(events: tuple[CampaignEvent, ...]) -> list[tuple[object, ...]]:
    return [
        (event.event_type, event.step, event.direction_id, event.transition)
        for event in events
        if event.step is not None
    ]


def count_decided_steps(events: tuple[CampaignEvent, ...]) -> int:
    return len({event.step_sha256 for event in events if event.step is not None})


def read_head_events(path: Path) -> tuple[CampaignEvent, ...]:
    git = GitRepo(path)
    return to_events(git.read_file_at(git.read_head(), EVENT_LOG) or b"")


def read_head_state_files(path: Path) -> dict[str, bytes]:
    git = GitRepo(path)
    return read_state_files(git, git.read_head())


def assert_killed_round_resumes(
    reference: FinishedCampaign, path: Path, kill_point: str, kill_number: int
) -> None:
    save_killed_child_campaign(path, kill_point, kill_number)
    reopened = read_reopened_campaign(path)
    committed_task_ids = to_result_task_ids(reopened.events)
    finished = save_fake_campaign(path, FakeLauncher(KILL_POLICY, path.with_name("sessions")))
    asked_task_ids = set(finished.asked_task_ids)
    assert has_resume_event(finished.events) is (kill_point == DURING_TRANSITION)
    assert bool(reopened.discarded_paths) is (kill_point == DURING_TRANSITION)
    assert asked_task_ids.isdisjoint(committed_task_ids)
    assert asked_task_ids | committed_task_ids == to_result_task_ids(reference.events)
    assert to_decided_moves(finished.events) == to_decided_moves(reference.events)
    assert read_head_state_files(path) == read_head_state_files(reference.path)
    assert find_repo_problems(GitRepo(path), campaign_id=CAMPAIGN_ID) == ()


def test_seeded_kills_after_a_result_or_during_a_transition_resume_the_same_steps(
    portfolio_template: Path, reference_campaign: FinishedCampaign, tmp_path: Path
) -> None:
    """Even rounds die after a result commit, odd ones while writing a transition."""
    seed = int(os.environ.get(SEED_VARIABLE) or random.randrange(2**32))
    print(f"loop kill seed: {seed}")
    kill_numbers = random.Random(seed)
    template_events = read_head_events(portfolio_template)
    reference_events = reference_campaign.events
    result_count = len(to_result_task_ids(reference_events))
    decided_count = count_decided_steps(reference_events) - count_decided_steps(template_events)
    for round_number in range(RANDOM_ROUNDS):
        is_after_result = round_number % 2 == 0
        kill_point = AFTER_RESULT if is_after_result else DURING_TRANSITION
        last_number = result_count if is_after_result else decided_count
        path = copy_campaign(portfolio_template, tmp_path / f"round-{round_number}")
        assert_killed_round_resumes(
            reference_campaign, path, kill_point, kill_numbers.randint(1, last_number)
        )
