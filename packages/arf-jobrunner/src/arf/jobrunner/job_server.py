"""Typed reads and writes on the GPU machine: the job folder through the helper, and Docker."""

import datetime
import json
from collections.abc import Sequence
from pathlib import Path
from typing import cast

from arf.jobrunner import server_files
from arf.jobrunner.docker_command import EVALUATOR_KIND, JOB_KIND, LABEL_PREFIX
from arf.jobrunner.job_end import ContainerFacts, StoredTree, to_container_facts, to_stored_tree
from arf.jobrunner.job_folder import JobFolder, to_code_folder, to_storage_path
from arf.jobrunner.server_shell import ServerCommandError, ServerShell, is_missing_container
from arf.jobrunner.settings import EvaluatorSettings, JobRunnerSettings
from arf.schemas.job_runner import ScoringError

HELPER_SOURCE = Path(server_files.__file__).read_text(encoding="utf-8")
MISSING_IMAGE_TEXT = "no such image"
NOT_RUNNING_TEXT = "is not running"
REMOVAL_IN_PROGRESS_TEXT = "is already in progress"
WAIT_TIMEOUT_SECONDS = 120
# The slowest link a code upload is given time for.
UPLOAD_BYTES_PER_SECOND = 256 * 2**10
EVALUATORS_FOLDER = "evaluators"


