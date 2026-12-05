"""Answers short tasks that need no tools, with Claude Code in place of a direct API call."""

import os
from pathlib import Path

from arf.schemas.events import SignInMode
from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.result import FailureKind, ResultStatus
from arf.schemas.tasks.task import TaskType
from arf.workers.harness.claude_code.events import SessionReport
from arf.workers.harness.claude_code.no_tool.prompt import build_prompt
from arf.workers.harness.claude_code.no_tool.session import (
    SessionNotStarted,
    SessionRequest,
    build_environment,
    post_session,
)
from arf.workers.harness.claude_code.output_schema import build_output_schema
from arf.workers.harness.claude_code.session_record import (
    build_llm_call_event,
    save_raw_output,
    save_session_record,
)
from arf.workers.harness.claude_code.session_result import (
    SessionFailure,
    build_failed_result,
    build_session_result,
    build_unstarted_result,
    find_model_swap,
    find_session_failure,
)
from arf.workers.harness.claude_code.session_setup import (
    UnsupportedTask,
    assert_folder_outside_repo,
    get_model,
)
from arf.workers.harness.claude_code.sign_in import SessionCredential, SignIn, SignInError
from arf.workers.harness.input_files import UnreadableInput, read_input_files, read_skill
from arf.workers.harness.session_folder import SessionFolderError, create_session_folder

# Types whose result holds only an answer: no files, no measurements.
NO_TOOL_TASK_TYPES = frozenset(
    {
        TaskType.TOURNAMENT,
        TaskType.REFUTATION_SCAN,
        TaskType.RESOURCE_ESTIMATION,
        TaskType.INTERNAL_REVIEW,
        TaskType.HOLDOUT_REVIEW,
    }
)
# The operating system refuses to wait for weeks, and only after the session has started.
MAX_WALL_SECONDS = 86_400


class NoToolAdapter:
    """A `HarnessAdapter` for tasks that only need the model to read and answer.

    Without `sign_in`, sessions use the login of the machine the adapter runs on.
    """

    def __init__(
        self,
        *,
        skills_folder: Path,
        executable: str = "claude",
        sign_in: SignIn | None = None,
    ) -> None:
        self._skills_folder = skills_folder
        self._executable = executable
        self._sign_in = sign_in

    def answer_task(self, task: Task, *, campaign_repo: Path, session_folder: Path) -> TaskResult:
        """Return the checked result; whatever goes wrong gives a failed result."""
        try:
            assert_folder_outside_repo(session_folder, campaign_repo)
            request = self._build_request(task, campaign_repo)
        except (UnsupportedTask, UnreadableInput) as error:
            return build_unstarted_result(task, FailureKind.REFUSED, str(error))
        try:
            folder = create_session_folder(session_folder)
        except SessionFolderError as error:
            return build_unstarted_result(task, FailureKind.NOT_STARTED, str(error))
        try:
            credential = self._find_credential(task, model=request.model)
        except SignInError as error:
            return build_unstarted_result(task, error.kind, str(error))
        try:
            return self._answer_in_session(task, request, folder=folder, credential=credential)
        finally:
            if self._sign_in is not None and credential is not None:
                self._sign_in.revoke_credential(credential)

    def _find_credential(self, task: Task, *, model: str) -> SessionCredential | None:
        if self._sign_in is None:
            return None
        return self._sign_in.get_credential(task, model=model)

    def _build_request(self, task: Task, campaign_repo: Path) -> SessionRequest:
        assert_supported(task)
        model = get_model(task)
        prompt = build_prompt(
            task,
            skill=read_skill(self._skills_folder, task.task_type),
            texts_by_path=read_input_files(campaign_repo, task.input_files),
        )
        assert task.routing.effort is not None
        return SessionRequest(
            prompt=prompt,
            output_schema=build_output_schema(task.task_type),
            model=model,
            effort=task.routing.effort,
            limits=task.limits,
        )

    def _answer_in_session(
        self,
        task: Task,
        request: SessionRequest,
        *,
        folder: Path,
        credential: SessionCredential | None,
    ) -> TaskResult:
        environment = build_environment(os.environ, credential)
        try:
            outcome = post_session(request, executable=self._executable, environment=environment)
        except SessionNotStarted as error:
            return build_unstarted_result(task, FailureKind.NOT_STARTED, str(error))
        sign_in_mode = SignInMode.HOST_LOGIN if credential is None else credential.mode
        report = outcome.report
        try:
            event = build_llm_call_event(task, report, sign_in=sign_in_mode)
            save_session_record(folder, transcript_lines=outcome.transcript_lines, events=[event])
        except OSError as error:
            reason = f"the session ran but its record could not be saved: {error}"
            failure = SessionFailure(ResultStatus.ERROR, FailureKind.SESSION_FAILED, reason)
            return build_failed_result(task, failure, report=report)
        task_result = _to_task_result(task, report, sign_in=sign_in_mode, model=request.model)
        save_raw_output(folder, task_result, report)
        return task_result


def assert_supported(task: Task) -> None:
    """Raise UnsupportedTask for a task that needs more than reading and answering."""
    if task.task_type not in NO_TOOL_TASK_TYPES:
        raise UnsupportedTask(f"{task.task_type} needs more than an answer")
    if task.limits.allowed_tools:
        raise UnsupportedTask("the task allows tools, this adapter has none")
    if task.limits.max_wall_seconds > MAX_WALL_SECONDS:
        raise UnsupportedTask(f"a short task gets at most {MAX_WALL_SECONDS} s")


def _to_task_result(
    task: Task, report: SessionReport, *, sign_in: SignInMode, model: str
) -> TaskResult:
    failure = find_session_failure(task, report)
    failure = failure or find_model_swap(report, sign_in=sign_in, model=model)
    if failure is not None:
        return build_failed_result(task, failure, report=report)
    assert report.final is not None
    return build_session_result(task, report, output=report.final.structured_output)
