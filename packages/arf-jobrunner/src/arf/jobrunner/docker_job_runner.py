"""Training jobs as one Docker container each on a GPU machine, with state kept in job folders.

Every call reads the state back from the machine, so a job runner in a new process carries on
where the last one stopped. Only a definite answer from the machine changes a job's state.
"""

import datetime
import json
import os
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import cast

from pydantic import TypeAdapter, ValidationError

from arf.evaluator.scores import MAX_SCORES_BYTES
from arf.jobrunner.code_upload import build_code_archive
from arf.jobrunner.docker_command import (
    LABEL_PREFIX,
    EvaluatorRun,
    build_container_name,
    build_evaluator_container_name,
    build_evaluator_run_command,
    build_run_command,
)
from arf.jobrunner.evaluator_run import (
    EvaluatorSnapshot,
    assert_files_unchanged,
    assert_scorable,
    build_attempt_name,
    get_attempt_folder,
    to_attempt_name,
    to_evaluator_snapshot,
    to_job_scores,
    to_scores_path,
)
from arf.jobrunner.job_end import (
    ContainerFacts,
    StartedJob,
    build_report,
    to_ended_status,
    to_job_end,
    to_latest_end,
    to_report_status,
    to_running_status,
)
from arf.jobrunner.job_folder import JobFolder, build_job_folder
from arf.jobrunner.job_server import JobServer
from arf.jobrunner.job_state import SpecFile, StartedFile
from arf.jobrunner.server_shell import ServerCommandError, ServerShell
from arf.jobrunner.settings import EvaluatorSettings, JobRunnerSettings
from arf.schemas.job_runner import (
    JobConflictError,
    JobStartError,
    NoFreeGpuError,
    ScoringError,
    UnknownJobError,
    UnreadableJobError,
)
from arf.schemas.jobs import (
    CampaignJobs,
    JobId,
    JobReport,
    JobScores,
    JobSpec,
    JobState,
    JobStatus,
)

JOB_ID_ADAPTER: TypeAdapter[str] = TypeAdapter(JobId)
CHECKED_LABELS = ("root", "job_id", "campaign_id")


