"""Answers `claude_code` tasks that use tools, one worker container per attempt."""

import contextlib
import json
import os
import secrets
import shutil
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, cast

from arf.schemas.events import SessionEvent, SignInMode
from arf.schemas.harness import EVENTS_NAME, RAW_OUTPUT_NAME, TRANSCRIPT_NAME
from arf.schemas.tasks.catalog import Task, TaskResult
from arf.schemas.tasks.result import FailureKind, ResultStatus
from arf.schemas.tasks.task import Role, TaskType
from arf.schemas.tasks.task_types.audit import AuditCheck, AuditInput
from arf.workers.harness.claude_code.container.prompt import build_container_prompt
from arf.workers.harness.claude_code.container.staging import (
    StagedFolders,
    save_staged_folders,
    save_system_prompt,
)
from arf.workers.harness.claude_code.container.tool_events import (
    build_tool_call_events,
    read_recorded_uses,
)
from arf.workers.harness.claude_code.events import SessionReport, to_report
from arf.workers.harness.claude_code.output_schema import build_output_schema
from arf.workers.harness.claude_code.prompt import Prompt
from arf.workers.harness.claude_code.session_record import build_llm_call_event, save_raw_output
from arf.workers.harness.claude_code.session_result import (
    SessionFailure,
    build_failed_result,
    build_session_result,
    build_unstarted_result,
    find_model_swap,
    find_session_failure,
)
from arf.workers.harness.claude_code.session_setup import (
    FIXED_VARIABLES,
    UnsupportedTask,
    assert_folder_outside_repo,
    get_model,
)
from arf.workers.harness.claude_code.sign_in import SessionCredential, SignIn, SignInError
from arf.workers.harness.container.credential_scan import (
    assert_scannable_secrets,
    build_secret_patterns,
    has_secret,
)
from arf.workers.harness.container.docker_client import (
    DockerClient,
    DockerError,
    calculate_deadline_label,
    is_supported_version,
)
from arf.workers.harness.container.frozen_commit import FrozenCommitSetupError
from arf.workers.harness.container.session import (
    ContainerNotStarted,
    ContainerOutcome,
    ContainerRequest,
    SessionPaths,
    StopReason,
    post_container_session,
    sweep_expired_objects,
)
from arf.workers.harness.container.workspace_files import (
    CollectedFile,
    UnsafeWorkspace,
    read_workspace_files,
)
from arf.workers.harness.input_files import UnreadableInput, read_skill
from arf.workers.harness.session_folder import (
    SessionFolderError,
    create_session_folder,
    save_new_file,
)
from arf.workers.sandbox.container import HOME_FOLDER, ContainerLimits, ContainerSpec, Mount
from arf.workers.sandbox.network import PROXY_ALIAS, PROXY_PORT, build_egress_plan
from arf.workers.sandbox.roles import NETWORK_HOSTS, find_file_outside_folder, get_role_policy
from arf.workers.sandbox.tools import BASH_TOOL, WEB_FETCH_TOOL, find_refused_tool

DEFAULT_IMAGE = "arf-claude-code"
# Scores come from the job runner and tuning has no LLM; neither belongs in this adapter.
REFUSED_TASK_TYPES = frozenset({TaskType.SEARCH_STEP, TaskType.HYPERPARAMETER_TUNING})
MAX_WALL_SECONDS = 86_400
# The container ends itself this long after the host gives up, so an orphan cannot run on.
CONTAINER_GRACE_SECONDS = 30
LABEL_GRACE_SECONDS = 120
EGRESS_NAME = "egress.jsonl"
REDACTED = "[redacted]"


class ContainerAdapterSettings(NamedTuple):
    image: str = DEFAULT_IMAGE
    docker_executable: str = "docker"
    owner: str = f"arf-claude-code-{os.getuid()}"
    max_sessions: int = 4
    worker_limits: ContainerLimits = ContainerLimits()


class _SupportedTask(NamedTuple):
    model: str
    skill: str


