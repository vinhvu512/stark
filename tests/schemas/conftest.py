import copy
from collections.abc import Callable
from importlib import resources
from pathlib import Path
from typing import Any

import pytest

from arf.schemas.toml import to_toml_tables

REPO_ROOT = Path(__file__).resolve().parents[2]
type Tables = dict[str, Any]


def build_edited(tables: Tables, dotted_path: str, new_value: Any) -> Tables:
    """Return a copy with one value changed; `...` as the new value removes the key."""
    edited = copy.deepcopy(tables)
    *parents, last = dotted_path.split(".")
    target: Any = edited
    for parent in parents:
        target = target[int(parent)] if parent.isdigit() else target.setdefault(parent, {})
    if new_value is ...:
        del target[last]
    else:
        target[last] = new_value
    return edited


@pytest.fixture
def contract_tables() -> Tables:
    sample = resources.files("arf.schemas") / "contract_samples" / "contract.toml"
    return to_toml_tables(sample.read_bytes())


@pytest.fixture
def config_tables(contract_tables: Tables) -> Tables:
    """A complete config with a venue, a taste and a contract whose overrides are applied."""
    defaults = to_toml_tables((REPO_ROOT / "configs" / "defaults.toml").read_bytes())
    venue_file = {"path": "rubric.md", "sha256": "0" * 64}
    tables = {
        **defaults,
        "schema_version": 1,
        "provenance": dict.fromkeys(("defaults", "venue", "taste", "contract"), "0" * 64),
        "venue": {
            "name": "example-venue-2027",
            "tier": "B",
            "page_limit": 8,
            "template": venue_file,
            "rubric": venue_file,
            "ai_policy": "Disclose it.",
        },
        "taste": {"name": "example-taste", "venue": "example-venue-2027"},
        "contract": contract_tables,
    }
    tables = build_edited(tables, "budgets.llm_tokens", 20_000_000)
    tables = build_edited(tables, "budgets.gpu_hours", 60.0)
    tables = build_edited(tables, "tasks.search_step.limits.max_cost_usd", 15.0)
    return build_edited(tables, "ladder.probe.seeds", 3)


@pytest.fixture
def edit() -> Callable[[Tables, str, Any], Tables]:
    return build_edited