class JobServer:
    def __init__(self, shell: ServerShell, settings: JobRunnerSettings) -> None:
        self.shell = shell
        self.settings = settings

    def post_server_operation(
        self, operation: str, *operands: str, stdin: bytes | None = None, timeout: float = 60
    ) -> bytes:
        argv = [self.settings.python_path, "-I", "-c", HELPER_SOURCE, operation, *operands]
        return self.shell.post_command(argv, stdin=stdin, timeout=timeout).stdout

    def post_docker(self, *arguments: str, timeout: float = 60) -> bytes:
        argv = [self.settings.docker_path, *arguments]
        return self.shell.post_command(argv, timeout=timeout).stdout

    def find_file(self, path: str) -> bytes | None:
        try:
            return self.post_server_operation("read-file", path)
        except ServerCommandError as error:
            if error.exit_code == server_files.MISSING_FILE_EXIT_CODE:
                return None
            raise

    def save_new_file(self, path: str, payload: bytes) -> bool:
        """Return whether this call wrote the file; False means another writer got there first."""
        return self.post_server_operation("write-once", path, stdin=payload) == b"created"

    def save_mark(self, path: str) -> datetime.datetime:
        """Create the marker holding the server's time unless it exists; return its time."""
        return datetime.datetime.fromisoformat(self.post_server_operation("mark", path).decode())

    def find_mark_time(self, path: str) -> datetime.datetime | None:
        content = self.find_file(path)
        return None if content is None else datetime.datetime.fromisoformat(content.decode())

    def read_server_time(self) -> datetime.datetime:
        return datetime.datetime.fromisoformat(self.post_server_operation("server-time").decode())

    def read_account_ids(self) -> tuple[int, int]:
        uid, gid = self.post_server_operation("account-ids").decode().split()
        return int(uid), int(gid)

    def save_job_folder(self, folder: JobFolder) -> None:
        self.post_server_operation("make-job-folder", folder.path, "700")

    def save_code(self, folder: JobFolder, code_sha256: str, tar_bytes: bytes) -> None:
        timeout = 60 + len(tar_bytes) / UPLOAD_BYTES_PER_SECOND
        target = to_code_folder(folder, code_sha256)
        self.post_server_operation("save-code", target, stdin=tar_bytes, timeout=timeout)

    def read_stored_tree(self, folder_path: str) -> StoredTree:
        """Hash a folder of the job under the size caps; paths come back relative to the root."""
        root = self.settings.storage_root
        hashed = self.post_server_operation(
            "hash-tree",
            folder_path,
            str(self.settings.hash_max_files),
            str(self.settings.hash_max_bytes),
            str(self.settings.finalize_timeout_seconds),
            timeout=self.settings.finalize_timeout_seconds,
        )
        tree = cast(dict[str, object], json.loads(hashed))
        return to_stored_tree(tree, folder_path=to_storage_path(root, folder_path))

    def save_evaluator_snapshot(self, evaluator: EvaluatorSettings) -> dict[str, object]:
        """Hash the evaluator and copy it to a read-only snapshot unless one holds that version.

        Returns the helper's answer: the snapshot's path, files and tree digest.
        """
        snapshots = f"{self.settings.storage_root}/{EVALUATORS_FOLDER}"
        answer = self.post_server_operation(
            "snapshot-evaluator",
            evaluator.folder,
            snapshots,
            str(evaluator.max_files),
            str(evaluator.max_bytes),
            str(evaluator.hash_timeout_seconds),
            timeout=evaluator.hash_timeout_seconds + 60,
        )
        return cast(dict[str, object], json.loads(answer))

    def save_attempt_folder(self, path: str) -> None:
        self.post_server_operation("make-attempt-folder", path)

    def find_capped_file(self, path: str, max_bytes: int) -> bytes | None:
        """The file, or None when missing; raise ScoringError for a link, a special or big file."""
        try:
            return self.post_server_operation("read-capped-file", path, str(max_bytes))
        except ServerCommandError as error:
            if error.exit_code == server_files.MISSING_FILE_EXIT_CODE:
                return None
            if error.exit_code == server_files.REFUSED_FILE_EXIT_CODE:
                raise ScoringError(
                    f"{path}: a link, not a regular file or over {max_bytes} bytes"
                ) from None
            raise

    def read_job_scores(self, job_folder_path: str) -> list[str]:
        answer = self.post_server_operation("read-job-scores", job_folder_path)
        return cast(list[str], json.loads(answer))

    def read_campaign_folders(self, campaign_id: str) -> dict[str, object]:
        listing = self.post_server_operation("list-jobs", self.settings.storage_root, campaign_id)
        return cast(dict[str, object], json.loads(listing))

    def find_container(self, name: str) -> ContainerFacts | None:
        """None only when the daemon answered that the container does not exist."""
        try:
            inspected = self.post_docker("container", "inspect", name)
        except ServerCommandError as error:
            if is_missing_container(error):
                return None
            raise
        return to_container_facts(cast(list[dict[str, object]], json.loads(inspected))[0])

    def read_campaign_containers(self, root_tag: str, campaign_id: str) -> list[ContainerFacts]:
        """One inspect per container: another process may remove one after it is listed."""
        ids = self.post_docker(
            "ps",
            "--all",
            "--quiet",
            "--no-trunc",
            "--filter",
            f"label={LABEL_PREFIX}root={root_tag}",
            "--filter",
            f"label={LABEL_PREFIX}campaign_id={campaign_id}",
        ).split()
        containers = [self.find_container(item.decode()) for item in ids]
        return [facts for facts in containers if facts is not None]

    def read_busy_gpus(self) -> set[int]:
        """GPUs bound to any job or evaluator on this daemon, whatever its storage root."""
        listings = [self._read_gpu_labels(kind) for kind in (JOB_KIND, EVALUATOR_KIND)]
        return {
            int(index)
            for listing in listings
            for line in listing.split()
            for index in line.split(",")
            if index
        }

    def _read_gpu_labels(self, kind: str) -> str:
        return self.post_docker(
            "ps",
            "--filter",
            f"label={LABEL_PREFIX}kind={kind}",
            "--format",
            f'{{{{.Label "{LABEL_PREFIX}gpus"}}}}',
        ).decode()

    def has_image(self, image: str) -> bool:
        try:
            self.post_docker("image", "inspect", "--format", "{{.Id}}", image)
        except ServerCommandError as error:
            if MISSING_IMAGE_TEXT in error.reason.lower():
                return False
            raise
        return True

    def read_logs(self, name: str) -> bytes:
        """Its stdout, then its stderr, as kept by the log driver; empty when another process
        removed the container after it ended.
        """
        argv = [self.settings.docker_path, "logs", name]
        try:
            output = self.shell.post_command(argv, timeout=self.settings.finalize_timeout_seconds)
        except ServerCommandError as error:
            if is_missing_container(error):
                return b""
            raise
        return output.stdout + output.stderr.encode()

    def stop_container(self, name: str) -> None:
        grace = self.settings.stop_grace_seconds
        self._post_ignoring_missing(("stop", "--time", str(grace), name), timeout=grace + 60)

    def kill_container(self, name: str) -> None:
        self._post_ignoring_missing(("kill", name), timeout=60)
        self._post_ignoring_missing(("wait", name), timeout=WAIT_TIMEOUT_SECONDS)

    def wait_container(self, name: str, *, timeout: float) -> int | None:
        """Wait for the container to end and return its exit code; None when it does not exist."""
        try:
            return int(self.post_docker("wait", name, timeout=timeout).decode().strip())
        except ServerCommandError as error:
            if is_missing_container(error):
                return None
            raise

    def remove_container(self, name: str) -> None:
        self._post_ignoring_missing(("rm", "--volumes", name), timeout=60)

    def _post_ignoring_missing(self, arguments: Sequence[str], *, timeout: float) -> None:
        """A container that is gone, stopped or being removed needs nothing more."""
        try:
            self.post_docker(*arguments, timeout=timeout)
        except ServerCommandError as error:
            reason = error.reason.lower()
            is_done = NOT_RUNNING_TEXT in reason or REMOVAL_IN_PROGRESS_TEXT in reason
            if not (is_done or is_missing_container(error)):
                raise
