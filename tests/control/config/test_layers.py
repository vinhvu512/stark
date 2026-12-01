import hashlib
import io
import os
from pathlib import Path

import pytest

from arf.control.config.layers import (
    MAX_PATH_TEXT,
    MAX_VENUE_FILE_BYTES,
    ConfigError,
    ConfigFiles,
    read_layer,
    read_layers,
    to_file_error_lines,
)
from arf.schemas.config import CampaignConfig, ConfigLayer
from arf.schemas.toml import MAX_TOML_BYTES
from arf.schemas.violations import MAX_ERRORS

VENUE = '[venue]\ntemplate = "template.tex"\nrubric = "{rubric}"\n'


def test_layers_come_lowest_priority_first(shipped_files: ConfigFiles) -> None:
    layers = [layer.layer for layer in read_layers(shipped_files)]
    assert layers == ["defaults", "venue", "taste", "contract"]


SECTIONS = {
    "defaults": {"system", "budgets", "model_tiers", "router", "tasks", "ladder"},
    "system": {"system", "budgets", "ladder"},
    "roles": {"model_tiers", "router", "tasks"},
    "venue": {"venue"},
    "taste": {"taste"},
}
ALL_SECTIONS = set(CampaignConfig.model_fields)


@pytest.mark.parametrize(
    ("layer", "section"),
    [(layer, section) for layer, allowed in SECTIONS.items() for section in sorted(allowed)],
)
def test_layer_sets_the_sections_it_owns(tmp_path: Path, layer: str, section: str) -> None:
    path = tmp_path / "layer.toml"
    path.write_text(f"[{section}]\n")
    assert read_layer(ConfigLayer(layer), path).tables == {section: {}}


@pytest.mark.parametrize(
    ("layer", "section"),
    [
        (layer, section)
        for layer, allowed in SECTIONS.items()
        for section in sorted(ALL_SECTIONS - allowed)
    ],
)
def test_layer_cannot_set_a_section_it_does_not_own(
    tmp_path: Path, layer: str, section: str
) -> None:
    path = tmp_path / "layer.toml"
    path.write_text(f"[{section}]\n")
    with pytest.raises(ConfigError) as caught:
        read_layer(ConfigLayer(layer), path)
    assert caught.value.errors == (f"{path}: {section}: a {layer} file cannot set this",)


@pytest.mark.parametrize("content", [b"a = ", b"\xff", b"a = 10:00:00", b"#\n" * MAX_TOML_BYTES])
def test_unusable_file_is_named(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "system.toml"
    path.write_bytes(content)
    with pytest.raises(ConfigError, match=r"system\.toml: "):
        read_layer(ConfigLayer.SYSTEM, path)


@pytest.mark.parametrize("name", ["missing.toml", "folder", "null\x00byte", "\udcff"])
def test_path_that_is_no_file_is_an_error(tmp_path: Path, name: str) -> None:
    (tmp_path / "folder").mkdir()
    with pytest.raises(ConfigError, match="not a file|No such file|not a valid path|Illegal byte"):
        read_layer(ConfigLayer.SYSTEM, tmp_path / name)


@pytest.mark.skipif(os.geteuid() == 0, reason="root may read every file")
def test_unreadable_file_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "system.toml"
    path.write_text("")
    path.chmod(0)
    with pytest.raises(ConfigError, match="denied"):
        read_layer(ConfigLayer.SYSTEM, path)


@pytest.mark.skipif(os.geteuid() == 0, reason="root may read every folder")
def test_file_in_an_unreadable_folder_is_an_error(tmp_path: Path) -> None:
    folder = tmp_path / "locked"
    folder.mkdir()
    folder.chmod(0)
    try:
        with pytest.raises(ConfigError, match="denied"):
            read_layer(ConfigLayer.SYSTEM, folder / "system.toml")
    finally:
        folder.chmod(0o755)


def test_too_long_file_name_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="too long"):
        read_layer(ConfigLayer.SYSTEM, tmp_path / ("a" * 300))


def test_venue_files_are_fixed_by_their_hash(tmp_path: Path) -> None:
    (tmp_path / "template.tex").write_text("a")
    (tmp_path / "rubric.md").write_text("b")
    path = tmp_path / "venue.toml"
    path.write_text(VENUE.format(rubric="rubric.md"))
    first = read_layer(ConfigLayer.VENUE, path).tables["venue"]["rubric"]
    (tmp_path / "rubric.md").write_text("c")
    second = read_layer(ConfigLayer.VENUE, path).tables["venue"]["rubric"]
    assert first["path"] == second["path"] == "rubric.md"
    assert first["sha256"] != second["sha256"]


