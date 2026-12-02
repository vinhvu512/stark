import base64
import os
from pathlib import Path
from urllib.parse import quote

import pytest

from arf.workers.harness.claude_code.container import credential_scan
from arf.workers.harness.claude_code.container.credential_scan import (
    assert_scannable_secrets,
    build_secret_patterns,
    has_secret,
)

SECRET = "sk-ant/abc+def=ghi/jkl+mno=pqr"


def build_forms() -> dict[str, str]:
    raw = SECRET.encode("utf-8")
    forms = {"plain": SECRET, "url-encoded": quote(SECRET, safe="")}
    for offset in range(3):
        stream = b"x" * offset + raw + b"tail"
        forms[f"base64-offset-{offset}"] = base64.b64encode(stream).decode("ascii")
        forms[f"urlsafe-base64-offset-{offset}"] = base64.urlsafe_b64encode(stream).decode("ascii")
    return forms


FORMS = build_forms()


def find_hit(*, texts: list[str] | None = None, paths: list[Path] | None = None) -> bool:
    patterns = build_secret_patterns([SECRET])
    return has_secret(patterns, texts=texts or [], paths=paths or [])


def test_secret_is_longer_than_the_minimum_scannable_length():
    assert len(SECRET) >= 20


@pytest.mark.parametrize("form", list(FORMS))
def test_each_encoded_form_is_found_in_text(form: str):
    assert find_hit(texts=[f"log line: {FORMS[form]} end"])


@pytest.mark.parametrize("form", list(FORMS))
def test_each_encoded_form_is_found_in_a_file(tmp_path: Path, form: str):
    folder = tmp_path / "session"
    (folder / "deep").mkdir(parents=True)
    (folder / "deep" / "log.txt").write_text(f"prefix {FORMS[form]} suffix", encoding="utf-8")
    assert find_hit(paths=[folder])


def test_url_encoded_secret_differs_from_the_raw_secret():
    assert quote(SECRET, safe="") != SECRET


def test_partial_secret_is_not_a_hit():
    assert not find_hit(texts=[f"token={SECRET[:-1]}"])


def test_secret_split_across_the_chunk_boundary_is_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(credential_scan, "CHUNK_BYTES", 8)
    path = tmp_path / "split.txt"
    path.write_bytes(b"a" * 5 + SECRET.encode("utf-8") + b"b" * 20)
    assert find_hit(paths=[path])


def test_symlink_to_a_secret_outside_the_folder_is_not_followed(tmp_path: Path):
    outside = tmp_path / "outside.txt"
    outside.write_text(SECRET, encoding="utf-8")
    folder = tmp_path / "session"
    folder.mkdir()
    os.symlink(outside, folder / "link.txt")
    assert not find_hit(paths=[folder])


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads files whatever their mode")
def test_unreadable_file_counts_as_a_hit(tmp_path: Path):
    path = tmp_path / "locked.txt"
    path.write_text("nothing here", encoding="utf-8")
    path.chmod(0)
    assert find_hit(paths=[path])


def test_folder_with_more_entries_than_the_budget_counts_as_a_hit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(credential_scan, "MAX_SCANNED_ENTRIES", 2)
    folder = tmp_path / "many"
    folder.mkdir()
    for index in range(5):
        (folder / f"file-{index}.txt").write_text("nothing here", encoding="utf-8")
    assert find_hit(paths=[folder])


def test_folder_with_more_bytes_than_the_budget_counts_as_a_hit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(credential_scan, "MAX_SCANNED_BYTES", 10)
    path = tmp_path / "big.txt"
    path.write_text("nothing here" * 10, encoding="utf-8")
    assert find_hit(paths=[path])


def test_clean_nested_folder_is_not_a_hit(tmp_path: Path):
    folder = tmp_path / "clean"
    (folder / "nested").mkdir(parents=True)
    (folder / "nested" / "notes.md").write_text("nothing to see", encoding="utf-8")
    assert not find_hit(texts=["nothing to see"], paths=[folder])


def test_refuses_a_secret_shorter_than_twenty_characters():
    with pytest.raises(ValueError, match="shorter than 20"):
        assert_scannable_secrets(["x" * 19])


def test_accepts_a_secret_of_exactly_twenty_characters():
    assert assert_scannable_secrets(["x" * 20]) is None
