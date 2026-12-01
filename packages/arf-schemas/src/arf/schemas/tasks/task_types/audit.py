"""Audit: integrity checks on a frozen copy of the code and paper."""

from enum import StrEnum
from typing import Annotated, ClassVar, Literal, Self

from pydantic import Field, model_validator

from arf.schemas.base import GitCommit, NonEmptyText, SchemaModel, assert_unique
from arf.schemas.references import EvidenceList
from arf.schemas.tasks.result import ResultEnvelope
from arf.schemas.tasks.task import DirectionTaskEnvelope, Harness, Role, TaskType


class AuditCheck(StrEnum):
    """The integrity checks an audit can run."""

    RERUN_NUMBERS = "rerun_numbers"
    CITATIONS = "citations"
    METHOD_VS_CODE = "method_vs_code"
    LEAKAGE = "leakage"
    SEED_SELECTION = "seed_selection"
    PROTOCOL = "protocol"


class FindingSeverity(StrEnum):
    """A blocking finding fails the audit; a note does not."""

    BLOCKING = "blocking"
    NOTE = "note"


class AuditFinding(SchemaModel):
    check: AuditCheck
    severity: FindingSeverity
    description: NonEmptyText
    evidence: EvidenceList


class AuditInput(SchemaModel):
    frozen_commit: GitCommit
    checks: Annotated[tuple[AuditCheck, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def assert_checks_unique(self) -> Self:
        assert_unique(self.checks, field_name="checks")
        return self


class AuditOutput(SchemaModel):
    has_passed: bool
    completed_checks: tuple[AuditCheck, ...]
    findings: tuple[AuditFinding, ...]

    @model_validator(mode="after")
    def assert_checks_unique(self) -> Self:
        assert_unique(self.completed_checks, field_name="completed_checks")
        return self

    @model_validator(mode="after")
    def assert_verdict_matches_findings(self) -> Self:
        has_blocking = any(
            finding.severity is FindingSeverity.BLOCKING for finding in self.findings
        )
        if self.has_passed == has_blocking:
            raise ValueError("has_passed: must be false exactly when a finding is blocking")
        return self


class AuditTask(DirectionTaskEnvelope[AuditInput]):
    """Scripts can run every check except method against code, which needs an LLM."""

    can_skip_llm: ClassVar[bool] = True

    task_type: Literal[TaskType.AUDIT]
    role: Literal[Role.INTEGRITY_AUDITOR]

    @model_validator(mode="after")
    def assert_method_check_has_llm(self) -> Self:
        needs_llm = AuditCheck.METHOD_VS_CODE in self.input.checks
        if needs_llm and self.routing.harness is Harness.NONE:
            raise ValueError("routing.harness: method_vs_code needs an LLM")
        return self


class AuditResult(ResultEnvelope[AuditOutput]):
    task_type: Literal[TaskType.AUDIT]


def find_audit_mismatches(task_input: AuditInput, output: AuditOutput) -> tuple[str, ...]:
    """Every requested check ran, so a pass never hides a skipped one."""
    mismatches: list[str] = []
    if set(output.completed_checks) != set(task_input.checks):
        mismatches.append("output.completed_checks: differs from the checks the task requested")
    if not {finding.check for finding in output.findings} <= set(task_input.checks):
        mismatches.append("output.findings: names a check the task did not request")
    return tuple(mismatches)
