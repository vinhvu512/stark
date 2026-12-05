import hashlib
import io
import json
import os
import sys
import tarfile
from pathlib import Path

import pytest

from arf.jobrunner import server_files
from arf.jobrunner.code_upload import build_code_archive
from arf.jobrunner.server_shell import ServerCommandError, ServerShell

SOURCE = Path(server_files.__file__).read_text(encoding="utf-8")
SHELL = ServerShell(ssh_host=None, environment=os.environ)


def post(*arguments: str, stdin: bytes | None = None) -> bytes:
    """Run the helper the way the job runner does: as source text, isolated, args after it."""
    return SHELL.post_command([sys.executable, "-I", "-c", SOURCE, *arguments], stdin=stdin).stdout


def test_write_once_keeps_the_first_payload(tmp_path: Path) -> None:
    target = tmp_path / "report.json"
    assert post("write-once", str(target), stdin=b"first") == b"created"
    assert post("write-once", str(target), stdin=b"second") == b"exists"
    assert target.read_bytes() == b"first"
    assert [path.name for path in tmp_path.iterdir()] == ["report.json"]


def test_read_file_returns_bytes_and_a_distinct_exit_code_when_missing(tmp_path: Path) -> None:
    (tmp_path / "spec.json").write_bytes(b"{}")
    assert post("read-file", str(tmp_path / "spec.json")) == b"{}"
    with pytest.raises(ServerCommandError) as raised:
        post("read-file", str(tmp_path / "missing.json"))
    assert raised.value.exit_code == server_files.MISSING_FILE_EXIT_CODE


def test_mark_keeps_the_first_time(tmp_path: Path) -> None:
    marker = str(tmp_path / "cancel_requested")
    first = post("mark", marker)
    assert post("mark", marker) == first
    assert b"+00:00" in first


def test_hash_tree_hashes_regular_files_and_skips_the_rest(tmp_path: Path) -> None:
    outside = tmp_path / "secret.txt"
    outside.write_text("not for the job runner")
    folder = tmp_path / "checkpoints"
    (folder / "nested").mkdir(parents=True)
    (folder / "nested" / "step-1.json").write_bytes(b"weights")
    (folder / "link").symlink_to(outside)
    os.mkfifo(folder / "pipe")
    unreadable = folder / "locked.bin"
    unreadable.write_bytes(b"x")
    unreadable.chmod(0)
    try:
        tree = json.loads(post("hash-tree", str(folder), "100", "1000000", "60"))
    finally:
        unreadable.chmod(0o600)
    assert tree["files"] == [
        {
            "path": "nested/step-1.json",
            "sha256": hashlib.sha256(b"weights").hexdigest(),
            "size_bytes": 7,
        }
    ]
    assert sorted(tree["skipped"]) == ["link", "locked.bin", "pipe"]
    assert tree["unlisted"] == 0


def test_hash_tree_stops_hashing_past_the_caps(tmp_path: Path) -> None:
    for index in range(5):
        (tmp_path / f"file-{index}").write_bytes(b"12345")
    by_count = json.loads(post("hash-tree", str(tmp_path), "2", "1000", "60"))
    assert (len(by_count["files"]), len(by_count["skipped"])) == (2, 3)
    by_bytes = json.loads(post("hash-tree", str(tmp_path), "100", "12", "60"))
    assert (len(by_bytes["files"]), len(by_bytes["skipped"])) == (2, 3)


def test_save_code_unpacks_once_and_keeps_a_folder_already_there(tmp_path: Path) -> None:
    job = tmp_path / "jobs" / "job-1"
    post("make-job-folder", str(job), "755")
    assert (job / "checkpoints").is_dir()
    assert oct((job / "outputs").stat().st_mode & 0o777) == "0o755"
    source = tmp_path / "source"
    (source / "pkg").mkdir(parents=True)
    (source / "pkg" / "train.py").write_text("new")
    (source / "run.sh").write_text("#!/bin/sh\n")
    (source / "run.sh").chmod(0o755)
    archive = build_code_archive(source)
    target = job / f"code-{archive.sha256}"
    post("save-code", str(target), stdin=archive.tar_bytes)
    (target / "pkg" / "train.py").write_text("in use by a running job")
    post("save-code", str(target), stdin=archive.tar_bytes)
    assert (target / "pkg" / "train.py").read_text() == "in use by a running job"
    assert (target / "run.sh").stat().st_mode & 0o100
    assert sorted(path.name for path in job.iterdir()) == ["checkpoints", target.name, "outputs"]


def test_save_code_refuses_a_path_that_leaves_the_folder(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        member = tarfile.TarInfo("../escaped.py")
        member.size = 1
        archive.addfile(member, io.BytesIO(b"x"))
    with pytest.raises(ServerCommandError):
        post("save-code", str(tmp_path / "code"), stdin=buffer.getvalue())
    assert not (tmp_path / "escaped.py").exists()


def test_list_jobs_returns_only_the_campaigns_jobs(tmp_path: Path) -> None:
    jobs = tmp_path / "jobs"
    for job_id, campaign_id in (("job-1", "c1"), ("job-2", "c2")):
        (jobs / job_id).mkdir(parents=True)
        spec_file = {"spec": {"campaign_id": campaign_id}, "code_sha256": "0" * 64}
        (jobs / job_id / "spec.json").write_text(json.dumps(spec_file))
    (jobs / "job-1" / "cancel_requested").write_text("2026-12-02T10:00:00+00:00")
    (jobs / "job-3").mkdir()
    (jobs / "job-3" / "spec.json").write_text("{broken")
    listing = json.loads(post("list-jobs", str(tmp_path), "c1"))
    assert [job["job_id"] for job in listing["jobs"]] == ["job-1"]
    assert listing["jobs"][0]["cancel_requested_at"] == "2026-12-02T10:00:00+00:00"
    assert listing["jobs"][0]["report"] is None
    assert listing["unreadable"] == ["job-3"]


def test_hash_tree_lists_skipped_paths_up_to_a_cap(tmp_path: Path) -> None:
    for index in range(server_files.MAX_LISTED_SKIPPED + 3):
        (tmp_path / f"file-{index}").write_bytes(b"1")
    tree = json.loads(post("hash-tree", str(tmp_path), "1", "1000000", "60"))
    assert len(tree["skipped"]) == server_files.MAX_LISTED_SKIPPED
    assert tree["unlisted"] == 2


def test_hash_tree_counts_every_entry_past_its_read_caps(tmp_path: Path) -> None:
    folders = [tmp_path / name for name in ("a", "b", "c")]
    for folder in folders:
        folder.mkdir()
        for index in range(800):
            (folder / f"link-{index}").symlink_to(tmp_path)
    (folders[0] / "late.bin").write_bytes(b"1")
    tree = json.loads(post("hash-tree", str(tmp_path), "5", "1000000", "60"))
    assert tree["files"] == []
    assert len(tree["skipped"]) + tree["unlisted"] == 3 * 800 + 1


def test_list_jobs_names_an_unreadable_job_folder(tmp_path: Path) -> None:
    locked = tmp_path / "jobs" / "job-1"
    locked.mkdir(parents=True)
    locked.chmod(0)
    try:
        listing = json.loads(post("list-jobs", str(tmp_path), "c1"))
    finally:
        locked.chmod(0o700)
    assert listing == {"jobs": [], "unreadable": ["job-1"]}


def test_list_jobs_of_an_empty_root_is_empty(tmp_path: Path) -> None:
    assert json.loads(post("list-jobs", str(tmp_path), "c1")) == {"jobs": [], "unreadable": []}
