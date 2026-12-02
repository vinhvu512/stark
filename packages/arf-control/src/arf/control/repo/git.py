"""Git for a campaign repo, called so that nothing outside this module can steer it."""

import os
import re
import subprocess
import unicodedata
from collections.abc import Sequence
from pathlib import Path

from arf.control.repo.files import save_readable_file
from arf.schemas.violations import to_log_line

MIN_GIT_VERSION = (2, 36)
GIT_TIMEOUT_SECONDS = 120.0
# Workers read the repo as another user, whatever umask the controller runs with.
GIT_UMASK = 0o022
INITIAL_BRANCH = "main"
# Repo-level config only: user, global and system config, hooks and attribute files never apply.
PINNED_SETTINGS = (
    "core.hooksPath=/dev/null",
    "core.fsmonitor=false",
    "commit.gpgsign=false",
    "user.name=ARF",
    "user.email=arf@invalid",
    "core.autocrlf=false",
    "core.excludesFile=/dev/null",
    "core.attributesFile=/dev/null",
    "core.precomposeUnicode=true",
    "core.quotepath=off",
    "core.fsync=committed,index",
    "core.fsyncMethod=fsync",
    "gc.auto=0",
    "maintenance.auto=false",
)
# Attributes in .git/info beat any in-tree .gitattributes: bytes are stored exactly as written.
INFO_ATTRIBUTES = b"* -text -eol -filter -ident -working-tree-encoding -diff -merge\n"
OBJECT_ID_PATTERN = re.compile(rb"[0-9a-f]{40}|[0-9a-f]{64}")


class GitError(RuntimeError):
    """A git call failed; the message is safe to log."""

    def __init__(self, command: str, exit_code: int, stderr: bytes) -> None:
        self.exit_code = exit_code
        first_line = stderr.decode("utf-8", "replace").strip().splitlines()[:1]
        super().__init__(to_log_line(f"git {command}: exit {exit_code}: {''.join(first_line)}"))


