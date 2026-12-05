"""A fake launcher and judge that drive the loop through whole campaigns, and their repo setup.

The judge rebuilds every trigger from the state and the committed results it is given; the launcher
answers each task id it is asked for, failing only the ids its `statuses` name.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import Any, assert_never

from pydantic import TypeAdapter

from arf.control.config.merged_file import read_merged_config
from arf.control.repo.campaign import create_campaign_repo, open_campaign_repo
from arf.control.repo.consistency import find_repo_problems
from arf.control.repo.git import GitRepo
from arf.control.repo.step import EventDraft, Step
from arf.control.state_machine.consistency import find_state_problems
from arf.control.state_machine.loop import ResultSaver, save_transitions_until_idle
from arf.control.state_machine.open_steps import OpenStep, Slot, StepKind, StepScope, parse_task_id
from arf.control.state_machine.snapshot import CampaignSnapshot, read_snapshot
from arf.control.state_machine.triggers import (
    AllocatorDecision,
    AuditFinding,
    AuditOutcome,
    BudgetSpent,
    ConfirmationFailed,
    ConfirmationHeld,
    ContractReady,
    DraftComplete,
    ExploreExhausted,
    Gate,
    GateDecision,
    KillReviewed,
    ResourcesAllocated,
    SeedsPassed,
    ShortlistApproved,
    ShortlistReady,
    Trigger,
)
from arf.schemas.campaign_events import CampaignEvent, CampaignEventType
from arf.schemas.campaign_state import CampaignStage, DirectionStage
from arf.schemas.ledger import IdeaKey, LedgerEntry
from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.task import TaskType
from arf.schemas.tasks.task_types.kill_review import KillReviewTrigger, KillVerdict
from arf.schemas.tasks.validation import to_result, to_task

MERGED_CONFIG = Path(__file__).resolve().parents[1] / "config" / "merged_config_v1.json"
SAMPLES = resources.files("arf.schemas.tasks") / "samples"
IDEA = json.loads((SAMPLES / "idea_generation" / "result.json").read_bytes())["output"]["ideas"][0]
LEDGER_ADAPTER: TypeAdapter[LedgerEntry] = TypeAdapter(LedgerEntry)
SAVED_AT = datetime(2026, 12, 2, 6, 0, tzinfo=UTC)
CAMPAIGN_ID = "camp-1"
FAILURE_FIELDS: Mapping[str, dict[str, object]] = {
    "timeout": {"status": "timeout", "failure_kind": "limit_reached"},
    "rejected": {"status": "schema_mismatch", "failure_kind": "wrong_shape"},
    "error": {"status": "error", "failure_kind": "session_failed"},
}
# Slots cost a commit each, so only the steps a test resumes have them by default.
DEFAULT_SLOT_COUNTS: Mapping[StepKind, int] = {StepKind.DIRECTION: 1, StepKind.KILL_REVIEW: 1}
SLOT_TASK_TYPES: Mapping[StepKind, TaskType] = {
    StepKind.CAMPAIGN: TaskType.IDEA_GENERATION,
    StepKind.GATE: TaskType.IDEA_GENERATION,
    StepKind.GROUP: TaskType.HYPERPARAMETER_TUNING,
    StepKind.DIRECTION: TaskType.HYPERPARAMETER_TUNING,
    StepKind.KILL_REVIEW: TaskType.KILL_REVIEW,
}


class StopRequestedError(Exception):
    """The launcher stops the controller here, as a clean stop between two commits would."""


@dataclass(frozen=True, kw_only=True)
class CampaignPolicy:
    """What the fake workers find. `leader_id` wins every level; reviews kill unless kept.

    `failed_confirmations` holds (direction id, Confirm visit) pairs; `misfired_ids` are proposed
    directions whose step gives a trigger Proposed refuses.
    """

    idea_count: int = 1
    leader_id: str = "d001"
    slot_counts: Mapping[StepKind, int] = field(default_factory=lambda: DEFAULT_SLOT_COUNTS)
    kept_ids: frozenset[str] = frozenset()
    failed_confirmations: frozenset[tuple[str, int]] = frozenset()
    misfired_ids: frozenset[str] = frozenset()
    audit_outcomes: tuple[AuditOutcome, ...] = ()
    is_explore_dry: bool = False


def fixed_now() -> datetime:
    return SAVED_AT


def build_idea(number: int) -> IdeaKey:
    return IdeaKey(source_task_id="task-003", idea_id=f"idea-{number:02d}")


def find_campaign_problems(path: Path) -> tuple[str, ...]:
    """Every repo and state problem in the campaign's history."""
    git = GitRepo(path)
    return (*find_repo_problems(git, campaign_id=CAMPAIGN_ID), *find_state_problems(git))