class ContainerAdapter:
    """A `HarnessAdapter` for `claude_code` tasks that allow tools; each attempt gets a container.

    Bash is off unless the task's role is in `bash_roles`. `sign_in` is required: a container
    never uses the host's own login.
    """

    def __init__(
        self,
        *,
        skills_folder: Path,
        sign_in: SignIn,
        bash_roles: frozenset[Role] = frozenset(),
        settings: ContainerAdapterSettings | None = None,
        environment: Mapping[str, str] | None = None,
    ) -> None:
        ineligible_roles = sorted(
            role for role in bash_roles if not get_role_policy(role).can_use_bash
        )
        if ineligible_roles:
            raise ValueError(f"{', '.join(ineligible_roles)} may never be given Bash")
        self._skills_folder = skills_folder
        self._sign_in = sign_in
        self._bash_roles = bash_roles
        settings = settings or ContainerAdapterSettings()
        self._settings = settings
        self._docker = DockerClient(
            executable=settings.docker_executable,
            environment=os.environ if environment is None else environment,
        )
        self._session_slots = threading.BoundedSemaphore(settings.max_sessions)

    def answer_task(self, task: Task, *, campaign_repo: Path, session_folder: Path) -> TaskResult:
        """Return the checked result; whatever goes wrong gives a failed result."""
        try:
            supported = self._get_supported_task(task, campaign_repo, session_folder)
        except (UnsupportedTask, UnreadableInput) as error:
            return build_unstarted_result(task, FailureKind.REFUSED, str(error))
        if not self._session_slots.acquire(blocking=False):
            reason = f"{self._settings.max_sessions} sessions already run"
            return build_unstarted_result(task, FailureKind.NOT_STARTED, reason)
        try:
            return self._answer_in_folder(task, supported, campaign_repo, session_folder)
        finally:
            self._session_slots.release()

    def _get_supported_task(
        self, task: Task, campaign_repo: Path, session_folder: Path
    ) -> _SupportedTask:
        model = get_model(task)
        if task.task_type in REFUSED_TASK_TYPES:
            raise UnsupportedTask(f"{task.task_type} is not answered by this adapter")
        if task.role is Role.HOLDOUT_REVIEWER:
            raise UnsupportedTask("the holdout reviewer runs in the evaluator trust zone, not here")
        if not task.limits.allowed_tools:
            raise UnsupportedTask("the task allows no tools; the no-tool adapter answers it")
        refused_tool = find_refused_tool(
            task.role, task.limits.allowed_tools, bash_roles=self._bash_roles
        )
        if refused_tool is not None:
            raise UnsupportedTask(refused_tool)
        is_proposing_files = get_role_policy(task.role).file_folder is not None
        if is_proposing_files and "Write" not in task.limits.allowed_tools:
            raise UnsupportedTask(f"{task.task_type} must write its files but is not allowed Write")
        if task.limits.max_wall_seconds > MAX_WALL_SECONDS:
            raise UnsupportedTask(f"a task gets at most {MAX_WALL_SECONDS} s")
        _assert_supported_audit(task)
        assert_folder_outside_repo(session_folder, campaign_repo)
        return _SupportedTask(model, read_skill(self._skills_folder, task.task_type))

    def _answer_in_folder(
        self, task: Task, supported: _SupportedTask, campaign_repo: Path, session_folder: Path
    ) -> TaskResult:
        version = self._docker.find_server_version()
        if version is None:
            return build_unstarted_result(task, FailureKind.NOT_STARTED, "Docker does not answer")
        if not is_supported_version(version):
            reason = f"Docker Engine reports version {version!r}; 28.0 or newer is required"
            return build_unstarted_result(task, FailureKind.NOT_STARTED, reason)
        try:
            self._docker.post_command(
                ["image", "inspect", "--format", "{{.Id}}", self._settings.image]
            )
            folder = create_session_folder(session_folder)
            folders = _save_task_folders(task, folder, campaign_repo)
        except FrozenCommitSetupError as error:
            return build_unstarted_result(task, FailureKind.NOT_STARTED, str(error))
        except UnreadableInput as error:
            return build_unstarted_result(task, FailureKind.REFUSED, str(error))
        except (DockerError, SessionFolderError, OSError) as error:
            return build_unstarted_result(task, FailureKind.NOT_STARTED, str(error))
        try:
            credential = self._sign_in.get_credential(task, model=supported.model)
        except SignInError as error:
            return build_unstarted_result(task, error.kind, str(error))
        try:
            return self._answer_with_credential(
                task, supported, folder=folder, folders=folders, credential=credential
            )
        finally:
            self._sign_in.revoke_credential(credential)

    def _answer_with_credential(
        self,
        task: Task,
        supported: _SupportedTask,
        *,
        folder: Path,
        folders: StagedFolders,
        credential: SessionCredential,
    ) -> TaskResult:
        try:
            assert_scannable_secrets(credential.secrets)
            campaign_paths = _read_campaign_paths(folders.campaign)
            prompt = build_container_prompt(
                task, skill=supported.skill, campaign_paths=campaign_paths
            )
            system_prompt_path = save_system_prompt(folders, prompt.system)
            request = self._build_request(
                task,
                supported.model,
                prompt=prompt,
                system_prompt_path=system_prompt_path,
                folders=folders,
                credential=credential,
            )
        except (ValueError, OSError) as error:
            return build_unstarted_result(task, FailureKind.NOT_STARTED, str(error))
        sweep_expired_objects(self._docker, owner=self._settings.owner)
        paths = SessionPaths(
            transcript=folder / TRANSCRIPT_NAME,
            egress=folder / EGRESS_NAME,
            workspace=folders.workspace,
            records=folders.records,
        )
        try:
            outcome = post_container_session(request, docker=self._docker, paths=paths)
        except ContainerNotStarted as error:
            return build_unstarted_result(task, FailureKind.NOT_STARTED, str(error))
        report = _to_session_report(outcome)
        if not outcome.is_worker_stopped:
            # It may still write, even the credential: nothing in the folder is read or vouched for.
            reason = f"the worker could not be confirmed stopped; do not read {folder}"
            failure = SessionFailure(ResultStatus.ERROR, FailureKind.SESSION_FAILED, reason)
            return build_failed_result(task, failure, report=report)
        try:
            _save_events(task, outcome, report, folders=folders, sign_in=credential.mode)
            task_result = _read_task_result(
                task,
                outcome,
                report,
                folders=folders,
                sign_in=credential.mode,
                model=supported.model,
            )
            save_raw_output(folder, task_result, report)
        except (ValueError, OSError) as error:
            # Whatever the worker left, the scan below must still run before the result leaves.
            reason = f"the session ran but its output could not be read or saved: {error}"
            failure = SessionFailure(ResultStatus.ERROR, FailureKind.SESSION_FAILED, reason)
            task_result = build_failed_result(task, failure, report=report)
        scanned_paths = _build_scanned_paths(folder)
        patterns = build_secret_patterns(credential.secrets)
        if not has_secret(patterns, texts=[task_result.model_dump_json()], paths=scanned_paths):
            return task_result
        return _remove_leaked_output(task, task_result, scanned_paths)

    def _build_request(
        self,
        task: Task,
        model: str,
        *,
        prompt: Prompt,
        system_prompt_path: str,
        folders: StagedFolders,
        credential: SessionCredential,
    ) -> ContainerRequest:
        egress = build_egress_plan(_build_allowed_hosts(task, credential), credential.variables)
        attempt = secrets.token_hex(4)
        base_name = f"arf-{task.task_id}-{attempt}"
        cleanup_deadline_seconds = task.limits.max_wall_seconds + LABEL_GRACE_SECONDS
        deadline = calculate_deadline_label(cleanup_deadline_seconds)
        labels = {
            "owner": self._settings.owner,
            "campaign": task.campaign_id,
            "task": task.task_id,
            "attempt": attempt,
            "deadline": deadline,
        }
        user = (os.getuid(), os.getgid())
        network_name = f"{base_name}-net"
        worker = ContainerSpec(
            image=self._settings.image,
            name=f"{base_name}-worker",
            labels={**labels, "role": "worker"},
            user=user,
            network=network_name,
            command=_build_claude_command(task, model, system_prompt_path),
            mounts=_build_mounts(folders),
            variables={"HOME": HOME_FOLDER, **FIXED_VARIABLES, **egress.worker_variables},
            passed_variables=tuple(
                name for name in credential.variables if name not in egress.worker_variables
            ),
            working_folder="/workspace",
            limits=self._settings.worker_limits,
        )
        proxy = ContainerSpec(
            image=self._settings.image,
            name=f"{base_name}-proxy",
            labels={**labels, "role": "proxy"},
            user=user,
            network=network_name,
            network_alias=PROXY_ALIAS,
            extra_hosts=("host.docker.internal:host-gateway",) if egress.needs_host_alias else (),
            command=(
                "python3",
                "-I",
                "/opt/arf/egress_proxy.py",
                "--listen-port",
                str(PROXY_PORT),
                "--deadline-seconds",
                str(cleanup_deadline_seconds),
                *egress.proxy_arguments,
            ),
            limits=ContainerLimits(memory_bytes=256 * 2**20, cpus=0.5, pids=64),
        )
        return ContainerRequest(
            worker=worker,
            proxy=proxy,
            network_name=network_name,
            network_labels={**labels, "role": "network"},
            user_message=prompt.user.encode("utf-8"),
            deadline_seconds=task.limits.max_wall_seconds,
            passed_values=credential.variables,
        )


