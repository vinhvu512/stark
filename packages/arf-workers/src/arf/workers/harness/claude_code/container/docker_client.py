"""The Docker command line, called with a fixed environment and a timeout on every call."""

import subprocess
import time
from collections.abc import Mapping, Sequence
from typing import NamedTuple

# Docker's own settings; anything else on the host, credentials above all, stays out of it.
DOCKER_VARIABLES = (
    "PATH",
    "HOME",
    "USER",
    "TMPDIR",
    "XDG_RUNTIME_DIR",
    "DOCKER_HOST",
    "DOCKER_CONTEXT",
    "DOCKER_CONFIG",
    "DOCKER_CERT_PATH",
    "DOCKER_TLS_VERIFY",
)
COMMAND_TIMEOUT_SECONDS = 60
MAX_ERROR_LENGTH = 300


class DockerError(Exception):
    """A Docker command failed or did not answer in time."""


class DockerCall(NamedTuple):
    exit_code: int
    stdout: str
    stderr: str


class DockerClient:
    def __init__(self, *, executable: str, environment: Mapping[str, str]) -> None:
        self.executable = executable
        self.environment = {
            name: environment[name] for name in DOCKER_VARIABLES if name in environment
        }

    def post_command(
        self,
        arguments: Sequence[str],
        *,
        passed_values: Mapping[str, str] | None = None,
        timeout: float = COMMAND_TIMEOUT_SECONDS,
    ) -> DockerCall:
        """Run `docker <arguments>`; raise DockerError when it cannot be run or fails.

        `passed_values` are added to Docker's environment for `--env NAME` options alone.
        """
        environment = {**self.environment, **(passed_values or {})}
        try:
            completed = subprocess.run(
                [self.executable, *arguments],
                env=environment,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired, ValueError) as error:
            raise DockerError(f"docker {arguments[0]}: {type(error).__name__}") from None
        call = DockerCall(
            completed.returncode,
            completed.stdout.decode("utf-8", errors="replace"),
            completed.stderr.decode("utf-8", errors="replace"),
        )
        if call.exit_code != 0:
            raise DockerError(f"docker {arguments[0]}: {to_short_text(call.stderr)}")
        return call

    def is_available(self) -> bool:
        try:
            self.post_command(["version", "--format", "{{.Server.Version}}"], timeout=15)
        except DockerError:
            return False
        return True


def to_short_text(text: str) -> str:
    printable = "".join(char if char.isprintable() else " " for char in text)
    return " ".join(printable.split())[:MAX_ERROR_LENGTH] or "no message"


def calculate_deadline_label(seconds_from_now: float) -> str:
    """Labels hold whole epoch seconds, so any later start can tell an object has expired."""
    return str(int(time.time() + seconds_from_now))
