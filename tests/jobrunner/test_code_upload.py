import io
import os
import tarfile
from pathlib import Path

import pytest

from arf.jobrunner.code_upload import build_code_archive
from arf.schemas.job_runner import JobStartError


def build_tree(root: Path) -> Path:
    (root / "pkg" / "nested").mkdir(parents=True)
    (root / "train.py").write_text("print('train')")
    (root / "pkg" / "nested" / "model.py").write_text("weights = 1")
    return root


def test_archive_holds_every_file_and_folder(tmp_path: Path) -> None:
    archive = build_code_archive(build_tree(tmp_path / "code"))
    with tarfile.open(fileobj=io.BytesIO(archive.tar_bytes)) as unpacked:
        names = unpacked.getnames()
        model = unpacked.extractfile("pkg/nested/model.py")
        assert model is not None
        assert model.read() == b"weights = 1"
    assert names == ["pkg", "pkg/nested", "pkg/nested/model.py", "train.py"]


def test_same_tree_gives_same_hash_and_bytes_wherever_it_lives(tmp_path: Path) -> None:
    first = build_code_archive(build_tree(tmp_path / "first"))
    second_root = build_tree(tmp_path / "second")
    os.utime(second_root / "train.py", (0, 0))
    second = build_code_archive(second_root)
    assert first == second


def test_changed_content_changes_the_hash(tmp_path: Path) -> None:
    root = build_tree(tmp_path / "code")
    before = build_code_archive(root).sha256
    (root / "train.py").write_text("print('other')")
    assert build_code_archive(root).sha256 != before


def test_exec_bit_is_kept_and_changes_the_hash(tmp_path: Path) -> None:
    root = build_tree(tmp_path / "code")
    before = build_code_archive(root).sha256
    (root / "train.py").chmod(0o755)
    archive = build_code_archive(root)
    with tarfile.open(fileobj=io.BytesIO(archive.tar_bytes)) as unpacked:
        assert unpacked.getmember("train.py").mode == 0o755
    assert archive.sha256 != before


def test_link_in_the_code_is_refused(tmp_path: Path) -> None:
    root = build_tree(tmp_path / "code")
    (root / "secret").symlink_to(tmp_path)
    with pytest.raises(JobStartError, match="not a regular file"):
        build_code_archive(root)


def test_code_over_the_size_cap_is_refused(tmp_path: Path) -> None:
    root = build_tree(tmp_path / "code")
    with pytest.raises(JobStartError, match="more than 10"):
        build_code_archive(root, max_bytes=10)


@pytest.mark.parametrize("unreadable", ["pkg/nested", "pkg/nested/model.py"])
def test_unreadable_code_is_refused_not_skipped(tmp_path: Path, unreadable: str) -> None:
    root = build_tree(tmp_path / "code")
    target = root / unreadable
    original_mode = target.stat().st_mode
    target.chmod(0)
    try:
        with pytest.raises(JobStartError, match="cannot be read"):
            build_code_archive(root)
    finally:
        target.chmod(original_mode)


def test_missing_folder_is_refused(tmp_path: Path) -> None:
    with pytest.raises(JobStartError, match="not a folder"):
        build_code_archive(tmp_path / "missing")