def _build_allowed_hosts(task: Task, credential: SessionCredential) -> frozenset[str]:
    tools = task.limits.allowed_tools
    if WEB_FETCH_TOOL not in tools or BASH_TOOL in tools:
        return credential.allowed_hosts
    return credential.allowed_hosts | NETWORK_HOSTS[get_role_policy(task.role).network]


def _assert_supported_audit(task: Task) -> None:
    if not isinstance(task.input, AuditInput):
        return
    if AuditCheck.RERUN_NUMBERS in task.input.checks:
        raise UnsupportedTask("rerun_numbers needs scores from the job runner, which has none yet")
    if AuditCheck.CITATIONS in task.input.checks and BASH_TOOL in task.limits.allowed_tools:
        raise UnsupportedTask(
            "citations need WebFetch, which a Bash audit never gets; audit them apart"
        )


def _save_task_folders(task: Task, folder: Path, campaign_repo: Path) -> StagedFolders:
    frozen_commit = task.input.frozen_commit if isinstance(task.input, AuditInput) else None
    return save_staged_folders(
        folder,
        campaign_repo=campaign_repo,
        input_files=task.input_files,
        frozen_commit=frozen_commit,
    )


def _read_campaign_paths(campaign: Path) -> list[str]:
    campaign_files = [
        path for path in campaign.rglob("*") if not path.is_symlink() and path.is_file()
    ]
    return sorted(str(path.relative_to(campaign)) for path in campaign_files)