def save_new_campaign(path: Path, idea_count: int) -> None:
    """Create the campaign and record its ideas, as the Explore stage will."""
    create_campaign_repo(
        path, campaign_id=CAMPAIGN_ID, config=read_merged_config(MERGED_CONFIG), now=fixed_now
    )
    recorded_entries = tuple(
        LEDGER_ADAPTER.validate_json(
            json.dumps(
                {
                    "kind": "idea_recorded",
                    "event_id": 1,
                    "source_task_id": "task-003",
                    "idea": {**IDEA, "idea_id": build_idea(number).idea_id},
                }
            )
        )
        for number in range(1, idea_count + 1)
    )
    draft = EventDraft(
        event_type=CampaignEventType.DECISION, reason="ideas", ledger_entries=recorded_entries
    )
    with open_campaign_repo(path, now=fixed_now) as repo:
        repo.writer.save_step(Step(events=(draft,)))


@dataclass
class FakeLauncher:
    """Answers every task id it is asked for with a sample result of the slot's task type."""

    policy: CampaignPolicy
    session_root: Path
    statuses: Mapping[str, str] = field(default_factory=dict[str, str])
    stop_before: frozenset[str] = frozenset()
    stop_after: frozenset[str] = frozenset()
    asked_task_ids: list[str] = field(default_factory=list[str])

    def save_attempt(self, slot: Slot, open_step: OpenStep, saver: ResultSaver) -> None:
        task_id = slot.next_task_id
        self.asked_task_ids.append(task_id)
        if task_id in self.stop_before:
            raise StopRequestedError(task_id)
        task, task_result = self.build_attempt(slot)
        session_folder = self.session_root / task_id
        session_folder.mkdir(parents=True, exist_ok=True)
        saver.save_result(task, task_result, session_folder, stored_scores={})
        if task_id in self.stop_after:
            raise StopRequestedError(task_id)

    def build_attempt(self, slot: Slot) -> tuple[Task, TaskResult]:
        task_id = slot.next_task_id
        if parse_task_id(task_id) is None:
            raise ValueError(f"the loop asked for an id it did not mint: {task_id!r}")
        task = build_task(slot.task_type, task_id, slot.direction_id)
        result_fields = self.build_result_fields(slot.task_type, task_id, slot.direction_id)
        return task, to_result(json.dumps(result_fields), task=task)

    def build_result_fields(
        self, task_type: TaskType, task_id: str, direction_id: str | None
    ) -> dict[str, Any]:
        result_fields = json.loads((SAMPLES / task_type / "result.json").read_bytes())
        result_fields.update(task_id=task_id, files=[])
        if task_type is TaskType.KILL_REVIEW:
            is_kept = direction_id in self.policy.kept_ids
            verdict = KillVerdict.KEEP if is_kept else KillVerdict.KILL
            result_fields["output"]["verdict"] = verdict
        failure = self.statuses.get(task_id)
        if failure is None:
            return result_fields
        return {
            **result_fields,
            **FAILURE_FIELDS[failure],
            "output": None,
            "failure_reason": f"scripted {failure}",
        }


def build_task(task_type: TaskType, task_id: str, direction_id: str | None) -> Task:
    task_fields = json.loads((SAMPLES / task_type / "task.json").read_bytes())
    task_fields.update(task_id=task_id, campaign_id=CAMPAIGN_ID, direction_id=direction_id)
    return to_task(json.dumps(task_fields))


