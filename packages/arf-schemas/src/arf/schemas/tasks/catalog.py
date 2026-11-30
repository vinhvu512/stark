"""Every task type with its models."""

from typing import Annotated, NamedTuple

from pydantic import Field

from arf.schemas.base import SchemaModel
from arf.schemas.tasks.task import TaskType
from arf.schemas.tasks.task_types.audit import AuditResult, AuditTask
from arf.schemas.tasks.task_types.contribution_scoring import (
    ContributionScoringResult,
    ContributionScoringTask,
)
from arf.schemas.tasks.task_types.frontier_scan import FrontierScanResult, FrontierScanTask
from arf.schemas.tasks.task_types.holdout_review import HoldoutReviewResult, HoldoutReviewTask
from arf.schemas.tasks.task_types.hyperparameter_tuning import (
    HyperparameterTuningResult,
    HyperparameterTuningTask,
)
from arf.schemas.tasks.task_types.idea_generation import IdeaGenerationResult, IdeaGenerationTask
from arf.schemas.tasks.task_types.intake import IntakeResult, IntakeTask
from arf.schemas.tasks.task_types.internal_review import InternalReviewResult, InternalReviewTask
from arf.schemas.tasks.task_types.kill_review import KillReviewResult, KillReviewTask
from arf.schemas.tasks.task_types.refutation_scan import RefutationScanResult, RefutationScanTask
from arf.schemas.tasks.task_types.resource_estimation import (
    ResourceEstimationResult,
    ResourceEstimationTask,
)
from arf.schemas.tasks.task_types.search_step import SearchStepResult, SearchStepTask
from arf.schemas.tasks.task_types.tournament import TournamentResult, TournamentTask
from arf.schemas.tasks.task_types.writing import WritingResult, WritingTask

Task = Annotated[
    IntakeTask
    | FrontierScanTask
    | IdeaGenerationTask
    | RefutationScanTask
    | TournamentTask
    | ResourceEstimationTask
    | SearchStepTask
    | HyperparameterTuningTask
    | KillReviewTask
    | ContributionScoringTask
    | WritingTask
    | InternalReviewTask
    | HoldoutReviewTask
    | AuditTask,
    Field(discriminator="task_type"),
]

TaskResult = Annotated[
    IntakeResult
    | FrontierScanResult
    | IdeaGenerationResult
    | RefutationScanResult
    | TournamentResult
    | ResourceEstimationResult
    | SearchStepResult
    | HyperparameterTuningResult
    | KillReviewResult
    | ContributionScoringResult
    | WritingResult
    | InternalReviewResult
    | HoldoutReviewResult
    | AuditResult,
    Field(discriminator="task_type"),
]


class TaskTypeModels(NamedTuple):
    """The two models of one task type."""

    task: type[SchemaModel]
    task_result: type[SchemaModel]


MODELS_BY_TASK_TYPE: dict[TaskType, TaskTypeModels] = {
    TaskType.INTAKE: TaskTypeModels(IntakeTask, IntakeResult),
    TaskType.FRONTIER_SCAN: TaskTypeModels(FrontierScanTask, FrontierScanResult),
    TaskType.IDEA_GENERATION: TaskTypeModels(IdeaGenerationTask, IdeaGenerationResult),
    TaskType.REFUTATION_SCAN: TaskTypeModels(RefutationScanTask, RefutationScanResult),
    TaskType.TOURNAMENT: TaskTypeModels(TournamentTask, TournamentResult),
    TaskType.RESOURCE_ESTIMATION: TaskTypeModels(ResourceEstimationTask, ResourceEstimationResult),
    TaskType.SEARCH_STEP: TaskTypeModels(SearchStepTask, SearchStepResult),
    TaskType.HYPERPARAMETER_TUNING: TaskTypeModels(
        HyperparameterTuningTask, HyperparameterTuningResult
    ),
    TaskType.KILL_REVIEW: TaskTypeModels(KillReviewTask, KillReviewResult),
    TaskType.CONTRIBUTION_SCORING: TaskTypeModels(
        ContributionScoringTask, ContributionScoringResult
    ),
    TaskType.WRITING: TaskTypeModels(WritingTask, WritingResult),
    TaskType.INTERNAL_REVIEW: TaskTypeModels(InternalReviewTask, InternalReviewResult),
    TaskType.HOLDOUT_REVIEW: TaskTypeModels(HoldoutReviewTask, HoldoutReviewResult),
    TaskType.AUDIT: TaskTypeModels(AuditTask, AuditResult),
}