def _build_mounts(folders: StagedFolders) -> tuple[Mount, ...]:
    return (
        Mount(folders.campaign, "/campaign", is_read_only=True),
        Mount(folders.kit, "/kit", is_read_only=True),
        Mount(folders.managed, "/etc/claude-code", is_read_only=True),
        Mount(folders.workspace, "/workspace", is_read_only=False),
        Mount(folders.records, "/records", is_read_only=False),
    )


def _build_claude_command(task: Task, model: str, system_prompt_path: str) -> tuple[str, ...]:
    """Process 1 is `timeout`, never a shell, so Bash cannot reach Claude Code's `/proc` files."""
    tools = ",".join(task.limits.allowed_tools)
    assert task.routing.effort is not None
    command = [
        "/opt/arf/bin/timeout",
        "-k",
        "5",
        str(task.limits.max_wall_seconds + CONTAINER_GRACE_SECONDS),
        "/opt/arf/bin/claude",
        "--print",
        "--setting-sources",
        "",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--no-session-persistence",
        "--permission-mode",
        "dontAsk",
        "--tools",
        tools,
        "--allowedTools",
        tools,
        "--output-format",
        "stream-json",
        "--verbose",
        "--model",
        model,
        "--effort",
        task.routing.effort.value,
        "--max-budget-usd",
        str(task.limits.max_cost_usd),
        "--system-prompt-file",
        system_prompt_path,
        "--json-schema",
        json.dumps(build_output_schema(task.task_type, has_evidence=True)),
    ]
    if task.limits.max_turns is not None:
        command += ["--max-turns", str(task.limits.max_turns)]
    return tuple(command)


class _Answer(NamedTuple):
    output: Any
    evidence: Sequence[Any]


def _to_session_report(outcome: ContainerOutcome) -> SessionReport:
    """Built from the attached stream held in memory, never from the session folder."""
    return to_report(
        outcome.transcript_lines,
        was_timed_out=outcome.stop_reason is StopReason.DEADLINE,
        exit_code=outcome.exit_code,
        stderr=outcome.stderr,
    )


def _save_events(
    task: Task,
    outcome: ContainerOutcome,
    report: SessionReport,
    *,
    folders: StagedFolders,
    sign_in: SignInMode,
) -> None:
    recorded_uses = read_recorded_uses(folders.records)
    tool_events = build_tool_call_events(
        task, outcome.transcript_lines, recorded_uses, sign_in=sign_in
    )
    events: list[SessionEvent] = [*tool_events, build_llm_call_event(task, report, sign_in=sign_in)]
    event_lines = "".join(f"{event.model_dump_json()}\n" for event in events)
    save_new_file(folders.workspace.parent, EVENTS_NAME, event_lines.encode("utf-8"))


