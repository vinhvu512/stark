from pathlib import Path
from typing import Any

import pytest

from arf.workers.sandbox.container import ContainerSpec, Mount, build_create_command

DOCKER = "docker"
IMAGE = "arf-worker:test"
GIB = 2**30


def build_spec(**edits: Any) -> ContainerSpec:
    defaults: dict[str, Any] = {
        "image": IMAGE,
        "name": "arf-worker-1",
        "labels": {"task_id": "task-1"},
        "user": (501, 20),
        "network": "arf-net-1",
        "command": ("python3", "-m", "worker", "--once"),
    }
    return ContainerSpec(**{**defaults, **edits})


def find_option_values(command: list[str], option: str) -> list[str]:
    return [command[index + 1] for index, token in enumerate(command[:-1]) if token == option]


def test_refuses_a_root_user():
    with pytest.raises(ValueError, match="never runs as root"):
        build_create_command(build_spec(user=(0, 0)), docker=DOCKER)


def test_refuses_a_container_without_a_command():
    with pytest.raises(ValueError, match="needs a command"):
        build_create_command(build_spec(command=()), docker=DOCKER)


@pytest.mark.parametrize("character", [",", '"', "\n", "\r"])
def test_refuses_a_mount_source_docker_would_misread(tmp_path: Path, character: str):
    source = tmp_path / f"campaign{character}part"
    spec = build_spec(mounts=(Mount(source, "/campaign", True),))
    with pytest.raises(ValueError, match="cannot hold a comma, quote or newline"):
        build_create_command(spec, docker=DOCKER)


def test_refuses_a_variable_set_both_by_name_and_by_value():
    spec = build_spec(
        variables={"ANTHROPIC_BASE_URL": "http://egress:8080"},
        passed_variables=("ANTHROPIC_BASE_URL",),
    )
    with pytest.raises(ValueError, match="ANTHROPIC_BASE_URL"):
        build_create_command(spec, docker=DOCKER)


def test_create_command_pulls_nothing_and_isolates_the_filesystem_and_privileges():
    command = build_create_command(build_spec(), docker=DOCKER)
    assert command[:2] == [DOCKER, "create"]
    assert find_option_values(command, "--pull") == ["never"]
    assert "--read-only" in command
    assert find_option_values(command, "--cap-drop") == ["ALL"]
    assert find_option_values(command, "--security-opt") == ["no-new-privileges"]
    assert find_option_values(command, "--ulimit") == ["core=0"]
    assert find_option_values(command, "--user") == ["501:20"]


def test_create_command_limits_pids_memory_and_cpus():
    command = build_create_command(build_spec(), docker=DOCKER)
    assert find_option_values(command, "--pids-limit") == ["256"]
    assert find_option_values(command, "--memory") == [str(4 * GIB)]
    assert find_option_values(command, "--memory-swap") == [str(4 * GIB)]
    assert find_option_values(command, "--cpus") == ["2.0"]


def test_create_command_mounts_owned_writable_home_and_tmp_as_tmpfs():
    command = build_create_command(build_spec(), docker=DOCKER)
    assert find_option_values(command, "--tmpfs") == [
        "/home/worker:rw,nosuid,nodev,size=268435456,uid=501,gid=20,mode=700",
        "/tmp:rw,nosuid,nodev,size=536870912,mode=1777",
    ]


def test_create_command_keeps_logs_out_of_docker_and_never_adds_init_or_rm():
    command = build_create_command(build_spec(), docker=DOCKER)
    assert find_option_values(command, "--log-driver") == ["none"]
    assert "--init" not in command
    assert "--rm" not in command


def test_create_command_overrides_a_daemon_that_adds_init_or_another_runtime():
    command = build_create_command(build_spec(), docker=DOCKER)
    assert "--init=false" in command
    assert find_option_values(command, "--runtime") == ["runc"]


def test_create_command_names_the_container_and_its_network():
    command = build_create_command(build_spec(), docker=DOCKER)
    assert find_option_values(command, "--name") == ["arf-worker-1"]
    assert find_option_values(command, "--network") == ["arf-net-1"]
    assert "--label=arf.task_id=task-1" in command


def test_create_command_ends_with_entrypoint_then_image_then_arguments():
    command = build_create_command(build_spec(), docker=DOCKER)
    assert find_option_values(command, "--workdir") == ["/"]
    assert command[-6:] == ["--entrypoint", "python3", IMAGE, "-m", "worker", "--once"]


def test_passed_variable_is_named_on_the_command_line_without_its_value():
    spec = build_spec(passed_variables=("CLAUDE_CODE_OAUTH_TOKEN",))
    command = build_create_command(spec, docker=DOCKER)
    assert "--env=CLAUDE_CODE_OAUTH_TOKEN" in command
    assert not any(token.startswith("--env=CLAUDE_CODE_OAUTH_TOKEN=") for token in command)


def test_variable_given_by_value_is_written_as_name_equals_value():
    command = build_create_command(build_spec(variables={"MODE": "fast"}), docker=DOCKER)
    assert "--env=MODE=fast" in command


def test_read_only_mount_ends_with_readonly_and_writable_mount_does_not(tmp_path: Path):
    campaign, workspace = tmp_path / "campaign", tmp_path / "workspace"
    spec = build_spec(
        mounts=(Mount(campaign, "/campaign", True), Mount(workspace, "/workspace", False))
    )
    command = build_create_command(spec, docker=DOCKER)
    assert f"--mount=type=bind,source={campaign},target=/campaign,readonly" in command
    assert f"--mount=type=bind,source={workspace},target=/workspace" in command