class GitRepo:
    """One work tree and its `.git` folder; `lock_fd` is handed to every git child."""

    def __init__(
        self, work_tree: Path, *, lock_fd: int | None = None, executable: str = "git"
    ) -> None:
        self.work_tree = work_tree.absolute()
        self.git_dir = self.work_tree / ".git"
        self._lock_fd = lock_fd
        self._executable = executable
        self._is_released = False

    def release_lock(self) -> None:
        """Forget the lock fd; later git calls raise, so a closed fd number is never reused."""
        self._is_released = True
        self._lock_fd = None

    def init_repo(self) -> None:
        """Create `.git` with no hook samples and the attributes that keep bytes as written."""
        self._read_git_output(
            ("init", "--quiet", "--template=", f"--initial-branch={INITIAL_BRANCH}"),
            needs_repo=False,
            target=self.work_tree,
        )
        self.save_info_attributes()

    def save_info_attributes(self) -> None:
        save_readable_file(self.git_dir / "info" / "attributes", INFO_ATTRIBUTES)

    def has_info_attributes(self) -> bool:
        attributes_path = self.git_dir / "info" / "attributes"
        return attributes_path.is_file() and attributes_path.read_bytes() == INFO_ATTRIBUTES

    def stage_paths(self, paths: tuple[str, ...]) -> None:
        """Stage exactly `paths`; they reach git on stdin, so no argument limit applies.

        Raise ValueError for a path not in NFC: git would store another spelling than the one given.
        """
        not_nfc = [path for path in paths if unicodedata.normalize("NFC", path) != path]
        if not_nfc:
            raise ValueError(f"paths not in NFC: {not_nfc!r}")
        pathspecs = b"\0".join(path.encode("utf-8") for path in paths)
        self._read_git_output(
            ("add", "--force", "--pathspec-from-file=-", "--pathspec-file-nul"), stdin=pathspecs
        )

    def find_unstaged_paths(self, paths: Sequence[str]) -> list[str]:
        """Return each of `paths` the index does not hold under exactly that spelling."""
        listing = self._read_git_output(("ls-files", "-z", "--full-name"))
        staged_paths = {_to_path_text(path) for path in listing.split(b"\0") if path}
        return [path for path in paths if path not in staged_paths]

    def save_commit(self, message: str) -> str:
        self._read_git_output(("commit", "--quiet", "--no-verify", "--message", message))
        return self.read_head()

    def read_head(self) -> str:
        return self._read_git_output(("rev-parse", "--verify", "HEAD^{commit}")).decode().strip()

    def read_commit_ids(self) -> tuple[str, ...]:
        """Return HEAD's first-parent history, oldest commit first."""
        listing = self._read_git_output(("rev-list", "--reverse", "--first-parent", "HEAD"))
        return tuple(listing.decode().split())

    def read_file_at(self, commit: str, path: str) -> bytes | None:
        """Return the file's bytes at `commit`, or None when it holds no such file."""
        if "\n" in path:
            raise ValueError("path: a newline cannot name a repo file")
        try:
            object_id = self._read_git_output(
                ("rev-parse", "--verify", "--quiet", "--end-of-options", f"{commit}:{path}")
            ).strip()
        except GitError as error:
            if error.exit_code == 1:
                return None
            raise
        if not OBJECT_ID_PATTERN.fullmatch(object_id):
            return None
        answer = self._read_git_output(("cat-file", "--batch"), stdin=object_id + b"\n")
        header, _, content = answer.partition(b"\n")
        object_type, size = header.split(b" ")[1:3]
        return content[: int(size)] if object_type == b"blob" else None

    def read_tracked_paths(self, commit: str) -> frozenset[str]:
        listing = self._read_git_output(
            ("ls-tree", "-r", "-z", "--name-only", "--full-tree", commit)
        )
        return frozenset(_to_path_text(path) for path in listing.split(b"\0") if path)

    def read_dirty_paths(self) -> tuple[str, ...]:
        """Return every path that differs from HEAD in the index or work tree, ignored ones too."""
        listing = self._read_git_output(
            (
                "status",
                "--porcelain=v1",
                "-z",
                "--untracked-files=all",
                "--ignored=matching",
                "--no-renames",
            )
        )
        paths = (_to_path_text(entry[3:]).rstrip("/") for entry in listing.split(b"\0") if entry)
        return tuple(dict.fromkeys(paths))

    def reset_to_head(self) -> tuple[str, ...]:
        """Make the index and work tree equal HEAD; return the paths that were discarded."""
        dirty_paths = self.read_dirty_paths()
        if dirty_paths:
            self._read_git_output(("reset", "--hard", "--quiet", "HEAD"))
        # Always: status never lists an empty folder, which would block a later file there.
        # -x: a campaign has no legitimate ignore rule, so an ignored file is a leftover too.
        self._read_git_output(("clean", "-ffdx", "--quiet"))
        return dirty_paths

    def remove_stale_locks(self) -> None:
        """Remove lock files a killed git left; safe only while the writer lock is held."""
        for stale_lock in [*self.git_dir.glob("*.lock"), *(self.git_dir / "refs").rglob("*.lock")]:
            stale_lock.unlink(missing_ok=True)

    def rebuild_index(self) -> None:
        """Replace an index that git cannot read with one built from HEAD, stat data included."""
        (self.git_dir / "index").unlink(missing_ok=True)
        self._read_git_output(("reset", "--mixed", "--quiet", "HEAD"))

    def read_git_version(self) -> tuple[int, int]:
        version_text = self._read_git_output(("--version",), needs_repo=False).decode()
        found = re.search(r"(\d+)\.(\d+)", version_text)
        if found is None:
            raise GitError("--version", 0, b"no version number in the output")
        return int(found.group(1)), int(found.group(2))

    def assert_git_version(self) -> None:
        version = self.read_git_version()
        if version < MIN_GIT_VERSION:
            raise GitError("--version", 0, f"{version} is older than {MIN_GIT_VERSION}".encode())

    def _read_git_output(
        self,
        arguments: tuple[str, ...],
        *,
        stdin: bytes | None = None,
        needs_repo: bool = True,
        target: Path | None = None,
    ) -> bytes:
        if self._is_released:
            raise RuntimeError("the campaign repo was closed; open it again to use git")
        command = [self._executable, *self._build_location(needs_repo), "--literal-pathspecs"]
        for setting in PINNED_SETTINGS:
            command += ["-c", setting]
        command += [*arguments, *([str(target)] if target is not None else [])]
        try:
            completed = subprocess.run(
                command,
                input=stdin,
                # From a folder inside the work tree, git reads pathspecs relative to it.
                cwd=self.work_tree if needs_repo else None,
                capture_output=True,
                env=self._build_environment(),
                timeout=GIT_TIMEOUT_SECONDS,
                pass_fds=() if self._lock_fd is None else (self._lock_fd,),
                umask=GIT_UMASK,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise GitError(arguments[0], -1, b"timed out") from error
        if completed.returncode != 0:
            raise GitError(arguments[0], completed.returncode, completed.stderr)
        return completed.stdout

    def _build_location(self, needs_repo: bool) -> list[str]:
        # `git -C` in a folder without .git walks up and would use an enclosing repo.
        if not needs_repo:
            return []
        return [f"--git-dir={self.git_dir}", f"--work-tree={self.work_tree}"]

    def _build_environment(self) -> dict[str, str]:
        """Built from nothing, so inherited GIT_* variables and ~/.config/git never apply."""
        no_home = str(self.git_dir / "arf" / "no-home")
        return {
            "PATH": os.environ.get("PATH", os.defpath),
            "HOME": no_home,
            "XDG_CONFIG_HOME": no_home,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_TERMINAL_PROMPT": "0",
            "LC_ALL": "C",
        }


def _to_path_text(raw_path: bytes) -> str:
    """A name that is not UTF-8 (possible on Linux) is still reported and cleaned, not fatal."""
    return raw_path.decode("utf-8", "surrogateescape")
