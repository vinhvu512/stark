"""What the control plane and the workers call to run training jobs, whatever runs them."""

from pathlib import Path
from typing import Protocol

from arf.schemas.jobs import CampaignJobs, JobReport, JobScores, JobSpec, JobStatus


class JobRunnerError(Exception):
    """Every failure of a job runner is one of these, so a caller can catch it by type."""


class UnknownJobError(JobRunnerError):
    """No job by that id, or a job whose start never got as far as its container."""


class JobConflictError(JobRunnerError):
    """The job id is taken by another spec, other code or another job runner's container."""


class NoFreeGpuError(JobRunnerError):
    """Fewer free GPUs than the job asks for; the job runner never waits for one."""


class JobStartError(JobRunnerError):
    """The job could not start: a missing image, a bad resume source, Docker refused it."""


class UnreadableJobError(JobRunnerError):
    """A job's state files or Docker's answer about it cannot be read; a person must look."""


class ScoringError(JobRunnerError):
    """The job could not be scored: no evaluator configured, a job that did not succeed or whose
    files are not those its report lists, or an evaluator that failed or broke its output contract.
    """


class ServerUnreachableError(JobRunnerError):
    """The GPU machine or its Docker did not answer, so nothing was decided from it.

    A start or cancel may still have taken effect before the answer was lost: repeat the same
    call until it answers.
    """


class JobRunner(Protocol):
    def start_job(self, spec: JobSpec, *, code_folder: Path) -> JobStatus:
        """Upload `code_folder` and start the job; return its status.

        Safe to repeat with the same spec and code, also after a start that died half-way.
        Calls that start GPU containers (this one and `score_job`) must not overlap: two at once
        can both see a GPU free and bind it.
        """
        ...

    def read_job_status(self, job_id: str) -> JobStatus:
        """Return the job's status; a job that ended gets its report written on the way.

        A job is `lost` only when the machine answered that its container is gone.
        """
        ...

    def cancel_job(self, job_id: str) -> JobStatus:
        """Stop a running job, letting it save a checkpoint; a job that ended is left as it is.

        Once recorded, the cancel makes the job `cancelled` whatever its exit code. A cancel that
        raised ServerUnreachableError may already be recorded, so repeat it until it answers.
        """
        ...

    def find_job_report(self, job_id: str) -> JobReport | None:
        """Return the job's report, or None while it runs."""
        ...

    def read_campaign_jobs(self, campaign_id: str) -> CampaignJobs:
        """Return the status of every job of the campaign; writes nothing, ends nothing."""
        ...

    def read_evaluator_hash(self) -> str:
        """Return the hash of the configured evaluator as it is now: files, image and command.

        Hashing saves the read-only snapshot of that version on the server, if none exists yet.
        """
        ...

    def score_job(self, job_id: str) -> JobScores:
        """Score a succeeded job with the evaluator as it is now; return the stored scores.

        Safe to repeat: scores are kept per evaluator hash, and a repeat joins a scoring run in
        progress. Must not overlap with another call that starts GPU containers.
        """
        ...

    def read_job_scores(self, job_id: str) -> tuple[JobScores, ...]:
        """Return every stored score of the job, one per evaluator hash; writes nothing."""
        ...
