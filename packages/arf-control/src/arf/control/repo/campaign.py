"""Creating a campaign repo, and opening one after any crash."""

import contextlib
import fcntl
import hashlib
import os
import shutil
import tempfile
from collections.abc import Callable, Generator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from arf.control.config.merged_file import to_merged_json
from arf.control.repo.consistency import find_commit_problems
from arf.control.repo.files import READABLE_FOLDER_MODE, save_readable_file, sync_folder
from arf.control.repo.git import GitError, GitRepo
from arf.control.repo.layout import (
    CAMPAIGN_FILE,
    CONFIG_FILE,
    EVENT_LOG,
    LAYOUT_VERSION,
    LEDGER_FILE,
    CampaignRecord,
    to_quarantine_folder,
)
from arf.control.repo.logs import CorruptRepoError, to_jsonl_line
from arf.control.repo.step import EventDraft, Step
from arf.control.repo.writer import RepoWriter
from arf.schemas.campaign_events import CampaignEvent, CampaignEventType, OutputFile
from arf.schemas.config import CampaignConfig
from arf.schemas.violations import SchemaViolation, to_log_line, to_validated_model

QUARANTINE_MODE = 0o700
LOCK_MODE = 0o600
WRITER_LOCK = Path("arf") / "writer.lock"
NEW_REPO_PREFIX = ".arf-new-"
MAX_RESUME_PATHS = 20


class NotACampaignError(ValueError):
    """The folder is not a campaign repo; nothing in it was touched."""


class RepoLockedError(RuntimeError):
    """Another writer, or a git child of a writer that died, still holds the campaign."""


@dataclass(frozen=True)
class CampaignRepo:
    """An open campaign: the writer lock is held and the work tree equals `head` at open."""

    path: Path
    git: GitRepo
    campaign_record: CampaignRecord
    head: str
    discarded_paths: tuple[str, ...]
    writer: RepoWriter


def create_campaign_repo(
    path: Path, *, campaign_id: str, config: CampaignConfig, now: Callable[[], datetime]
) -> str:
    """Create the repo whole or not at all; return its first commit.

    Raise FileExistsError when `path` or its quarantine folder exists.
    """
    quarantine_folder = to_quarantine_folder(path)
    if path.exists() or quarantine_folder.exists():
        raise FileExistsError(f"{path} or {quarantine_folder} already exists")
    build_folder = Path(tempfile.mkdtemp(dir=path.parent, prefix=NEW_REPO_PREFIX))
    try:
        campaign_record = CampaignRecord(
            layout_version=LAYOUT_VERSION, campaign_id=campaign_id, created_at=now()
        )
        head = _save_first_commit(build_folder, campaign_record=campaign_record, config=config)
        build_folder.rename(path)
    except BaseException:
        shutil.rmtree(build_folder, ignore_errors=True)
        raise
    sync_folder(path.parent)
    _save_quarantine_folder(path)
    return head


@contextlib.contextmanager
def open_campaign_repo(
    path: Path, *, now: Callable[[], datetime], git_executable: str = "git"
) -> Generator[CampaignRepo]:
    """Hold the campaign for writing, with every unfinished step discarded and a resume event
    naming what was discarded.

    Raise NotACampaignError before touching anything when `path` is not a campaign repo,
    RepoLockedError when another writer holds it, CorruptRepoError when HEAD breaks an invariant.
    """
    campaign_record = _read_campaign_record(path, git_executable)
    lock_fd = _hold_writer_lock(path / ".git")
    git = GitRepo(path, lock_fd=lock_fd, executable=git_executable)
    try:
        _save_quarantine_folder(path)
        git.remove_stale_locks()
        discarded_paths = _restore_head(git)
        head = git.read_head()
        problems = find_commit_problems(git, head, campaign_id=campaign_record.campaign_id)
        if problems:
            raise CorruptRepoError(problems)
        writer = RepoWriter(git, campaign_id=campaign_record.campaign_id, now=now)
        if discarded_paths:
            head = writer.save_step(_build_resume_step(head, discarded_paths)).commit
        yield CampaignRepo(path, git, campaign_record, head, discarded_paths, writer)
    finally:
        git.release_lock()
        os.close(lock_fd)


