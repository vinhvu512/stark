import json
import os
from pathlib import Path
from typing import Any

import pytest

from arf.control.config.layers import ConfigError, ConfigFiles, read_layers
from arf.control.config.merge import build_campaign_config
from arf.control.config.merged_file import (
    read_merged_config,
    save_merged_config,
    to_merged_json,
)
from arf.schemas.config import CampaignConfig

FROZEN_V1 = Path(__file__).with_name("merged_config_v1.json")


@pytest.fixture
def config(shipped_files: ConfigFiles) -> CampaignConfig:
    return build_campaign_config(read_layers(shipped_files))


def test_saved_config_reads_back_equal(config: CampaignConfig, tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    save_merged_config(config, path)
    assert read_merged_config(path) == config
    assert to_merged_json(read_merged_config(path)) == path.read_text(encoding="utf-8")


def test_same_files_give_the_same_bytes(shipped_files: ConfigFiles) -> None:
    texts = {to_merged_json(build_campaign_config(read_layers(shipped_files))) for _ in range(2)}
    assert len(texts) == 1
    assert str(shipped_files.defaults.parent) not in texts.pop()


def test_saved_file_is_readable_by_others_and_alone(config: CampaignConfig, tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    save_merged_config(config, path)
    assert path.stat().st_mode & 0o777 == 0o644
    assert [child.name for child in tmp_path.iterdir()] == ["config.json"]


def test_failed_save_keeps_the_old_file(
    config: CampaignConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "config.json"
    path.write_text("old")

    def fail(_: int) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("os.fsync", fail)
    with pytest.raises(OSError, match="disk full"):
        save_merged_config(config, path)
    assert [(child.name, child.read_text()) for child in tmp_path.iterdir()] == [
        ("config.json", "old")
    ]


def test_bad_layer_leaves_the_target_untouched(shipped_files: ConfigFiles, tmp_path: Path) -> None:
    system = tmp_path / "system.toml"
    system.write_text("[budgets]\nstop_share = 2.0\n")
    target = tmp_path / "config.json"
    with pytest.raises(ConfigError, match="stop_share"):
        save_merged_config(
            build_campaign_config(read_layers(shipped_files._replace(system=system))), target
        )
    assert not target.exists()


@pytest.mark.parametrize(
    "content", [b"", b"{", b"\xff", b"[]", b"1", b"[" * 100_000, b'{"schema_version": 2}']
)
def test_unusable_saved_file_is_an_error(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "config.json"
    path.write_bytes(content)
    with pytest.raises(ConfigError, match=r"config\.json: (file|schema_version): "):
        read_merged_config(path)


@pytest.mark.parametrize("version", [True, 1.0, 2, "1", None])
def test_only_version_1_is_read(config: CampaignConfig, tmp_path: Path, version: object) -> None:
    tables = {**json.loads(to_merged_json(config)), "schema_version": version}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(tables))
    with pytest.raises(ConfigError, match="schema_version: .*this code reads 1"):
        read_merged_config(path)


def test_invalid_path_of_a_saved_file_is_an_error() -> None:
    with pytest.raises(ConfigError, match="not a valid path"):
        read_merged_config(Path("a\x00b"))


def test_missing_saved_file_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="No such file"):
        read_merged_config(tmp_path / "config.json")


@pytest.mark.parametrize(
    ("section", "field", "new_value", "problem"),
    [
        ("budgets", "stop_share", 2, "budgets.stop_share"),
        ("system", "ceilings", {}, "ceilings"),
        ("router", "require_different_family", True, "not supported yet"),
    ],
)
def test_edited_saved_file_is_checked_again(
    config: CampaignConfig, tmp_path: Path, section: str, field: str, new_value: Any, problem: str
) -> None:
    tables = json.loads(to_merged_json(config))
    tables[section][field] = new_value
    path = tmp_path / "config.json"
    path.write_text(json.dumps(tables))
    with pytest.raises(ConfigError, match=problem):
        read_merged_config(path)


def test_saved_amount_must_match_the_contract(config: CampaignConfig, tmp_path: Path) -> None:
    tables = json.loads(to_merged_json(config))
    tables["budgets"]["gpu_hours"] = 4000.0
    path = tmp_path / "config.json"
    path.write_text(json.dumps(tables))
    with pytest.raises(ConfigError, match=r"budgets\.gpu_hours .*differs from the contract"):
        read_merged_config(path)


def test_pipe_is_not_read(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "config.json")
    with pytest.raises(ConfigError, match="not a file"):
        read_merged_config(tmp_path / "config.json")


def test_file_and_folder_are_flushed_to_disk(
    config: CampaignConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    synced_folders: list[bool] = []

    def record(descriptor: int) -> None:
        synced_folders.append(is_folder(descriptor))

    def is_folder(descriptor: int) -> bool:
        return os.stat(descriptor).st_mode & 0o170000 == 0o040000

    monkeypatch.setattr("os.fsync", record)
    save_merged_config(config, tmp_path / "config.json")
    assert synced_folders == [False, True]


def test_text_outside_ascii_stays_readable(config: CampaignConfig) -> None:
    assert config.contract is not None
    problem = config.contract.problem.model_copy(update={"scope": "Ti\u1ebfng Vi\u1ec7t"})
    contract = config.contract.model_copy(update={"problem": problem})
    assert "Ti\u1ebfng Vi\u1ec7t" in to_merged_json(
        config.model_copy(update={"contract": contract})
    )


def test_saved_text_is_sorted_and_indented(config: CampaignConfig) -> None:
    text = to_merged_json(config)
    assert text == json.dumps(json.loads(text), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def test_configs_saved_by_version_1_keep_loading() -> None:
    assert read_merged_config(FROZEN_V1).contract is not None