class DockerJobRunner:
    def __init__(self, settings: JobRunnerSettings, *, shell: ServerShell | None = None) -> None:
        self.settings = settings
        server_shell = shell or ServerShell(ssh_host=settings.ssh_host, environment=os.environ)
        self.server = JobServer(server_shell, settings)

    def start_job(self, spec: JobSpec, *, code_folder: Path) -> JobStatus:
        with _assert_readable_state(spec.job_id):
            return self._start_job(spec, code_folder)

    def read_job_status(self, job_id: str) -> JobStatus:
        with _assert_readable_state(job_id):
            return self._read_status(job_id)

    def cancel_job(self, job_id: str) -> JobStatus:
        with _assert_readable_state(job_id):
            return self._cancel_job(job_id)

    def find_job_report(self, job_id: str) -> JobReport | None:
        with _assert_readable_state(job_id):
            return self._find_job_report(job_id)

    def read_campaign_jobs(self, campaign_id: str) -> CampaignJobs:
        """Jobs that never got a container are left out: they have no status yet."""
        with _assert_readable_state(campaign_id):
            return self._read_campaign_jobs(campaign_id)

    def read_evaluator_hash(self) -> str:
        with _assert_readable_state("evaluator"):
            return self._save_snapshot().evaluator_hash

    def score_job(self, job_id: str) -> JobScores:
        with _assert_readable_state(job_id):
            return self._score_job(job_id)

    def read_job_scores(self, job_id: str) -> tuple[JobScores, ...]:
        with _assert_readable_state(job_id):
            folder = self._get_folder(job_id)
            self._get_spec_file(folder)
            stored_scores = self.server.read_job_scores(folder.path)
            return tuple(JobScores.model_validate_json(stored) for stored in stored_scores)

    def _score_job(self, job_id: str) -> JobScores:
        report = self._find_job_report(job_id)
        if report is None:
            raise ScoringError(f"job {job_id} is still running")
        assert_scorable(report)
        folder = self._get_folder(job_id)
        trees = (
            self.server.read_stored_tree(folder.checkpoints),
            self.server.read_stored_tree(folder.outputs),
        )
        assert_files_unchanged(report, trees)
        snapshot = self._save_snapshot()
        stored = self.server.find_file(to_scores_path(folder, snapshot.evaluator_hash))
        if stored is not None:
            return JobScores.model_validate_json(stored)
        return self._save_evaluator_scores(report, folder, snapshot)

    def _get_evaluator(self) -> EvaluatorSettings:
        if self.settings.evaluator is None:
            raise ScoringError("no evaluator is configured")
        return self.settings.evaluator

    def _save_snapshot(self) -> EvaluatorSnapshot:
        evaluator = self._get_evaluator()
        try:
            tree = self.server.save_evaluator_snapshot(evaluator)
        except ServerCommandError as error:
            raise ScoringError(f"evaluator snapshot failed: {error.reason}") from None
        return to_evaluator_snapshot(tree, evaluator)

    def _save_evaluator_scores(
        self, report: JobReport, folder: JobFolder, snapshot: EvaluatorSnapshot
    ) -> JobScores:
        """Join the version's scoring container or start one, wait, then keep its scores once."""
        evaluator = self._get_evaluator()
        name = build_evaluator_container_name(self.settings, report.job_id, snapshot.evaluator_hash)
        attempt_name = self._post_evaluator_attempt(report, folder, snapshot)
        attempt = get_attempt_folder(folder, attempt_name)
        wait_seconds = evaluator.max_wall_seconds + self.settings.stop_grace_seconds + 60
        exit_code = self.server.wait_container(name, timeout=wait_seconds)
        if exit_code is None:
            return self._get_stored_scores(folder, snapshot)
        self.server.save_new_file(f"{attempt}/log.txt", self.server.read_logs(name))
        # The container goes only once the outcome is kept: after a lost SSH call a retry joins
        # it and reads the same scores, instead of running the evaluator again.
        try:
            job_scores = self._read_attempt_scores(report, attempt, snapshot, exit_code)
        except ScoringError:
            self.server.remove_container(name)
            raise
        self.server.save_new_file(
            to_scores_path(folder, snapshot.evaluator_hash), job_scores.model_dump_json().encode()
        )
        self.server.remove_container(name)
        return self._get_stored_scores(folder, snapshot)

    def _read_attempt_scores(
        self, report: JobReport, attempt: str, snapshot: EvaluatorSnapshot, exit_code: int
    ) -> JobScores:
        """The scores an ended attempt wrote; raise ScoringError on a failed run or bad output."""
        if exit_code != 0:
            raise ScoringError(f"evaluator exited with {exit_code}; its log is {attempt}/log.txt")
        content = self.server.find_capped_file(f"{attempt}/out/scores.json", MAX_SCORES_BYTES)
        return to_job_scores(
            report,
            content,
            evaluator_hash=snapshot.evaluator_hash,
            scored_at=self.server.read_server_time(),
        )

    def _post_evaluator_attempt(
        self, report: JobReport, folder: JobFolder, snapshot: EvaluatorSnapshot
    ) -> str:
        """Start this version's scoring container, or join the one running; return its attempt."""
        name = build_evaluator_container_name(self.settings, report.job_id, snapshot.evaluator_hash)
        facts = self.server.find_container(name)
        if facts is None:
            return self._start_evaluator(report, folder, snapshot)
        return to_attempt_name(facts.labels, root_tag=self.settings.root_tag, job_id=report.job_id)

    def _start_evaluator(
        self, report: JobReport, folder: JobFolder, snapshot: EvaluatorSnapshot
    ) -> str:
        """Start a scoring container in a new attempt folder; return the attempt's name."""
        evaluator = self._get_evaluator()
        if not self.server.has_image(evaluator.image):
            raise ScoringError(f"image {evaluator.image} is not on the server")
        attempt_name = build_attempt_name(snapshot.evaluator_hash)
        attempt = get_attempt_folder(folder, attempt_name)
        self.server.save_attempt_folder(attempt)
        evaluator_run = EvaluatorRun(
            job_id=report.job_id,
            evaluator_hash=snapshot.evaluator_hash,
            attempt_name=attempt_name,
            snapshot=snapshot.path,
            checkpoints=folder.checkpoints,
            outputs=folder.outputs,
            scores=f"{attempt}/out",
        )
        command = build_evaluator_run_command(
            evaluator_run,
            settings=self.settings,
            evaluator=evaluator,
            gpu_indices=self._resolve_free_gpus(evaluator.gpu_count),
            account_ids=self._read_account_ids(),
        )
        try:
            self.server.shell.post_command(command)
        except ServerCommandError as error:
            return self._resolve_failed_evaluator_run(report, snapshot, error)
        return attempt_name

    def _resolve_failed_evaluator_run(
        self, report: JobReport, snapshot: EvaluatorSnapshot, error: ServerCommandError
    ) -> str:
        """A name clash means another call started this version's run: join its attempt."""
        name = build_evaluator_container_name(self.settings, report.job_id, snapshot.evaluator_hash)
        facts = self.server.find_container(name)
        if facts is None:
            raise ScoringError(f"docker run of the evaluator failed: {error.reason}")
        return to_attempt_name(facts.labels, root_tag=self.settings.root_tag, job_id=report.job_id)

    def _get_stored_scores(self, folder: JobFolder, snapshot: EvaluatorSnapshot) -> JobScores:
        stored = self.server.find_file(to_scores_path(folder, snapshot.evaluator_hash))
        if stored is None:
            raise ScoringError(
                "another call ended this scoring run first; repeat to read its scores"
            )
        return JobScores.model_validate_json(stored)

    def _start_job(self, spec: JobSpec, code_folder: Path) -> JobStatus:
        archive = build_code_archive(code_folder)
        spec_file = SpecFile(spec=spec, code_sha256=archive.sha256)
        folder = build_job_folder(self.settings.storage_root, spec.job_id)
        self._assert_same_spec(folder, spec_file)
        if self.server.find_file(folder.started) is not None:
            return self._read_status(spec.job_id)
        found = self._find_started_container(spec, folder)
        if found is not None:
            return found
        self._assert_resumable(spec)
        gpu_indices = self._resolve_free_gpus(spec.gpu_count)
        if not self.server.has_image(spec.image):
            raise JobStartError(f"image {spec.image} is not on the server")
        self.server.save_job_folder(folder)
        if not self.server.save_new_file(folder.spec, spec_file.model_dump_json().encode()):
            self._assert_same_spec(folder, spec_file)
        self.server.save_code(folder, archive.sha256, archive.tar_bytes)
        return self._start_container(spec_file, folder, gpu_indices)

    def _read_status(self, job_id: str) -> JobStatus:
        folder = self._get_folder(job_id)
        report = self._find_report(folder)
        if report is not None:
            self.server.remove_container(self._to_name(job_id))
            return to_report_status(report)
        spec = self._get_spec_file(folder).spec
        facts = self.server.find_container(self._to_name(job_id))
        started = self._find_started(folder)
        if started is None:
            return self._resolve_unrecorded(spec, folder, facts)
        if facts is None:
            return self._resolve_missing(spec, folder, _to_started_job(started))
        self._assert_own_container(spec, facts)
        if facts.container_id != started.container_id:
            raise JobConflictError(f"container of job {job_id} is not the one it started in")
        return self._resolve_present(spec, folder, _to_started_job(started), facts)

    def _cancel_job(self, job_id: str) -> JobStatus:
        status = self._read_status(job_id)
        if status.state is not JobState.RUNNING:
            return status
        folder = self._get_folder(job_id)
        self.server.save_mark(folder.cancel_requested)
        self.server.stop_container(self._to_name(job_id))
        return self._read_status(job_id)

    def _find_job_report(self, job_id: str) -> JobReport | None:
        if self._read_status(job_id).state is JobState.RUNNING:
            return None
        report = self._find_report(self._get_folder(job_id))
        if report is None:
            raise UnknownJobError(f"job {job_id} ended without a report")
        return report

    def _read_campaign_jobs(self, campaign_id: str) -> CampaignJobs:
        """Docker is asked before the folders, so a job ending in between is never lost."""
        now = self.server.read_server_time()
        containers = {
            facts.labels.get(f"{LABEL_PREFIX}job_id", ""): facts
            for facts in self.server.read_campaign_containers(self.settings.root_tag, campaign_id)
        }
        campaign_folders = self.server.read_campaign_folders(campaign_id)
        grace = self.settings.stop_grace_seconds
        statuses: list[JobStatus] = []
        unreadable = [str(job_id) for job_id in cast(list[object], campaign_folders["unreadable"])]
        for entry in cast(list[Mapping[str, object]], campaign_folders["jobs"]):
            try:
                status = _to_listed_status(entry, containers, now=now, grace_seconds=grace)
            except (ValidationError, KeyError, ValueError):
                unreadable.append(str(entry["job_id"]))
                continue
            if status is not None:
                statuses.append(status)
        return CampaignJobs(statuses=tuple(statuses), unreadable_job_ids=tuple(unreadable))

    def _start_container(
        self, spec_file: SpecFile, folder: JobFolder, gpu_indices: tuple[int, ...]
    ) -> JobStatus:
        spec = spec_file.spec
        command = build_run_command(
            spec,
            settings=self.settings,
            gpu_indices=gpu_indices,
            account_ids=self._read_account_ids(),
            code_sha256=spec_file.code_sha256,
        )
        try:
            self.server.shell.post_command(command)
        except ServerCommandError as error:
            return self._resolve_failed_run(spec, folder, error)
        found = self._find_started_container(spec, folder)
        if found is not None:
            return found
        if self.server.find_file(folder.started) is not None:
            return self._read_status(spec.job_id)
        raise JobStartError(f"container of job {spec.job_id} vanished right after it started")

    def _resolve_failed_run(
        self, spec: JobSpec, folder: JobFolder, error: ServerCommandError
    ) -> JobStatus:
        """A name clash or a run that got as far as starting counts as started."""
        found = self._find_started_container(spec, folder)
        if found is not None:
            return found
        raise JobStartError(f"docker run failed: {error.reason}")

    def _find_started_container(self, spec: JobSpec, folder: JobFolder) -> JobStatus | None:
        """Record a container this job already has; one that never started is removed."""
        name = self._to_name(spec.job_id)
        facts = self.server.find_container(name)
        if facts is None:
            return None
        self._assert_own_container(spec, facts)
        if facts.started_at is None:
            self.server.remove_container(name)
            return None
        started = StartedFile(
            container_id=facts.container_id,
            gpu_indices=facts.gpu_indices,
            started_at=facts.started_at,
        )
        self.server.save_new_file(folder.started, started.model_dump_json().encode())
        return self._read_status(spec.job_id)

    def _assert_own_container(self, spec: JobSpec, facts: ContainerFacts) -> None:
        expected = {"root": self.settings.root_tag, "job_id": spec.job_id}
        expected["campaign_id"] = spec.campaign_id
        for name in CHECKED_LABELS:
            if facts.labels.get(f"{LABEL_PREFIX}{name}") != expected[name]:
                raise JobConflictError(f"container of job {spec.job_id} belongs to another job")

    def _assert_same_spec(self, folder: JobFolder, spec_file: SpecFile) -> None:
        stored = self.server.find_file(folder.spec)
        if stored is not None and SpecFile.model_validate_json(stored) != spec_file:
            job_id = spec_file.spec.job_id
            raise JobConflictError(f"job {job_id} was started with another spec or other code")

    def _assert_resumable(self, spec: JobSpec) -> None:
        if spec.resume_from_job_id is None:
            return
        source = build_job_folder(self.settings.storage_root, spec.resume_from_job_id)
        report = self._find_report(source)
        if report is None or report.campaign_id != spec.campaign_id or not report.checkpoints:
            raise JobStartError(
                f"job {spec.resume_from_job_id} is not a finished job of campaign "
                f"{spec.campaign_id} with checkpoints"
            )

    def _resolve_free_gpus(self, gpu_count: int) -> tuple[int, ...]:
        if gpu_count == 0:
            return ()
        busy = self.server.read_busy_gpus()
        free = [index for index in self.settings.gpu_indices if index not in busy]
        if len(free) < gpu_count:
            raise NoFreeGpuError(f"{gpu_count} GPUs asked for, {len(free)} free")
        return tuple(free[:gpu_count])

    def _read_account_ids(self) -> tuple[int, int]:
        uid, gid = self.server.read_account_ids()
        if uid == 0:
            raise JobStartError("the server account is root; jobs never run as root")
        return uid, gid

    def _resolve_unrecorded(
        self, spec: JobSpec, folder: JobFolder, facts: ContainerFacts | None
    ) -> JobStatus:
        """No `started.json`: a start died before recording; a started container is recorded."""
        if facts is not None and facts.started_at is not None:
            found = self._find_started_container(spec, folder)
            if found is not None:
                return found
        raise UnknownJobError(f"job {spec.job_id} never started; call start_job again")

    def _resolve_missing(self, spec: JobSpec, folder: JobFolder, started: StartedJob) -> JobStatus:
        """The daemon said the container is gone: lost, unless another process just reported."""
        report = self._find_report(folder)
        if report is not None:
            return to_report_status(report)
        return to_report_status(self._save_report(spec, folder, started, None))

    def _resolve_present(
        self, spec: JobSpec, folder: JobFolder, started: StartedJob, facts: ContainerFacts
    ) -> JobStatus:
        if not facts.is_running:
            return to_report_status(self._save_report(spec, folder, started, facts))
        latest_end = to_latest_end(spec, started, self.settings.stop_grace_seconds)
        if self.server.read_server_time() < latest_end:
            return to_running_status(spec, started)
        self.server.save_new_file(folder.wall_limit_killed, b"")
        name = self._to_name(spec.job_id)
        self.server.kill_container(name)
        return to_report_status(
            self._save_report(spec, folder, started, self.server.find_container(name))
        )

    def _save_report(
        self,
        spec: JobSpec,
        folder: JobFolder,
        started: StartedJob,
        facts: ContainerFacts | None,
    ) -> JobReport:
        """Logs, hashes, then the report once; the first report written wins."""
        name = self._to_name(spec.job_id)
        log = b"" if facts is None else self.server.read_logs(name)
        now = self.server.read_server_time()
        if facts is None:
            now = min(now, to_latest_end(spec, started, self.settings.stop_grace_seconds))
        self.server.save_new_file(folder.log, log)
        trees = (
            self.server.read_stored_tree(folder.checkpoints),
            self.server.read_stored_tree(folder.outputs),
        )
        end = to_job_end(
            facts,
            now=now,
            cancel_requested_at=self.server.find_mark_time(folder.cancel_requested),
            is_wall_limit_killed=self.server.find_file(folder.wall_limit_killed) is not None,
        )
        report = build_report(spec, started=started, end=end, trees=trees)
        if not self.server.save_new_file(folder.report, report.model_dump_json().encode()):
            report = self._get_report(folder)
        self.server.remove_container(name)
        return report

    def _get_folder(self, job_id: str) -> JobFolder:
        try:
            JOB_ID_ADAPTER.validate_python(job_id)
        except ValidationError:
            raise UnknownJobError(f"{job_id!r} is not a job id") from None
        return build_job_folder(self.settings.storage_root, job_id)

    def _get_spec_file(self, folder: JobFolder) -> SpecFile:
        stored = self.server.find_file(folder.spec)
        if stored is None:
            raise UnknownJobError(f"no job at {folder.path}")
        return SpecFile.model_validate_json(stored)

    def _find_started(self, folder: JobFolder) -> StartedFile | None:
        stored = self.server.find_file(folder.started)
        return None if stored is None else StartedFile.model_validate_json(stored)

    def _find_report(self, folder: JobFolder) -> JobReport | None:
        stored = self.server.find_file(folder.report)
        return None if stored is None else JobReport.model_validate_json(stored)

    def _get_report(self, folder: JobFolder) -> JobReport:
        report = self._find_report(folder)
        if report is None:
            raise UnknownJobError(f"report of {folder.path} vanished after it was written")
        return report

    def _to_name(self, job_id: str) -> str:
        return build_container_name(self.settings, job_id)


