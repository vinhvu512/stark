from pathlib import Path

from arf.workers.harness.kit import get_skills_folder

REPO_ROOT = Path(__file__).parents[3]


def test_shipped_skills_are_the_ones_in_the_repo() -> None:
    assert get_skills_folder().is_dir()
    assert get_skills_folder().resolve() == REPO_ROOT / "worker-kit" / "skills"
