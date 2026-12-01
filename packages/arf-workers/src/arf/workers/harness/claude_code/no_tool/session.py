"""One Claude Code session with tools off: starts it, waits for it, reads what it reported."""

import contextlib
import json
import os
import signal
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple

from arf.schemas.tasks.task import Effort, Limits
from arf.workers.harness.claude_code.events import SessionReport, to_report
from arf.workers.harness.claude_code.no_tool.prompt import Prompt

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


class SessionRequest(NamedTuple):
    prompt: Prompt
    output_schema: dict[str, Any]
    model: str
    effort: Effort
    limits: Limits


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