@contextmanager
def _assert_readable_state(subject: str) -> Generator[None]:
    """A damaged state file or an unexpected answer from Docker is still a JobRunnerError."""
    try:
        yield
    except (ValueError, KeyError) as error:
        first_line = str(error).splitlines()[0] if str(error) else ""
        raise UnreadableJobError(f"{subject}: {type(error).__name__}: {first_line}") from error


def _to_started_job(started: StartedFile) -> StartedJob:
    return StartedJob(gpu_indices=started.gpu_indices, started_at=started.started_at)


def _to_listed_status(
    entry: Mapping[str, object],
    containers: Mapping[str, ContainerFacts],
    *,
    now: datetime.datetime,
    grace_seconds: int,
) -> JobStatus | None:
    """A status from the listed state files and container, without writing anything."""
    if entry["report"] is not None:
        return to_report_status(JobReport.model_validate_json(json.dumps(entry["report"])))
    if entry["started"] is None:
        return None
    spec = SpecFile.model_validate_json(json.dumps(entry["spec"])).spec
    started = _to_started_job(StartedFile.model_validate_json(json.dumps(entry["started"])))
    facts = containers.get(spec.job_id)
    is_started_after_listing = facts is None and started.started_at >= now
    if is_started_after_listing or (facts is not None and facts.is_running):
        return to_running_status(spec, started)
    end = to_job_end(
        facts,
        now=min(now, to_latest_end(spec, started, grace_seconds)),
        cancel_requested_at=_to_optional_time(entry["cancel_requested_at"]),
        is_wall_limit_killed=bool(entry["wall_limit_killed"]),
    )
    return to_ended_status(spec, started=started, end=end)


def _to_optional_time(text: object) -> datetime.datetime | None:
    return None if text is None else datetime.datetime.fromisoformat(str(text))