@dataclass(frozen=True)
class FakeJudge:
    """Rebuilds each trigger from the state and the committed results; it keeps no memory."""

    policy: CampaignPolicy

    def build_slot_task_types(self, scope: StepScope) -> tuple[TaskType, ...]:
        """`slot_counts` slots per step; a group has them once per member direction."""
        slot_count = self.policy.slot_counts.get(scope.kind, 0)
        return (SLOT_TASK_TYPES[scope.kind],) * slot_count

    def build_trigger(
        self,
        open_step: OpenStep,
        snapshot: CampaignSnapshot,
        events: tuple[CampaignEvent, ...],
    ) -> Trigger | None:
        scope = open_step.scope
        match scope.kind:
            case StepKind.GATE:
                return self.build_gate_trigger(scope.stage)
            case StepKind.CAMPAIGN:
                return self.build_campaign_trigger(snapshot)
            case StepKind.GROUP:
                return self.build_group_trigger(scope)
            case StepKind.DIRECTION:
                return self.build_direction_trigger(scope, snapshot)
            case StepKind.KILL_REVIEW:
                return build_review_trigger(open_step)
            case _:
                assert_never(scope.kind)

    def build_gate_trigger(self, stage: CampaignStage) -> Trigger:
        match stage:
            case CampaignStage.AWAITING_G0:
                return GateDecision(reason="go", gate=Gate.G0, is_approved=True)
            case CampaignStage.AWAITING_G1:
                ideas = tuple(build_idea(number) for number in range(1, self.policy.idea_count + 1))
                return ShortlistApproved(reason="approved", ideas=ideas)
            case CampaignStage.AWAITING_G2:
                return GateDecision(reason="submit", gate=Gate.G2, is_approved=True)
            case _:
                raise ValueError(f"no gate at {stage}")

    def build_campaign_trigger(self, snapshot: CampaignSnapshot) -> Trigger | None:
        campaign = snapshot.campaign
        match campaign.stage:
            case CampaignStage.INTAKE:
                return ContractReady(reason="contract ready")
            case CampaignStage.EXPLORE if self.policy.is_explore_dry:
                return ExploreExhausted(reason="no idea cleared the bar")
            case CampaignStage.EXPLORE:
                return ShortlistReady(reason="ideas cleared the bar")
            case CampaignStage.PORTFOLIO:
                return build_portfolio_trigger(snapshot)
            case CampaignStage.WRITING:
                return DraftComplete(reason="draft complete")
            case CampaignStage.AUDIT:
                audit_visit = dict(campaign.visits)[CampaignStage.AUDIT]
                return AuditFinding(reason="audited", kind=self.find_audit_outcome(audit_visit))
            case _:
                raise ValueError(f"no campaign step at {campaign.stage}")

    def find_audit_outcome(self, audit_visit: int) -> AuditOutcome:
        outcomes = self.policy.audit_outcomes
        return outcomes[audit_visit - 1] if audit_visit <= len(outcomes) else AuditOutcome.PASSED

    def build_group_trigger(self, scope: StepScope) -> Trigger:
        level = scope.direction_stage
        if level is None:
            raise ValueError(f"group {scope.step_id} has no level")
        direction_ids = frozenset(scope.direction_ids)
        leader_ids = direction_ids & {self.policy.leader_id}
        if level is DirectionStage.SEEDS and leader_ids:
            return SeedsPassed(reason="seeds hold", direction_id=self.policy.leader_id)
        promoted = frozenset[str]() if level is DirectionStage.SEEDS else leader_ids
        return AllocatorDecision(
            reason="the leader goes on",
            level=level,
            promoted=promoted,
            paused=direction_ids - promoted,
        )

    def build_direction_trigger(self, scope: StepScope, snapshot: CampaignSnapshot) -> Trigger:
        direction = snapshot.find_direction(scope.direction_ids[0])
        if direction is None:
            raise ValueError(f"{scope.step_id}: no direction")
        direction_id = direction.direction_id
        if direction.stage is DirectionStage.PROPOSED and direction_id in self.policy.misfired_ids:
            return ConfirmationHeld(reason="misfired", direction_id=direction_id)
        if direction.stage is DirectionStage.PROPOSED:
            return ResourcesAllocated(reason="slots free", direction_id=direction_id)
        confirm_visit = dict(direction.visits)[DirectionStage.CONFIRM]
        if (direction_id, confirm_visit) in self.policy.failed_confirmations:
            return ConfirmationFailed(reason="new seeds disagree", direction_id=direction_id)
        return ConfirmationHeld(reason="new seeds agree", direction_id=direction_id)


def build_portfolio_trigger(snapshot: CampaignSnapshot) -> Trigger | None:
    is_all_killed = all(state.stage is DirectionStage.KILLED for state in snapshot.directions)
    if snapshot.directions and is_all_killed:
        return BudgetSpent(reason="every direction was killed")
    return None


def build_review_trigger(open_step: OpenStep) -> Trigger:
    """Cites the review result the step committed; the verdict is read from it, not from here."""
    scope = open_step.scope
    review_task_id = open_step.slots[0].succeeded_task_id
    if review_task_id is None:
        raise ValueError(f"{scope.step_id}: no committed review")
    is_confirming = scope.direction_stage is DirectionStage.CONFIRM
    review_trigger = (
        KillReviewTrigger.CONFIRMATION_FAILED if is_confirming else KillReviewTrigger.NOT_PROMOTED
    )
    return KillReviewed(
        direction_id=scope.direction_ids[0],
        review_task_id=review_task_id,
        review_trigger=review_trigger,
    )


@dataclass(frozen=True, kw_only=True)
class FinishedCampaign:
    """Where a fake campaign stopped moving, its log, and the task ids its launcher got."""

    path: Path
    transition_count: int
    snapshot: CampaignSnapshot
    events: tuple[CampaignEvent, ...]
    asked_task_ids: tuple[str, ...]


def save_fake_campaign(
    path: Path, launcher: FakeLauncher, *, judge: FakeJudge | None = None
) -> FinishedCampaign:
    """Drive the campaign at `path` until no step moves; `judge` defaults to a FakeJudge."""
    step_judge = judge or FakeJudge(launcher.policy)
    with open_campaign_repo(path, now=fixed_now) as repo:
        transition_count = save_transitions_until_idle(repo, launcher, step_judge)
        saved = repo.writer.read_saved_state()
        snapshot = read_snapshot(repo.git, saved.head)
    return FinishedCampaign(
        path=path,
        transition_count=transition_count,
        snapshot=snapshot,
        events=saved.events,
        asked_task_ids=tuple(launcher.asked_task_ids),
    )


def save_new_fake_campaign(path: Path, policy: CampaignPolicy) -> FinishedCampaign:
    save_new_campaign(path, policy.idea_count)
    return save_fake_campaign(path, FakeLauncher(policy, path.with_name(f"{path.name}-sessions")))
