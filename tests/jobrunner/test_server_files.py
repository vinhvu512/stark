import hashlib
import io
import json
import os
import sys
import tarfile
from pathlib import Path
from typing import Any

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


def build_evaluator_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "evaluator"
    (folder / "data").mkdir(parents=True)
    (folder / "evaluate.py").write_text("print('score')\n")
    (folder / "run.sh").write_text("#!/bin/sh\n")
    (folder / "run.sh").chmod(0o755)
    (folder / "data" / "test.csv").write_text("x,y\n1,2\n")
    return folder


def post_snapshot(source: Path, snapshots: Path) -> dict[str, Any]:
    answer = post("snapshot-evaluator", str(source), str(snapshots), "1000", str(2**30), "60")
    return json.loads(answer)


def test_snapshot_copies_the_evaluator_read_only_under_its_tree_digest(tmp_path: Path) -> None:
    source = build_evaluator_folder(tmp_path)

    tree = post_snapshot(source, tmp_path / "evaluators")

    snapshot = Path(str(tree["snapshot"]))
    assert snapshot.name == tree["tree_sha256"]
    assert (snapshot / "data" / "test.csv").read_text() == "x,y\n1,2\n"
    assert oct((snapshot / "evaluate.py").stat().st_mode & 0o777) == "0o444"
    assert oct((snapshot / "run.sh").stat().st_mode & 0o777) == "0o555"
    assert oct(snapshot.stat().st_mode & 0o777) == "0o555"
    executables = {entry["path"]: entry["is_executable"] for entry in tree["files"]}
    assert executables == {"evaluate.py": False, "run.sh": True, "data/test.csv": False}


def test_snapshot_is_reused_for_the_same_version_and_new_for_an_edit(tmp_path: Path) -> None:
    source = build_evaluator_folder(tmp_path)
    snapshots = tmp_path / "evaluators"
    first = post_snapshot(source, snapshots)

    assert post_snapshot(source, snapshots)["snapshot"] == first["snapshot"]
    (source / "evaluate.py").write_text("print('other score')\n")
    edited = post_snapshot(source, snapshots)

    assert edited["tree_sha256"] != first["tree_sha256"]
    assert sorted(path.name for path in snapshots.iterdir()) == sorted(
        [str(first["tree_sha256"]), str(edited["tree_sha256"])]
    )


def test_a_reused_snapshot_is_hashed_again(tmp_path: Path) -> None:
    source = build_evaluator_folder(tmp_path)
    first = post_snapshot(source, tmp_path / "evaluators")
    tampered = Path(str(first["snapshot"])) / "evaluate.py"
    tampered.chmod(0o644)
    tampered.write_text("print('forged')\n")

    again = post_snapshot(source, tmp_path / "evaluators")

    assert again["snapshot"] == first["snapshot"]
    assert again["tree_sha256"] != first["tree_sha256"]


def test_snapshot_refuses_links_and_leaves_no_copy(tmp_path: Path) -> None:
    source = build_evaluator_folder(tmp_path)
    (source / "data" / "answers.csv").symlink_to(source / "data" / "test.csv")

    tree = post_snapshot(source, tmp_path / "evaluators")

    assert tree["snapshot"] is None
    assert tree["skipped"] == ["data/answers.csv"]
    assert list((tmp_path / "evaluators").iterdir()) == []


def test_snapshot_removes_stale_copies(tmp_path: Path) -> None:
    snapshots = tmp_path / "evaluators"
    stale = snapshots / ".tmp-stale"
    (stale / "sub").mkdir(parents=True)
    os.utime(stale, (0, 0))

    post_snapshot(build_evaluator_folder(tmp_path), snapshots)

    assert not stale.exists()


def test_capped_read_refuses_links_special_and_big_files(tmp_path: Path) -> None:
    scores = tmp_path / "scores.json"
    scores.write_bytes(b'{"scores": []}')
    assert post("read-capped-file", str(scores), "100") == b'{"scores": []}'
    (tmp_path / "link.json").symlink_to(scores)
    os.mkfifo(tmp_path / "fifo.json")
    for name, cap in (("link.json", "100"), ("fifo.json", "100"), ("scores.json", "5")):
        with pytest.raises(ServerCommandError) as raised:
            post("read-capped-file", str(tmp_path / name), cap)
        assert raised.value.exit_code == server_files.REFUSED_FILE_EXIT_CODE


def test_attempt_folders_are_made_once(tmp_path: Path) -> None:
    attempt = tmp_path / "job-1" / "scoring" / "attempt-1"

    post("make-attempt-folder", str(attempt))

    assert (attempt / "out").is_dir()
    with pytest.raises(ServerCommandError):
        post("make-attempt-folder", str(attempt))


def test_job_scores_leave_out_files_a_save_left_half_written(tmp_path: Path) -> None:
    scores_name = f"scores-{'a' * 64}.json"
    (tmp_path / scores_name).write_text('{"job_id": "job-1"}')
    (tmp_path / f"{scores_name}.tmp-deadbeef").write_text('{"partial')
    (tmp_path / "scores-notes.json").write_text("{}")

    assert json.loads(post("read-job-scores", str(tmp_path))) == ['{"job_id": "job-1"}']
