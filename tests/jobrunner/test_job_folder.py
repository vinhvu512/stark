import pytest

from arf.jobrunner.job_folder import build_job_folder, to_storage_path


def test_job_folder_holds_every_state_file_under_the_job() -> None:
    folder = build_job_folder("/srv/arf", "job-1")
    assert folder.path == "/srv/arf/jobs/job-1"
    assert folder.report == "/srv/arf/jobs/job-1/report.json"
    assert folder.checkpoints == "/srv/arf/jobs/job-1/checkpoints"


def test_storage_path_is_relative_to_the_root() -> None:
    path = to_storage_path("/srv/arf", "/srv/arf/jobs/job-1/log.txt")
    assert path == "jobs/job-1/log.txt"


def test_storage_path_refuses_a_path_outside_the_root() -> None:
    with pytest.raises(ValueError, match="outside"):
        to_storage_path("/srv/arf", "/srv/arf-other/jobs/job-1/log.txt")
