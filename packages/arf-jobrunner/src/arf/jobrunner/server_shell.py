"""Commands on the GPU machine, over SSH or on this machine, with a fixed environment."""

import shlex
import subprocess
from collections.abc import Mapping, Sequence
from typing import NamedTuple

from arf.schemas.job_runner import JobRunnerError, ServerUnreachableError

# Docker's own settings, and the agent socket so `ssh` can sign in; nothing else from this host.
PASSED_VARIABLES = (
    "PATH",
    "HOME",
    "USER",
    "TMPDIR",
    "SSH_AUTH_SOCK",
    "XDG_RUNTIME_DIR",
    "DOCKER_HOST",
    "DOCKER_CONTEXT",
    "DOCKER_CONFIG",
    "DOCKER_CERT_PATH",
    "DOCKER_TLS_VERIFY",
)
# The account on the far side is shared, so nothing of this host is forwarded to it. ssh's own
# warnings are silenced because stderr ends up in job logs.
SSH_OPTIONS = (
    "-a",
    "-x",
    "-T",
    "-o",
    "BatchMode=yes",
    "-o",
    "ConnectTimeout=10",
    "-o",
    "ForwardAgent=no",
    "-o",
    "ClearAllForwardings=yes",
    "-o",
    "PermitLocalCommand=no",
    "-o",
    "RequestTTY=no",
    "-o",
    "LogLevel=ERROR",
)
SSH_FAILURE_EXIT_CODE = 255
# Docker before 29 and from 29 on word these differently; both are kept.
DAEMON_DOWN_TEXTS = (
    "cannot connect to the docker daemon",
    "is the docker daemon running",
    "error during connect",
    "to connect to the docker api",
)
MISSING_CONTAINER_TEXTS = ("no such container", "no such object")
MAX_REASON_LENGTH = 300
HELP_HINT_PREFIX = "Run '"
COMMAND_TIMEOUT_SECONDS = 60


class CommandOutput(NamedTuple):
    stdout: bytes
    stderr: str


class ServerCommandError(JobRunnerError):
    """The machine answered and the command failed; `reason` is one short line of its stderr."""

    def __init__(self, program: str, exit_code: int, reason: str) -> None:
        super().__init__(f"{program} exited with {exit_code}: {reason}")
        self.exit_code = exit_code
        self.reason = reason


class ServerShell:
    def __init__(self, *, ssh_host: str | None, environment: Mapping[str, str]) -> None:
        self.ssh_host = ssh_host
        self.environment = {
            name: environment[name] for name in PASSED_VARIABLES if name in environment
        }

    def build_argv(self, argv: Sequence[str]) -> list[str]:
        """The command line that runs `argv` on the machine."""
        if self.ssh_host is None:
            return list(argv)
        return ["ssh", *SSH_OPTIONS, self.ssh_host, "--", shlex.join(argv)]

    def post_command(
        self,
        argv: Sequence[str],
        *,
        stdin: bytes | None = None,
        timeout: float = COMMAND_TIMEOUT_SECONDS,
    ) -> CommandOutput:
        """Run `argv`; raise ServerUnreachableError when no answer came, else ServerCommandError."""
        program = argv[0].rsplit("/", 1)[-1]
        try:
            completed = subprocess.run(
                self.build_argv(argv),
                env=self.environment,
                input=stdin if stdin is not None else b"",
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ServerUnreachableError(f"{program}: {type(error).__name__}") from None
        stderr = completed.stderr.decode("utf-8", errors="replace")
        if completed.returncode == 0:
            return CommandOutput(completed.stdout, stderr)
        reason = to_short_reason(stderr)
        if self.is_unanswered(completed.returncode, stderr):
            raise ServerUnreachableError(f"{program}: {reason}")
        raise ServerCommandError(program, completed.returncode, reason)

    def is_unanswered(self, exit_code: int, stderr: str) -> bool:
        """Whether the failure came from the way to the machine, not from the command."""
        if self.ssh_host is not None and exit_code == SSH_FAILURE_EXIT_CODE:
            return True
        lowered = stderr.lower()
        return any(text in lowered for text in DAEMON_DOWN_TEXTS)


def is_missing_container(error: ServerCommandError) -> bool:
    """Whether Docker answered that the container does not exist."""
    lowered = error.reason.lower()
    return any(text in lowered for text in MISSING_CONTAINER_TEXTS)


def to_short_reason(stderr: str) -> str:
    """The last line of `stderr` that is not Docker's help hint, printable and cut short."""
    lines = [
        line.strip()
        for line in stderr.splitlines()
        if line.strip() and not line.strip().startswith(HELP_HINT_PREFIX)
    ]
    last_line = lines[-1] if lines else "no error text"
    printable = "".join(character if character.isprintable() else " " for character in last_line)
    return printable[:MAX_REASON_LENGTH]
