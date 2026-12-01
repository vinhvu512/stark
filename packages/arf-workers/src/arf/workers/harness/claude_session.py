"""One Claude Code session with tools off: starts it, waits for it, reads what it reported."""

import contextlib
import json
import os
import signal
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    ValidatorFunctionWrapHandler,
    WrapValidator,
)

from arf.schemas.base import MAX_COUNT, MAX_NUMBER, NonEmptyText
from arf.schemas.tasks.task import Effort, Limits
from arf.workers.harness.prompt import Prompt

# Everything else stays out: an API key would be billed instead of the Max login, and variables of
# a Claude Code session this process runs in would leak into the new one.
PASSED_VARIABLES = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "LANG",
    "TMPDIR",
    "CLAUDE_CONFIG_DIR",
    "CLAUDE_CODE_OAUTH_TOKEN",
)
SECONDS_TO_CLOSE = 5
# Words in a user message that make Claude Code act, even when a file is what holds them.
FIXED_VARIABLES = {
    "CLAUDE_CODE_DISABLE_FILE_MENTIONS": "1",
    "CLAUDE_CODE_DISABLE_ULTRATHINK": "1",
}
# The model name of messages the CLI writes itself, such as an API error.
SYNTHETIC_MODEL = "<synthetic>"

type Tokens = Annotated[int, Field(ge=0, le=MAX_COUNT)]


def _to_valid_or_none(raw: Any, to_valid: ValidatorFunctionWrapHandler) -> Any:
    try:
        return to_valid(raw)
    except ValidationError:
        return None


# One odd field must not cost us the event around it.
type OrNone[FieldT] = Annotated[FieldT | None, WrapValidator(_to_valid_or_none)]


class SessionRequest(NamedTuple):
    prompt: Prompt
    output_schema: dict[str, Any]
    model: str
    effort: Effort
    limits: Limits


class SessionReport(NamedTuple):
    """What a session reported; `final` is None when it ended without a final event."""

    final: "FinalEvent | None"
    was_timed_out: bool
    exit_code: int
    stderr: str
    input_tokens: int
    output_tokens: int
    answering_model: str | None


class _Event(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, allow_inf_nan=False)


class _Usage(_Event):
    input_tokens: Tokens = 0
    cache_creation_input_tokens: Tokens | None = 0
    cache_read_input_tokens: Tokens | None = 0
    output_tokens: Tokens = 0

    def calculate_input_tokens(self) -> int:
        cached_tokens = (self.cache_creation_input_tokens, self.cache_read_input_tokens)
        return self.input_tokens + sum(tokens or 0 for tokens in cached_tokens)


class _Message(_Event):
    id: str
    model: NonEmptyText
    usage: OrNone[_Usage] = None


class _AssistantEvent(_Event):
    type: Literal["assistant"]
    message: _Message


class _ModelUsage(_Event):
    input_tokens: Tokens = Field(default=0, alias="inputTokens")
    cache_creation_tokens: Tokens = Field(default=0, alias="cacheCreationInputTokens")
    cache_read_tokens: Tokens = Field(default=0, alias="cacheReadInputTokens")
    output_tokens: Tokens = Field(default=0, alias="outputTokens")

    def calculate_input_tokens(self) -> int:
        return self.input_tokens + self.cache_creation_tokens + self.cache_read_tokens


class FinalEvent(_Event):
    """`is_error` decides: an unknown model ends with subtype "success" and `is_error` true."""

    type: Literal["result"]
    subtype: str
    is_error: bool
    answer_text: OrNone[str] = Field(default=None, alias="result")
    errors: OrNone[tuple[str, ...]] = None
    structured_output: Any = None
    total_cost_usd: OrNone[Annotated[float, Field(ge=0, le=MAX_NUMBER)]] = None
    model_usage: OrNone[dict[str, _ModelUsage]] = Field(default=None, alias="modelUsage")


EVENT_ADAPTER: TypeAdapter[_AssistantEvent | FinalEvent] = TypeAdapter(
    Annotated[_AssistantEvent | FinalEvent, Field(discriminator="type")]
)


class SessionNotStarted(Exception):
    """Nothing was spent: there was no session."""


def post_session(request: SessionRequest, *, executable: str) -> SessionReport:
    """Hold one session in an empty folder; raise SessionNotStarted when there was none."""
    with _save_empty_folder() as folder_name:
        process = _post_prompt(request, folder=Path(folder_name), executable=executable)
        return _read_report(process, request)


