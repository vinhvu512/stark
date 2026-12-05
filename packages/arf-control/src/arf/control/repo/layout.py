"""Where things live in a campaign repo, and which result may write where."""

import unicodedata
from pathlib import Path
from typing import Literal

from arf.schemas.base import (
    Identifier,
    SchemaModel,
    Sha256,
    UtcTimestamp,
    is_safe_path,
    to_disk_path,
)
from arf.schemas.tasks.task import TaskType

LAYOUT_VERSION = 1
CAMPAIGN_FILE = "campaign.json"
CONFIG_FILE = "config.json"
EVENT_LOG = "events.jsonl"
LEDGER_FILE = "ledger/novelty.jsonl"
# Written once, at G0, by the step `arf.control.repo.evaluator_lock` builds.
EVALUATOR_LOCK_FILE = "state/evaluator-lock.json"
TASKS_FOLDER = "tasks"
CONTRACT_FOLDER = "contract"
DIRECTIONS_FOLDER = "directions"
CAMPAIGN_STATE_FILE = "state/campaign.json"
DIRECTION_STATE_NAME = "state.json"
CONTROLLER_FILES = frozenset({CAMPAIGN_FILE, CONFIG_FILE, EVENT_LOG})
CONTROLLER_FOLDERS = frozenset({"ledger", TASKS_FOLDER, "state", "gates", "archive"})
RESERVED_FOLDERS = CONTROLLER_FOLDERS | {CONTRACT_FOLDER, DIRECTIONS_FOLDER}
# Inside directions/<id>/: the locked protocol and the direction's state.
DIRECTION_CONTROLLER_PREFIXES = ("protocol", "state")
QUARANTINE_SUFFIX = ".quarantine"
# Written only by the writer itself: the logs as appended lines, the record once at creation.
WRITER_FILES = frozenset({CAMPAIGN_FILE, EVENT_LOG, LEDGER_FILE})
# File systems refuse a longer name; the whole-path cap leaves room for the work tree within
# macOS's 1024-byte PATH_MAX, so a worker's path is rejected instead of failing the write.
MAX_PART_BYTES = 255
MAX_STORED_PATH_BYTES = 512


class CampaignRecord(SchemaModel):
    """What `campaign.json` holds."""

    layout_version: Literal[1]
    campaign_id: Identifier
    created_at: UtcTimestamp


class EvaluatorLock(SchemaModel):
    """What `state/evaluator-lock.json` holds: the evaluator every score is checked against."""

    evaluator_hash: Sha256


def to_direction_state_path(direction_id: str) -> str:
    """Return where the controller keeps one direction's state."""
    return f"{DIRECTIONS_FOLDER}/{direction_id}/{DIRECTION_STATE_NAME}"


def is_state_path(repo_path: str) -> bool:
    """Return whether `repo_path` is the campaign's or a direction's state file."""
    parts = repo_path.split("/")
    is_direction_state = len(parts) == 3 and parts[0] == DIRECTIONS_FOLDER
    return repo_path == CAMPAIGN_STATE_FILE or (
        is_direction_state and parts[2] == DIRECTION_STATE_NAME
    )


def to_quarantine_folder(repo_folder: Path) -> Path:
    """Raw payloads of rejected results live beside the repo, never in it."""
    return repo_folder.with_name(f"{repo_folder.name}{QUARANTINE_SUFFIX}")


def is_storable_path(repo_path: str) -> bool:
    """Return whether a step may hold a file at `repo_path`, whoever builds the step."""
    if not is_safe_path(repo_path) or unicodedata.normalize("NFC", repo_path) != repo_path:
        return False
    if len(repo_path.encode("utf-8")) > MAX_STORED_PATH_BYTES:
        return False
    if any(len(part.encode("utf-8")) > MAX_PART_BYTES for part in repo_path.split("/")):
        return False
    disk_path = to_disk_path(repo_path)
    if any(_is_git_name(part) for part in disk_path.split("/")):
        return False
    return disk_path not in WRITER_FILES


def _is_git_name(disk_part: str) -> bool:
    # `git add` refuses `.git` spelled with invisible characters (HFS) or as its short name (NTFS);
    # refusing them here rejects the result instead of failing the commit.
    visible_part = "".join(char for char in disk_part if unicodedata.category(char) != "Cf")
    return visible_part.startswith(".git") or visible_part.rstrip(". ") == "git~1"


def is_writable_by(task_type: TaskType, repo_path: str) -> bool:
    """Return whether a result of `task_type` may propose a file at `repo_path`."""
    if not is_storable_path(repo_path):
        return False
    parts = to_disk_path(repo_path).split("/")
    if _is_respelled_reserved_folder(repo_path.split("/"), parts):
        return False
    if parts[0] == CONTRACT_FOLDER:
        return task_type is TaskType.INTAKE
    return not _is_controller_owned(parts)


def _is_respelled_reserved_folder(spelled_parts: list[str], parts: list[str]) -> bool:
    # Once tracked, `Directions/d1/` would refuse the controller's `directions/d1/protocol.json`.
    reserved_depth = 2 if parts[0] == DIRECTIONS_FOLDER else 1
    return parts[0] in RESERVED_FOLDERS and spelled_parts[:reserved_depth] != parts[:reserved_depth]


def _is_controller_owned(parts: list[str]) -> bool:
    if parts[0] in CONTROLLER_FILES or parts[0] in CONTROLLER_FOLDERS:
        return True
    if parts[0] != DIRECTIONS_FOLDER:
        return False
    # A file at `directions` or `directions/<id>` would block the folder the controller writes.
    return len(parts) <= 2 or parts[2].startswith(DIRECTION_CONTROLLER_PREFIXES)
