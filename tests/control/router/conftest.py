from collections.abc import Callable
from pathlib import Path

import pytest

from arf.control.config.layers import ConfigFiles, read_layers
from arf.control.config.merge import build_campaign_config
from arf.schemas.config import CampaignConfig

DEFAULTS = Path(__file__).resolve().parents[3] / "configs" / "defaults.toml"
# The checking roles on a second family, through a harness that may serve it.
SECOND_FAMILY_ROLES = """
[router]
require_different_family = true

[model_tiers.alt]
family = "second"
models = ["alt-family-model"]

[tasks.refutation_scan.routing]
harness = "pi"
model_tier = "alt"
effort = "high"

[tasks.contribution_scoring.routing]
harness = "pi"
model_tier = "alt"
effort = "high"

[tasks.holdout_review.routing]
harness = "direct_api"
model_tier = "alt"
effort = "high"
"""

type LoadRoles = Callable[[str], CampaignConfig]


@pytest.fixture
def defaults_config() -> CampaignConfig:
    return build_campaign_config(read_layers(ConfigFiles(defaults=DEFAULTS)))


@pytest.fixture
def roles_path(tmp_path: Path) -> Path:
    return tmp_path / "roles.toml"


@pytest.fixture
def load_roles(roles_path: Path) -> LoadRoles:
    def load(roles_text: str) -> CampaignConfig:
        roles_path.write_text(roles_text)
        return build_campaign_config(read_layers(ConfigFiles(defaults=DEFAULTS, roles=roles_path)))

    return load
