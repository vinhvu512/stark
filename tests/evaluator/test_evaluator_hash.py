import hashlib
import os
import shutil
from pathlib import Path

import pytest

from arf.evaluator.evaluator_hash import EvaluatorFile, calculate_evaluator_hash

SAMPLE = Path(__file__).parent / "sample_evaluator"
IMAGE = f"python:3.12-slim@sha256:{'a' * 64}"
COMMAND = ("python3", "evaluate.py")


def read_evaluator_files(folder: Path) -> list[EvaluatorFile]:
    return [
        EvaluatorFile(
            path.relative_to(folder).as_posix(),
            hashlib.sha256(path.read_bytes()).hexdigest(),
            os.access(path, os.X_OK),
        )
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    ]


def calculate_folder_hash(
    folder: Path, *, image: str = IMAGE, command: tuple[str, ...] = COMMAND
) -> str:
    return calculate_evaluator_hash(
        image=image, command=command, files=read_evaluator_files(folder)
    )


@pytest.fixture
def evaluator(tmp_path: Path) -> Path:
    return Path(shutil.copytree(SAMPLE, tmp_path / "evaluator"))


def test_changing_one_line_of_the_code_changes_the_hash(evaluator: Path) -> None:
    before = calculate_folder_hash(evaluator)
    code = evaluator / "evaluate.py"
    code.write_text(code.read_text().replace("** 2", "** 3"))

    assert calculate_folder_hash(evaluator) != before


@pytest.mark.parametrize("relative_path", ["data/test.csv", "config.json"])
def test_changing_data_or_config_changes_the_hash(evaluator: Path, relative_path: str) -> None:
    before = calculate_folder_hash(evaluator)
    target = evaluator / relative_path
    target.write_text(target.read_text() + "\n")

    assert calculate_folder_hash(evaluator) != before


def test_the_image_and_the_command_are_part_of_the_hash(evaluator: Path) -> None:
    before = calculate_folder_hash(evaluator)

    assert calculate_folder_hash(evaluator, image=f"python:3.12-slim@sha256:{'b' * 64}") != before
    assert calculate_folder_hash(evaluator, command=("python3", "-O", "evaluate.py")) != before


def test_the_execute_bit_and_a_rename_change_the_hash(evaluator: Path) -> None:
    before = calculate_folder_hash(evaluator)
    (evaluator / "evaluate.py").chmod(0o755)
    after_chmod = calculate_folder_hash(evaluator)
    (evaluator / "config.json").rename(evaluator / "settings.json")

    assert len({before, after_chmod, calculate_folder_hash(evaluator)}) == 3


def test_listing_order_does_not_change_the_hash(evaluator: Path) -> None:
    files = read_evaluator_files(evaluator)

    forward = calculate_evaluator_hash(image=IMAGE, command=COMMAND, files=files)
    backward = calculate_evaluator_hash(image=IMAGE, command=COMMAND, files=reversed(files))

    assert forward == backward


def test_an_empty_or_ambiguous_listing_is_refused() -> None:
    entry = EvaluatorFile("a.py", "c" * 64, False)
    with pytest.raises(ValueError, match="at least one file"):
        calculate_evaluator_hash(image=IMAGE, command=COMMAND, files=[])
    with pytest.raises(ValueError, match="more than once"):
        calculate_evaluator_hash(
            image=IMAGE, command=COMMAND, files=[entry, entry._replace(is_executable=True)]
        )
