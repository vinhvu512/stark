# Job runner

Dec 5, 2026

`arf.jobrunner` starts, polls and cancels training jobs on the GPU server, keeps their checkpoints, and
writes a `JobReport` (`arf.schemas.jobs`) when each one ends. It runs in the controller's process and
reaches the server over SSH. The interface it implements is `arf.schemas.job_runner.JobRunner`;
`DockerJobRunner` is the one implementation.

What it does not do:

- **No queue.** The Scheduler decides when a job may start. A start that finds too few free GPUs raises
  `NoFreeGpuError` instead of waiting. Starts of GPU jobs must not run at the same time: two at once can
  both see a GPU free and bind it, so the Scheduler starts them one after another.
- **Scoring blocks.** `score_job` runs the configured evaluator on a finished job and waits for it; see
  [Evaluator](./evaluator.md). There is no scoring queue.
- **No disk quota.** Jobs share the server's disk, and nothing deletes old jobs yet.
- **No cost accounting.** A report holds `gpu_hours`, but nothing adds it to a campaign's `Cost` yet.

## A job

One job is one rootful Docker container, named `arf-job-<root tag>-<job id>`. The root tag is the first 12
hex digits of the SHA-256 of `storage_root`, so two runners with different storage roots never touch each
other's containers. Labels on the container record the job id, campaign and GPUs.

The job's files live in `<storage_root>/jobs/<job id>/`:

| Path | Written by | Holds |
| --- | --- | --- |
| `spec.json` | the start, once | the `JobSpec` and the SHA-256 of the uploaded code |
| `code-<sha256>/` | the start, once | the code folder, unpacked; never replaced |
| `started.json` | the start, once | container id, GPU indices, start time |
| `checkpoints/`, `outputs/` | the job | whatever it saves |
| `cancel_requested` | a cancel, once | the server's time of the first cancel |
| `wall_limit_killed` | the runner, once | marks a job the runner killed one grace period past its wall limit |
| `log.txt` | the end, once | the container's stdout, then its stderr, as Docker's log driver kept them: the last `log_bytes` or so |
| `report.json` | the end, once | the `JobReport` |
| `scoring/<attempt>/` | each scoring attempt, once | `out/`, mounted at `/scores`, and `log.txt`, the evaluator's log |
| `scores-<evaluator hash>.json` | a scoring, once | the `JobScores` that evaluator gave |

Evaluator snapshots go in `<storage_root>/evaluators/<tree digest>/`, read-only, one per evaluator
version. Every state file is written once: it is written to a temporary file and linked into place, and the first
writer wins. Two controllers polling the same job therefore return the same report.

Inside the container:

| Mount | Access | Source |
| --- | --- | --- |
| `/code` | read-only | `code-<sha256>/`; the working folder |
| `/checkpoints` | read-write | the job's `checkpoints/` |
| `/outputs` | read-write | the job's `outputs/` |
| `/resume` | read-only | the checkpoints of `resume_from_job_id`, when set; same campaign only |
| `/data` | read-only | `data_root`, when set. Every job can read it, so holdout data never goes there |

The container runs as the server account's uid, never root, with no network, a read-only root file
system, every capability dropped, `no-new-privileges`, and limits on memory, CPUs, processes, `/dev/shm`
and `/tmp`. Images must be pinned by digest and already on the server: the runner never pulls. The runner replaces
the image's entrypoint with `timeout`, which enforces `max_wall_seconds` even while the controller is
down, so an image's own entrypoint never runs: put everything the job needs in `command`. A job
with `gpu_count` 0 sees no GPU.

## Start, poll, cancel, restart

- **Start** packs the code folder (links and special files are refused), records `spec.json`, uploads the
  code, picks free GPUs and runs the container. Starting the same spec again returns the same job; a
  different spec under the same id raises `JobConflictError`. A start interrupted after `docker run` is
  finished by the next start of the same spec.
- **Poll** (`read_job_status`) asks Docker. When the container has ended it copies the log, hashes
  `checkpoints/` and `outputs/`, writes `report.json` and removes the container.
- **Cancel** records `cancel_requested`, then stops the container: SIGTERM, and SIGKILL after
  `stop_grace_seconds`. A job that saves a checkpoint on SIGTERM keeps it. Once recorded, the cancel
  stands: a cancel that raised `ServerUnreachableError` may already be recorded, so repeat it until it
  answers.
- **Restart.** Jobs are containers, not children of the controller, so they keep running when the
  controller dies. A new controller with the same settings finds them through their files and labels.
  `live-restore` on the server keeps them running when Docker itself restarts.

End states:

