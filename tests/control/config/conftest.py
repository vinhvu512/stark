from importlib import resources
from pathlib import Path

import pytest

from arf.control.config.layers import ConfigFiles

REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIGS = REPO_ROOT / "configs"


@pytest.fixture
def shipped_files() -> ConfigFiles:
    return ConfigFiles(
        defaults=CONFIGS / "defaults.toml",
        venue=CONFIGS / "venues" / "example-venue-2027" / "venue.toml",
        taste=CONFIGS / "tastes" / "example-taste.toml",
        contract=Path(str(resources.files("arf.schemas") / "contract_samples" / "contract.toml")),
    )


@pytest.fixture
def defaults_only(shipped_files: ConfigFiles) -> ConfigFiles:
    return ConfigFiles(defaults=shipped_files.defaults)
