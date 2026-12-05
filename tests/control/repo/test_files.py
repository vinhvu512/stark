import errno
import stat
from pathlib import Path

import pytest

from arf.control.repo import files as files_module
from arf.control.repo.files import save_readable_file, save_synced_file


def test_a_synced_file_is_private_and_whole(tmp_path: Path) -> None:
    save_synced_file(tmp_path / "a.raw", b"payload")
    assert (tmp_path / "a.raw").read_bytes() == b"payload"
    assert stat.S_IMODE((tmp_path / "a.raw").stat().st_mode) == 0o600


def test_a_failed_synced_write_leaves_neither_file_nor_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fill_disk(descriptor: int, content: bytes) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(files_module, "_write_all", fill_disk)
    with pytest.raises(OSError, match="No space"):
        save_synced_file(tmp_path / "a.raw", b"payload")
    assert list(tmp_path.iterdir()) == []


def test_a_readable_file_ignores_the_umask_and_refuses_a_link(tmp_path: Path) -> None:
    save_readable_file(tmp_path / "new" / "a.txt", b"text")
    assert stat.S_IMODE((tmp_path / "new" / "a.txt").stat().st_mode) == 0o644
    assert stat.S_IMODE((tmp_path / "new").stat().st_mode) == 0o755
    (tmp_path / "link.txt").symlink_to(tmp_path / "new" / "a.txt")
    with pytest.raises(OSError):
        save_readable_file(tmp_path / "link.txt", b"over")
    assert (tmp_path / "new" / "a.txt").read_bytes() == b"text"
