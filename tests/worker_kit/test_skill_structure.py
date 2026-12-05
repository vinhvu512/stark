"""Every skill follows the worker-kit convention (synthesis §3.9 structural checks)."""

import re
from pathlib import Path

import pytest

SKILLS_DIR = Path(__file__).resolve().parents[2] / "worker-kit" / "skills"
TESTS_DIR = Path(__file__).resolve().parent
SKILLS = sorted(p for p in SKILLS_DIR.iterdir() if p.is_dir() and not p.name.startswith("_"))
FRONTMATTER_KEYS = {"name", "description", "license", "compatibility", "metadata"}
MAX_DESCRIPTION, MAX_BODY_LINES, MAX_SHARED_LINES = 1024, 500, 80


def read_frontmatter(skill: Path) -> tuple[dict[str, str], str]:
    found = re.match(r"^---\n(.*?)\n---\n(.*)$", (skill / "SKILL.md").read_text(), flags=re.S)
    assert found, f"{skill.name}: SKILL.md has no frontmatter"
    keys = dict(re.findall(r"^(\w[\w-]*): ?(.*)$", found.group(1), flags=re.M))
    return keys, found.group(2)


@pytest.mark.parametrize("skill", SKILLS, ids=[s.name for s in SKILLS])
def test_frontmatter_follows_the_convention(skill: Path) -> None:
    keys, _body = read_frontmatter(skill)

    assert set(keys) >= FRONTMATTER_KEYS
    assert keys["name"] == skill.name
    assert len(keys["description"]) <= MAX_DESCRIPTION
    assert re.search(r'version: "\d+\.\d+\.\d+"', (skill / "SKILL.md").read_text())
    assert f'arf-task-type: "{skill.name}"' in (skill / "SKILL.md").read_text()


@pytest.mark.parametrize("skill", SKILLS, ids=[s.name for s in SKILLS])
def test_body_size_and_reference_links(skill: Path) -> None:
    _keys, body = read_frontmatter(skill)
    named = set(re.findall(r"references/([\w.-]+\.md)", body))

    assert body.count("\n") <= MAX_BODY_LINES
    assert all((skill / "references" / name).is_file() for name in named), named


@pytest.mark.parametrize("skill", SKILLS, ids=[s.name for s in SKILLS])
def test_every_skill_has_a_validator_and_tests(skill: Path) -> None:
    test_dir = TESTS_DIR / skill.name.replace("-", "_")

    assert (skill / "scripts" / "validate_result.py").is_file()
    assert test_dir.is_dir() and any(test_dir.glob("test_*.py"))


def test_shared_references_stay_small() -> None:
    shared = sorted((SKILLS_DIR / "_shared").glob("*.md"))

    assert 0 < len(shared) <= 6
    assert all(p.read_text().count("\n") <= MAX_SHARED_LINES for p in shared)