def _read_task_result(
    task: Task,
    outcome: ContainerOutcome,
    report: SessionReport,
    *,
    folders: StagedFolders,
    sign_in: SignInMode,
    model: str,
) -> TaskResult:
    """Return the failed result the session earned, else the answer with its workspace files."""
    failure = _find_container_failure(outcome, report) or find_session_failure(task, report)
    failure = failure or find_model_swap(report, sign_in=sign_in, model=model)
    if failure is not None:
        return build_failed_result(task, failure, report=report)
    answer = _find_answer(report)
    if answer is None:
        reason = "the structured answer is not an object of output and evidence"
        failure = SessionFailure(ResultStatus.SCHEMA_MISMATCH, FailureKind.WRONG_SHAPE, reason)
        return build_failed_result(task, failure, report=report)
    try:
        answered_files = _read_proposed_files(task, folders.workspace)
    except (UnsafeWorkspace, OSError) as error:
        failure = SessionFailure(ResultStatus.ERROR, FailureKind.UNSAFE_OUTPUT, str(error))
        return build_failed_result(task, failure, report=report)
    files = [file._asdict() for file in answered_files]
    return build_session_result(
        task, report, output=answer.output, evidence=answer.evidence, files=files
    )


def _read_proposed_files(task: Task, workspace: Path) -> list[CollectedFile]:
    """Raise UnsafeWorkspace for a bad entry or a file outside the role's folder."""
    folder = get_role_policy(task.role).file_folder
    if folder is None:
        return []
    workspace_files = read_workspace_files(workspace)
    outside_path = find_file_outside_folder(folder, [file.repo_path for file in workspace_files])
    if outside_path is not None:
        raise UnsafeWorkspace(
            f"{task.role} may propose files only in {folder}/, not {outside_path}"
        )
    return workspace_files


def _find_container_failure(
    outcome: ContainerOutcome, report: SessionReport
) -> SessionFailure | None:
    if outcome.stop_reason is StopReason.OUTPUT_LIMIT:
        reason = "the worker wrote more than its output limits allow"
        return SessionFailure(ResultStatus.ERROR, FailureKind.LIMIT_REACHED, reason)
    if outcome.stop_reason is StopReason.MEMORY:
        reason = "the worker was killed for using more memory than its limit"
        return SessionFailure(ResultStatus.ERROR, FailureKind.LIMIT_REACHED, reason)
    return None


def _find_answer(report: SessionReport) -> _Answer | None:
    structured = report.final.structured_output if report.final is not None else None
    if not isinstance(structured, dict):
        return None
    fields = cast(dict[str, Any], structured)
    evidence = fields.get("evidence")
    if set(fields) != {"output", "evidence"} or not isinstance(evidence, list):
        return None
    return _Answer(fields["output"], cast(list[Any], evidence))


def _build_scanned_paths(folder: Path) -> list[Path]:
    return [
        folder / TRANSCRIPT_NAME,
        folder / EVENTS_NAME,
        folder / EGRESS_NAME,
        folder / RAW_OUTPUT_NAME,
        folder / "workspace",
        folder / "records",
    ]


def _remove_leaked_output(
    task: Task, task_result: TaskResult, scanned_paths: Sequence[Path]
) -> TaskResult:
    """Remove what the session wrote and return the failed result, keeping the session's cost."""
    kept = [path.name for path in scanned_paths if not _remove_path(path)]
    reason = "the session's output held its credential; what it wrote was deleted or redacted"
    if kept:
        reason = f"the session's output held its credential; could not delete {', '.join(kept)}"
    failure = SessionFailure(ResultStatus.ERROR, FailureKind.UNSAFE_OUTPUT, reason)
    failed = build_failed_result(task, failure, report=None)
    return failed.model_copy(update={"cost": task_result.cost})


def _remove_path(path: Path) -> bool:
    """Return whether no secret is left: folders are removed, files overwritten with REDACTED."""
    if path.is_dir() and not path.is_symlink():
        _unlock_folders(path)
        shutil.rmtree(path, ignore_errors=True)
    elif path.exists(follow_symlinks=False):
        path.write_text(REDACTED)
        return True
    return not path.exists(follow_symlinks=False)


def _unlock_folders(root: Path) -> None:
    """Open each folder before the walk lists it; links are never followed or changed."""
    with contextlib.suppress(OSError):
        os.chmod(root, 0o700)
    for folder, names, _ in os.walk(root):
        for name in names:
            _unlock_folder(os.path.join(folder, name))


def _unlock_folder(path: str) -> None:
    if os.path.islink(path):
        return
    with contextlib.suppress(OSError):
        os.chmod(path, 0o700)
