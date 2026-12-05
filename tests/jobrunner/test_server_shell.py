import os
import sys

import pytest

from arf.jobrunner.server_shell import (
    ServerCommandError,
    ServerShell,
    is_missing_container,
    to_short_reason,
)
from arf.schemas.job_runner import ServerUnreachableError

LOCAL = ServerShell(ssh_host=None, environment=os.environ)


def test_local_command_gets_its_stdin_and_returns_stdout() -> None:
    script = "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read()[::-1])"
    output = LOCAL.post_command([sys.executable, "-c", script], stdin=b"abc")
    assert output.stdout == b"cba"


def test_failing_command_raises_with_its_exit_code_and_last_line() -> None:
    script = "import sys; sys.stderr.write('first\\nlast line\\n'); sys.exit(4)"
    with pytest.raises(ServerCommandError) as raised:
        LOCAL.post_command([sys.executable, "-c", script])
    assert raised.value.exit_code == 4
    assert raised.value.reason == "last line"


def test_slow_command_counts_as_unreachable() -> None:
    with pytest.raises(ServerUnreachableError):
        LOCAL.post_command([sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.5)


def test_missing_program_counts_as_unreachable() -> None:
    with pytest.raises(ServerUnreachableError):
        LOCAL.post_command(["/nonexistent/docker", "ps"])


@pytest.mark.parametrize(
    "stderr",
    [
        "Cannot connect to the Docker daemon at unix:///x. Is the docker daemon running?",
        "failed to connect to the docker API at unix:///nonexistent; check if the path is correct"
        " and if the daemon is running: dial unix /nonexistent: connect: no such file or directory",
        "permission denied while trying to connect to the docker API at unix:///var/run/docker.sock",
    ],
)
def test_no_answer_from_docker_counts_as_unreachable(stderr: str) -> None:
    script = f"import sys; sys.stderr.write({stderr!r}); sys.exit(1)"
    with pytest.raises(ServerUnreachableError):
        LOCAL.post_command([sys.executable, "-c", script])


def test_ssh_argv_turns_off_forwarding_and_quotes_the_command() -> None:
    shell = ServerShell(ssh_host="aivnserver", environment={})
    argv = shell.build_argv(["/usr/bin/docker", "inspect", "a b", "$HOME"])
    assert argv[:1] == ["ssh"]
    for option in ("-a", "-x", "-T", "BatchMode=yes", "ForwardAgent=no", "ClearAllForwardings=yes"):
        assert option in argv
    assert argv[-3:] == ["aivnserver", "--", "/usr/bin/docker inspect 'a b' '$HOME'"]


def test_ssh_exit_255_counts_as_unreachable_only_over_ssh() -> None:
    assert ServerShell(ssh_host="aivnserver", environment={}).is_unanswered(255, "")
    assert not LOCAL.is_unanswered(255, "")


def test_environment_keeps_only_passed_variables() -> None:
    shell = ServerShell(ssh_host=None, environment={"PATH": "/bin", "ARF_SECRET": "x"})
    assert shell.environment == {"PATH": "/bin"}


@pytest.mark.parametrize(
    "stderr",
    [
        "Error response from daemon: No such container: arf-job-x",
        "Error: No such object: arf-job-x",
        "Error response from daemon: cannot kill container: arf-job-x:"
        " No such container: arf-job-x",
    ],
)
def test_missing_container_is_recognised(stderr: str) -> None:
    assert is_missing_container(ServerCommandError("docker", 1, to_short_reason(stderr)))


def test_other_failures_are_not_a_missing_container() -> None:
    assert not is_missing_container(ServerCommandError("docker", 1, "permission denied"))


def test_short_reason_strips_control_characters_and_cuts_length() -> None:
    reason = to_short_reason("\x1b[31m" + "x" * 400 + "\n")
    assert len(reason) == 300
    assert "\x1b" not in reason
    assert to_short_reason("") == "no error text"


def test_short_reason_skips_dockers_help_hint() -> None:
    stderr = "docker: Error response from daemon: bad mount\n\nRun 'docker run --help' for more\n"
    assert to_short_reason(stderr) == "docker: Error response from daemon: bad mount"
