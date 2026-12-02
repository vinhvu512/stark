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
from arf.workers.harness.claude_code.session_setup import FIXED_VARIABLES
from arf.workers.harness.claude_code.sign_in import SessionCredential

# Everything else stays out: an API key would be billed instead of the Max login, and variables of
# a Claude Code session this process runs in would leak into the new one.
PASSED_VARIABLES = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "TMPDIR")
HOST_LOGIN_VARIABLES = ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN")
SECONDS_TO_CLOSE = 5


class SessionRequest(NamedTuple):
    prompt: Prompt
    output_schema: dict[str, Any]
    model: str
    effort: Effort
    limits: Limits


class SessionNotStarted(Exception):
    """Nothing was spent: there was no session."""


class SessionOutcome(NamedTuple):
    report: SessionReport
    transcript_lines: list[str]


def post_session(
    request: SessionRequest, *, executable: str, environment: Mapping[str, str]
) -> SessionOutcome:
    """Hold one session in an empty folder; raise SessionNotStarted when there was none."""
    with _save_empty_folder() as folder_name:
        process = _post_prompt(
            request, folder=Path(folder_name), executable=executable, environment=environment
        )
        return _read_outcome(process, request)


def _save_empty_folder() -> tempfile.TemporaryDirectory[str]:
    try:
        return tempfile.TemporaryDirectory(prefix="arf-session-", ignore_cleanup_errors=True)
    except OSError as error:
        raise SessionNotStarted(str(error)) from error


def _post_prompt(
    request: SessionRequest, *, folder: Path, executable: str, environment: Mapping[str, str]
) -> subprocess.Popen[bytes]:
    system_prompt_path = folder / "system-prompt.md"
    try:
        system_prompt_path.write_text(request.prompt.system, encoding="utf-8")
        return subprocess.Popen(
            build_command(request, executable=executable, system_prompt_path=system_prompt_path),
            cwd=folder,
            env=dict(environment),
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


def build_environment(
    environment: Mapping[str, str], credential: SessionCredential | None
) -> dict[str, str]:
    """Without a credential the session uses the host's own Claude Code login."""
    if credential is None:
        names = PASSED_VARIABLES + HOST_LOGIN_VARIABLES
        return {
            **{name: environment[name] for name in names if name in environment},
            **FIXED_VARIABLES,
        }
    passed = {name: environment[name] for name in PASSED_VARIABLES if name in environment}
    return {**passed, **credential.variables, **FIXED_VARIABLES}


def _read_outcome(process: subprocess.Popen[bytes], request: SessionRequest) -> SessionOutcome:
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
    # `splitlines` would also cut inside JSON text that holds U+2028 or U+0085.
    lines = stdout.decode("utf-8", errors="replace").split("\n")
    report = to_report(
        lines,
        was_timed_out=was_timed_out,
        exit_code=process.wait(),
        stderr=stderr.decode("utf-8", errors="replace"),
    )
    return SessionOutcome(report=report, transcript_lines=lines)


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
