"""The check at the boundary: raw JSON in, a valid task or result out."""

from pydantic import TypeAdapter, ValidationError

from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.result import ResultStatus
from arf.schemas.tasks.review_scores import find_review_mismatches
from arf.schemas.tasks.task import Harness, LadderTaskEnvelope
from arf.schemas.tasks.task_types.audit import AuditInput, AuditOutput, find_audit_mismatches
from arf.schemas.tasks.task_types.contribution_scoring import ContributionScoringInput
from arf.schemas.tasks.task_types.frontier_scan import (
    FrontierScanInput,
    FrontierScanOutput,
    find_frontier_scan_mismatches,
)
from arf.schemas.tasks.task_types.holdout_review import HoldoutReviewInput, HoldoutReviewOutput
from arf.schemas.tasks.task_types.hyperparameter_tuning import (
    HyperparameterTuningInput,
    HyperparameterTuningOutput,
    find_hyperparameter_tuning_mismatches,
)
from arf.schemas.tasks.task_types.idea_generation import (
    IdeaGenerationInput,
    IdeaGenerationOutput,
    find_idea_generation_mismatches,
)
from arf.schemas.tasks.task_types.intake import (
    IntakeInput,
    IntakeOutput,
    find_intake_mismatches,
)
from arf.schemas.tasks.task_types.internal_review import InternalReviewInput, InternalReviewOutput
from arf.schemas.tasks.task_types.kill_review import KillReviewInput
from arf.schemas.tasks.task_types.refutation_scan import RefutationScanInput
from arf.schemas.tasks.task_types.resource_estimation import (
    ResourceEstimationInput,
    ResourceEstimationOutput,
    find_resource_estimation_mismatches,
)
from arf.schemas.tasks.task_types.search_step import (
    SearchStepInput,
    SearchStepOutput,
    find_search_step_mismatches,
)
from arf.schemas.tasks.task_types.tournament import (
    TournamentInput,
    TournamentOutput,
    find_tournament_mismatches,
)
from arf.schemas.tasks.task_types.writing import (
    WritingInput,
    WritingOutput,
    find_writing_mismatches,
)

TASK_ADAPTER: TypeAdapter[Task] = TypeAdapter(Task)
RESULT_ADAPTER: TypeAdapter[TaskResult] = TypeAdapter(TaskResult)

# Error text quotes worker input, so it is bounded and escaped before anyone logs it.
MAX_ERRORS = 50
MAX_ERROR_LENGTH = 300


class SchemaViolation(ValueError):
    """A task or result that breaks its schema; each of `errors` is one printable, short line."""

    def __init__(self, errors: tuple[str, ...]) -> None:
        self.errors = tuple(_to_log_line(error) for error in errors[:MAX_ERRORS])
        super().__init__("\n".join(self.errors))


def to_task(raw_json: str | bytes) -> Task:
    """Return the task `raw_json` holds; raise SchemaViolation when it breaks its schema."""
    return _to_validated(TASK_ADAPTER, raw_json)


def to_result(raw_json: str | bytes, *, task: Task) -> TaskResult:
    """Return the result `raw_json` holds for `task`.

    Raises SchemaViolation when it breaks its schema or does not answer that task.
    """
    task_result = _to_validated(RESULT_ADAPTER, raw_json)
    mismatches = (
        _find_identity_mismatches(task, task_result)
        or _find_model_mismatches(task, task_result)
        or _find_level_mismatches(task, task_result)
        or _find_content_mismatches(task, task_result)
    )
    if mismatches:
        raise SchemaViolation(mismatches)
    return task_result


def _to_log_line(error: str) -> str:
    escaped = "".join(
        char if char.isprintable() else char.encode("unicode_escape").decode()
        for char in error[:MAX_ERROR_LENGTH]
    )
    return escaped[:MAX_ERROR_LENGTH]


def _to_validated[PayloadT](adapter: TypeAdapter[PayloadT], raw_json: str | bytes) -> PayloadT:
    try:
        return adapter.validate_json(raw_json)
    except ValidationError as error:
        error_lines = _to_error_lines(error)
    # Raised outside `except`: a chained pydantic error would print raw worker text in tracebacks.
    raise SchemaViolation(error_lines)


def _to_error_lines(error: ValidationError) -> tuple[str, ...]:
    return tuple(
        f"{'.'.join(str(part) for part in detail['loc']) or 'payload'}: {detail['msg']}"
        for detail in error.errors(include_url=False, include_input=False)
    )


def _find_identity_mismatches(task: Task, task_result: TaskResult) -> tuple[str, ...]:
    mismatches: list[str] = []
    if task_result.task_id != task.task_id:
        mismatches.append(f"task_id: {task_result.task_id!r} does not answer {task.task_id!r}")
    if task_result.task_type != task.task_type:
        mismatches.append(
            f"task_type: {task_result.task_type!r} does not answer {task.task_type!r}"
        )
    return tuple(mismatches)


def _find_model_mismatches(task: Task, task_result: TaskResult) -> tuple[str, ...]:
    needs_model = task.routing.harness is not Harness.NONE
    has_model = task_result.actual_model is not None
    if has_model and not needs_model:
        return ("actual_model: not allowed, the task was routed to no LLM",)
    if needs_model and not has_model and task_result.status is ResultStatus.SUCCESS:
        return ("actual_model: required, the model that answered is always recorded",)
    return ()


def _find_level_mismatches(task: Task, task_result: TaskResult) -> tuple[str, ...]:
    if not isinstance(task, LadderTaskEnvelope):
        return ()
    measured_levels = {measured.fidelity_level for measured in task_result.measurements}
    if measured_levels <= {task.fidelity_level}:
        return ()
    return (f"measurements.fidelity_level: differs from the task's {task.fidelity_level}",)


def _find_content_mismatches(task: Task, task_result: TaskResult) -> tuple[str, ...]:
    if task_result.output is None:
        return ()
    measurements = task_result.measurements
    match task.input, task_result.output:
        case AuditInput() as task_input, AuditOutput() as output:
            return find_audit_mismatches(task_input, output, measurements)
        case FrontierScanInput() as task_input, FrontierScanOutput() as output:
            return find_frontier_scan_mismatches(task_input, output)
        case HyperparameterTuningInput() as task_input, HyperparameterTuningOutput() as output:
            return find_hyperparameter_tuning_mismatches(task_input, output, measurements)
        case IdeaGenerationInput() as task_input, IdeaGenerationOutput() as output:
            return find_idea_generation_mismatches(task_input, output)
        case IntakeInput() as task_input, IntakeOutput() as output:
            return find_intake_mismatches(task_input, output)
        case HoldoutReviewInput() as task_input, HoldoutReviewOutput() as output:
            return find_review_mismatches(task_input, output)
        case InternalReviewInput() as task_input, InternalReviewOutput() as output:
            return find_review_mismatches(task_input, output)
        case WritingInput() as task_input, WritingOutput() as output:
            return find_writing_mismatches(task_input, output)
        case ResourceEstimationInput() as task_input, ResourceEstimationOutput() as output:
            return find_resource_estimation_mismatches(task_input, output)
        case SearchStepInput() as task_input, SearchStepOutput() as output:
            return find_search_step_mismatches(task_input, output, measurements)
        case TournamentInput() as task_input, TournamentOutput() as output:
            return find_tournament_mismatches(task_input, output)
        case (
            ContributionScoringInput() | KillReviewInput() | RefutationScanInput(),
            _,
        ):
            return ()
        case _:
            raise ValueError(f"no content check for task type {task.task_type!r}")