@pytest.mark.parametrize(
    "rubric", ["missing.md", "link.md", "linked/rubric.md", "../x", "{file}", "a" * 300, "real"]
)
def test_venue_file_outside_its_folder_is_an_error(tmp_path: Path, rubric: str) -> None:
    folder = tmp_path / "venue"
    (folder / "real").mkdir(parents=True)
    outside = tmp_path / "x"
    outside.write_text("secret")
    (folder / "real" / "rubric.md").write_text("b")
    (folder / "template.tex").write_text("a")
    (folder / "link.md").symlink_to(outside)
    (folder / "linked").symlink_to(folder / "real")
    path = folder / "venue.toml"
    path.write_text(VENUE.format(rubric=rubric.format(file=outside.resolve())))
    with pytest.raises(ConfigError, match=r"venue\.toml: venue\.rubric: "):
        read_layer(ConfigLayer.VENUE, path)


@pytest.mark.parametrize("raw_file", ["{path = 'rubric.md', sha256 = '0'}", "1", "[]", "{}"])
def test_venue_file_is_given_as_a_path_only(tmp_path: Path, raw_file: str) -> None:
    path = tmp_path / "venue.toml"
    path.write_text(f"[venue]\nrubric = {raw_file}\n")
    with pytest.raises(ConfigError, match=r"venue\.rubric: must be a plain path"):
        read_layer(ConfigLayer.VENUE, path)


def test_huge_venue_file_is_an_error(tmp_path: Path) -> None:
    with (tmp_path / "rubric.md").open("wb") as stream:
        stream.truncate(MAX_VENUE_FILE_BYTES + 1)
    path = tmp_path / "venue.toml"
    path.write_text('[venue]\nrubric = "rubric.md"\n')
    with pytest.raises(ConfigError, match=r"venue\.rubric: longer than"):
        read_layer(ConfigLayer.VENUE, path)


@pytest.mark.skipif(os.geteuid() == 0, reason="root may read every folder")
def test_venue_file_in_an_unreadable_folder_is_an_error(tmp_path: Path) -> None:
    locked = tmp_path / "locked"
    locked.mkdir()
    path = tmp_path / "venue.toml"
    path.write_text('[venue]\nrubric = "locked/rubric.md"\n')
    locked.chmod(0)
    try:
        with pytest.raises(ConfigError, match=r"venue\.rubric: .*denied"):
            read_layer(ConfigLayer.VENUE, path)
    finally:
        locked.chmod(0o755)


def test_huge_file_is_not_read_whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "system.toml"
    path.write_bytes(b"#" * 100)
    read_sizes: list[int] = []

    class RecordingStream(io.BytesIO):
        def read(self, size: int | None = -1) -> bytes:
            read_sizes.append(-1 if size is None else size)
            return super().read(size)

    def open_recording(_path: Path, _mode: str) -> RecordingStream:
        return RecordingStream(b"#" * 100)

    monkeypatch.setattr(Path, "open", open_recording)
    read_layer(ConfigLayer.SYSTEM, path)
    assert read_sizes == [MAX_TOML_BYTES + 1]


def test_pipe_is_not_read(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "system.toml")
    with pytest.raises(ConfigError, match="not a file"):
        read_layer(ConfigLayer.SYSTEM, tmp_path / "system.toml")


def test_layer_carries_the_hash_of_its_file(shipped_files: ConfigFiles) -> None:
    for layer in read_layers(shipped_files):
        assert layer.sha256 == hashlib.sha256(layer.path.read_bytes()).hexdigest()


def test_config_error_is_bounded_and_printable() -> None:
    error = ConfigError(to_file_error_lines(Path("\x1b" * 300 + "/a.toml"), ["\x1b[2J"] * 100))
    assert len(error.errors) == MAX_ERRORS
    assert all(line.isprintable() and "/a.toml: " in line for line in error.errors)


def test_venue_folder_may_itself_be_reached_through_a_link(tmp_path: Path) -> None:
    folder = tmp_path / "venue"
    folder.mkdir()
    (folder / "template.tex").write_text("a")
    (folder / "rubric.md").write_text("b")
    (folder / "venue.toml").write_text(VENUE.format(rubric="rubric.md"))
    (tmp_path / "alias").symlink_to(folder)
    layer = read_layer(ConfigLayer.VENUE, tmp_path / "alias" / "venue.toml")
    assert layer.tables["venue"]["rubric"]["path"] == "rubric.md"


def test_long_path_never_hides_the_error() -> None:
    (line,) = to_file_error_lines(Path("a" * 5000 + "/system.toml"), ["budgets.gpu_hours: bad"])
    assert line.endswith("system.toml: budgets.gpu_hours: bad")
    assert len(line) < MAX_PATH_TEXT + 100