def _save_empty_folder() -> tempfile.TemporaryDirectory[str]:
    try:
        return tempfile.TemporaryDirectory(prefix="arf-session-", ignore_cleanup_errors=True)
    except OSError as error:
        raise SessionNotStarted(str(error)) from error


def _post_prompt(
    request: SessionRequest, *, folder: Path, executable: str
) -> subprocess.Popen[bytes]:
    system_prompt_path = folder / "system-prompt.md"
    try:
        system_prompt_path.write_text(request.prompt.system, encoding="utf-8")
        return subprocess.Popen(
            build_command(request, executable=executable, system_prompt_path=system_prompt_path),
            cwd=folder,
            env=build_environment(os.environ),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
    except (OSError, ValueError) as error:
        raise SessionNotStarted(str(error)) from error


def build_command(
    request: SessionRequest, *, executable: str, system_prompt_path: Path
) -> list[str]:
    """Return the command line; `--bare` is not used because it never reads the Max login."""
    command = [
        executable,
        "--print",
        "--safe-mode",
        "--tools",
        "",
        "--strict-mcp-config",
        "--setting-sources",
        "",
        "--disable-slash-commands",
        "--no-session-persistence",
        "--output-format",
        "stream-json",
        "--verbose",
        "--model",
        request.model,
        "--effort",
        request.effort.value,
        "--max-budget-usd",
        str(request.limits.max_cost_usd),
        "--system-prompt-file",
        str(system_prompt_path),
        "--json-schema",
        json.dumps(request.output_schema),
    ]
    if request.limits.max_turns is not None:
        command += ["--max-turns", str(request.limits.max_turns)]
    return command


def build_environment(environment: Mapping[str, str]) -> dict[str, str]:
    passed = {name: environment[name] for name in PASSED_VARIABLES if name in environment}
    return {**passed, **FIXED_VARIABLES}


def _read_report(process: subprocess.Popen[bytes], request: SessionRequest) -> SessionReport:
    was_timed_out = False
    try:
        stdout, stderr = process.communicate(
            request.prompt.user.encode("utf-8"), timeout=request.limits.max_wall_seconds
        )
    except subprocess.TimeoutExpired:
        was_timed_out = True
        _kill_group(process)
        stdout, stderr = _read_remaining(process)
    except OSError as error:
        stdout, stderr = b"", str(error).encode("utf-8", errors="replace")
    finally:
        _kill_group(process)
    return to_report(
        # `splitlines` would also cut inside JSON text that holds U+2028 or U+0085.
        stdout.decode("utf-8", errors="replace").split("\n"),
        was_timed_out=was_timed_out,
        exit_code=process.wait(),
        stderr=stderr.decode("utf-8", errors="replace"),
    )


def _read_remaining(process: subprocess.Popen[bytes]) -> tuple[bytes, bytes]:
    try:
        return process.communicate(timeout=SECONDS_TO_CLOSE)
    except subprocess.TimeoutExpired as error:
        # A process that left the group still holds the pipes.
        return error.output or b"", error.stderr or b""


def _kill_group(process: subprocess.Popen[bytes]) -> None:
    """Children of the session outlive it unless the whole group is killed."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)


def to_report(
    lines: Sequence[str], *, was_timed_out: bool, exit_code: int, stderr: str
) -> SessionReport:
    """Read the event stream; unknown events and broken lines are skipped."""
    final: FinalEvent | None = None
    messages: dict[str, _Message] = {}
    for line in lines:
        match _find_event(line):
            case FinalEvent() as event:
                final = event
            case _AssistantEvent(message=message) if message.model != SYNTHETIC_MODEL:
                # One message arrives as several events with growing usage.
                messages[message.id] = message
            case _:
                continue
    input_tokens, output_tokens = _calculate_tokens(final, list(messages.values()))
    return SessionReport(
        final=final,
        was_timed_out=was_timed_out,
        exit_code=exit_code,
        stderr=stderr,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        answering_model=next((message.model for message in reversed(messages.values())), None),
    )


def _find_event(line: str) -> _AssistantEvent | FinalEvent | None:
    try:
        return EVENT_ADAPTER.validate_python(json.loads(line))
    except (ValueError, RecursionError):
        return None


def _calculate_tokens(final: FinalEvent | None, messages: Sequence[_Message]) -> tuple[int, int]:
    if final is not None and final.model_usage:
        usages: Sequence[_ModelUsage | _Usage] = list(final.model_usage.values())
    else:
        usages = [message.usage for message in messages if message.usage is not None]
    return (
        sum(usage.calculate_input_tokens() for usage in usages),
        sum(usage.output_tokens for usage in usages),
    )