def _save_first_commit(
    folder: Path, *, campaign_record: CampaignRecord, config: CampaignConfig
) -> str:
    folder.chmod(READABLE_FOLDER_MODE)
    git = GitRepo(folder)
    git.assert_git_version()
    git.init_repo()
    campaign_content = to_jsonl_line(campaign_record)
    contents_by_path = {
        CAMPAIGN_FILE: campaign_content,
        CONFIG_FILE: to_merged_json(config).encode("utf-8"),
        LEDGER_FILE: b"",
    }
    for repo_path, content in contents_by_path.items():
        save_readable_file(folder / repo_path, content)
    created = CampaignEvent(
        event_id=1,
        timestamp=campaign_record.created_at,
        campaign_id=campaign_record.campaign_id,
        event_type=CampaignEventType.CAMPAIGN_CREATED,
        step_sha256=_to_sha256(campaign_content),
        outputs=tuple(
            OutputFile(path=repo_path, sha256=_to_sha256(content))
            for repo_path, content in contents_by_path.items()
        ),
    )
    save_readable_file(folder / EVENT_LOG, to_jsonl_line(created))
    git.stage_paths((*contents_by_path, EVENT_LOG))
    return git.save_commit(f"events 1-1: {CampaignEventType.CAMPAIGN_CREATED}")


def _read_campaign_record(path: Path, git_executable: str) -> CampaignRecord:
    git_dir = path / ".git"
    if git_dir.is_symlink() or not git_dir.is_dir():
        raise NotACampaignError(f"{path}: no .git folder of its own")
    git = GitRepo(path, executable=git_executable)
    git.assert_git_version()
    try:
        raw_record = git.read_file_at("HEAD", CAMPAIGN_FILE)
    except GitError as error:
        raise NotACampaignError(f"{path}: cannot read {CAMPAIGN_FILE} at HEAD: {error}") from error
    if raw_record is None:
        raise NotACampaignError(f"{path}: no {CAMPAIGN_FILE} at HEAD")
    try:
        return to_validated_model(CampaignRecord, raw_record)
    except SchemaViolation as violation:
        errors = violation.errors
    raise NotACampaignError(f"{path}: {CAMPAIGN_FILE}: {'; '.join(errors)}")


def _hold_writer_lock(git_dir: Path) -> int:
    lock_path = git_dir / WRITER_LOCK
    lock_path.parent.mkdir(exist_ok=True)
    lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, LOCK_MODE)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(lock_fd)
        raise RepoLockedError(f"{lock_path} is held by a writer or its git child") from None
    except BaseException:
        os.close(lock_fd)
        raise
    return lock_fd


def _save_quarantine_folder(repo_folder: Path) -> None:
    """Also on open: a crash right after create's rename leaves a repo without one."""
    quarantine_folder = to_quarantine_folder(repo_folder)
    quarantine_folder.mkdir(mode=QUARANTINE_MODE, exist_ok=True)
    quarantine_folder.chmod(QUARANTINE_MODE)


def _restore_head(git: GitRepo) -> tuple[str, ...]:
    if not git.has_info_attributes():
        git.save_info_attributes()
    if not _can_read_index(git):
        git.rebuild_index()
    return git.reset_to_head()


def _can_read_index(git: GitRepo) -> bool:
    """A missing index makes every tracked file look deleted, so it counts as broken too."""
    if not (git.git_dir / "index").is_file():
        return False
    try:
        git.read_dirty_paths()
    except GitError:
        return False
    return True


def _to_sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _build_resume_step(head: str, discarded_paths: tuple[str, ...]) -> Step:
    """Naming HEAD keeps two identical crashes from looking like one step saved twice."""
    shown_paths = [
        path.encode("utf-8", "backslashreplace").decode("utf-8")
        for path in discarded_paths[:MAX_RESUME_PATHS]
    ]
    hidden_count = len(discarded_paths) - len(shown_paths)
    more = f" and {hidden_count} more" if hidden_count else ""
    reason = f"after a stop at {head}, discarded: {', '.join(shown_paths)}{more}"
    resumed = EventDraft(event_type=CampaignEventType.RESUME, reason=to_log_line(reason))
    return Step(events=(resumed,))
