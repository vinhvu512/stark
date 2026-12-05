from typing import Any

import pytest
from pydantic import ValidationError

from arf.jobrunner.settings import JobRunnerSettings


def to_settings(**changes: Any) -> JobRunnerSettings:
    return JobRunnerSettings.model_validate(
        {"ssh_host": "gpu-host", "storage_root": "/srv/arf", "gpu_indices": (0,), **changes}
    )


def test_defaults_point_at_the_servers_programs() -> None:
    settings = to_settings()
    assert settings.docker_path == "/usr/bin/docker"
    assert settings.data_root is None


@pytest.mark.parametrize(
    "storage_root", ["srv/arf", "/", "/srv/../etc", "/srv/arf/", "/srv,arf", "//srv/arf"]
)
def test_storage_root_must_be_a_plain_absolute_path(storage_root: str) -> None:
    with pytest.raises(ValidationError):
        to_settings(storage_root=storage_root)


@pytest.mark.parametrize("data_root", ["/srv/arf", "/srv/arf/data", "/srv"])
def test_data_root_must_not_overlap_storage(data_root: str) -> None:
    with pytest.raises(ValidationError, match="data_root"):
        to_settings(data_root=data_root)


def test_data_root_beside_storage_is_accepted() -> None:
    assert to_settings(data_root="/srv/arf-data").data_root == "/srv/arf-data"


def test_gpu_indices_are_unique() -> None:
    with pytest.raises(ValidationError, match="gpu_indices"):
        to_settings(gpu_indices=(0, 0))


@pytest.mark.parametrize("ssh_host", ["-oProxyCommand=x", "host name", ""])
def test_ssh_host_cannot_be_read_as_an_option(ssh_host: str) -> None:
    with pytest.raises(ValidationError):
        to_settings(ssh_host=ssh_host)


def test_root_tag_differs_per_storage_root() -> None:
    first = to_settings().root_tag
    assert len(first) == 12
    assert first != to_settings(storage_root="/srv/other").root_tag


EVALUATOR = {
    "folder": "/srv/evaluator",
    "image": "python:3.12-slim@sha256:" + "a" * 64,
    "command": ("python3", "evaluate.py"),
}


def test_an_evaluator_beside_storage_and_data_is_accepted() -> None:
    settings = to_settings(data_root="/srv/data", evaluator=EVALUATOR)

    assert settings.evaluator is not None
    assert settings.evaluator.gpu_count == 0


@pytest.mark.parametrize("folder", ["/srv/arf/evaluator", "/srv", "/srv/data/evaluator"])
def test_the_evaluator_must_not_overlap_storage_or_data(folder: str) -> None:
    with pytest.raises(ValidationError, match="evaluator.folder"):
        to_settings(data_root="/srv/data", evaluator={**EVALUATOR, "folder": folder})


@pytest.mark.parametrize("folder", ["/srv/eval/../arf/jobs", "/", "evaluator", "//srv/evaluator"])
def test_the_evaluator_folder_must_be_a_plain_absolute_path(folder: str) -> None:
    with pytest.raises(ValidationError):
        to_settings(evaluator={**EVALUATOR, "folder": folder})