| State | When |
| --- | --- |
| `cancelled` | a cancel came before the job ended, whatever its exit code |
| `succeeded` | exit code 0 |
| `failed` | wall limit reached (exit 124, a kill at or past the limit, or the runner's kill one grace period past it); out of memory; the container never started; any other exit code |
| `lost` | Docker answered that the container does not exist before the runner saw it end |

A `lost` job ends at the server's time, but no later than its wall limit plus one grace period, so its
`gpu_hours` stay bounded.

Only a definite answer changes a job's state. When SSH fails, times out, or Docker does not answer,
the runner raises `ServerUnreachableError` and decides nothing from it; a start or cancel may still have
taken effect, so the caller repeats the same call. A job is recorded as `lost` only when the
daemon itself says the container is gone.

## Server setup

Done once on the GPU server (Ubuntu 24.04, NVIDIA driver installed) by someone with sudo:

```bash
# Docker Engine from Docker's apt repository, and the NVIDIA Container Toolkit
sudo apt-get install -y docker-ce docker-ce-cli containerd.io nvidia-container-toolkit
sudo nvidia-ctk runtime configure --runtime=docker
# keep containers running across a daemon restart
sudo python3 -c 'import json,pathlib; p=pathlib.Path("/etc/docker/daemon.json"); c=json.loads(p.read_text()) if p.exists() else {}; c["live-restore"]=True; p.write_text(json.dumps(c, indent=2))'
sudo systemctl restart docker
sudo usermod -aG docker "$(id -un)"
mkdir -p <storage-root>
```

Check from the controller machine:

```bash
ssh <gpu-host> 'id -nG; docker version --format "{{.Server.Version}}"; docker info --format "{{.LiveRestoreEnabled}}"'
ssh <gpu-host> 'docker pull python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016'
ssh <gpu-host> 'docker run --rm --gpus device=0 --env NVIDIA_DRIVER_CAPABILITIES=compute,utility python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 nvidia-smi -L'
```

`id -nG` must list `docker` and live-restore must print `true`. If your SSH config multiplexes connections
(`ControlMaster`), close the old one with `ssh -O exit <gpu-host>` after joining the group: a reused
connection keeps the groups it started with, and Docker answers "permission denied".

**The server account is shared.** Anyone who logs in as that account is root-equivalent through the
`docker` group and can rewrite checkpoints and reports after they are hashed. The hashes catch
accidental change, not tampering by people on that account.

## Settings

`JobRunnerSettings` (`arf.jobrunner.settings`). Paths are on the GPU server.

| Setting | Default | Meaning |
| --- | --- | --- |
| `ssh_host` | required | SSH host; `None` runs everything on this machine |
| `storage_root` | required | where job folders go |
| `gpu_indices` | required | the GPUs jobs may use |
| `data_root` | none | read-only data mounted at `/data`; must not overlap `storage_root` |
| `memory_bytes` | 16 GiB | memory, with no extra swap |
| `cpus` | 8 | CPUs |
| `pids` | 1024 | processes |
| `shm_bytes`, `tmp_bytes` | 2 GiB, 1 GiB | `/dev/shm` and `/tmp` |
| `log_bytes` | 50 MiB | log kept per job |
| `stop_grace_seconds` | 30 | time between SIGTERM and SIGKILL, on cancel and at the wall limit |
| `finalize_timeout_seconds` | 1800 | time allowed to copy the log and to hash each folder when a job ends; the hashing on the server stops at it too |
| `hash_max_files`, `hash_max_bytes` | 10 000, 200 GiB | caps on hashing, for each of `checkpoints/` and `outputs/`; files past them are counted in the report, not hashed. Once `hash_max_files` are hashed, or `hash_max_files` + 1000 entries skipped, the rest are only counted |
| `docker_path`, `python_path` | `/usr/bin/docker`, `/usr/bin/python3` | programs on the server |
| `evaluator` | none | the evaluator `score_job` runs; without it, scoring raises `ScoringError` |
| `evaluator.folder`, `.image`, `.command` | required | the evaluator folder (must not overlap `storage_root` or `data_root`), its image by digest, its command |
| `evaluator.gpu_count`, `.max_wall_seconds` | 0, 3600 | GPUs and wall time for one scoring |
| `evaluator.max_files`, `.max_bytes` | 100 000, 200 GiB | caps on the evaluator folder; a folder past them cannot be hashed |
| `evaluator.hash_timeout_seconds` | 3600 | time allowed to hash and copy the folder |

`read_evaluator_hash` returns the hash of the configured evaluator, `score_job` scores a succeeded job, and
`read_job_scores` returns every `JobScores` stored for a job. An evaluator container carries the labels
`arf.kind=evaluator`, `arf.root`, `arf.job_id`, `arf.attempt` and `arf.gpus`. Its GPUs count as busy for
`start_job`, so `start_job` and `score_job` must not overlap.

## Tests

```bash
uv run pytest tests/jobrunner                      # fakes only; no Docker
ARF_DOCKER_TESTS=1 uv run pytest tests/jobrunner   # real containers on this machine
ARF_DOCKER_TESTS=1 ARF_JOB_HOST=<gpu-host> \
  ARF_JOB_STORAGE_ROOT=<storage-root>/test-runs uv run pytest tests/jobrunner
```

The Docker tests need the pinned `python:3.12-slim` image pulled where they run. The last command runs
them on the GPU server over SSH, plus one test that needs its GPU. Each test gets its own folder under
`ARF_JOB_STORAGE_ROOT` and removes only containers labelled with its own root, so real jobs on the
server are untouched. Run both Docker commands after changing `arf.jobrunner`.
