# Evaluator

Dec 5, 2026

The evaluator is the code that scores a finished training job. A score is worth trusting only if the code
that produced it did not change during the campaign. ARF therefore fingerprints the evaluator, locks that
fingerprint when the person approves G0, and flags every score that does not carry it.

Three packages share the work:

- `arf.evaluator` computes the hash and owns the output contract. It is pure code with no I/O.
- `arf.jobrunner` takes a verified snapshot of the evaluator, runs it in its own container, and stores the
  scores.
- `arf.control.repo` writes the lock and checks every saved result against it.

The control plane never computes the hash itself. It asks the job runner through the `JobRunner` interface
(`read_evaluator_hash`, `read_job_scores`) and hands plain values to the campaign repo.

## The hash

`calculate_evaluator_hash` returns the SHA-256 of this canonical JSON: sorted keys, no spaces, ASCII.

```json
{"format": 1, "image": "<image@sha256:…>", "command": ["python3", "evaluate.py"],
 "files": [["<path>", "<sha256>", <is_executable>], …]}
```

`files` lists every file of the evaluator folder, sorted by path. Changing any of these changes the hash:
- one byte of code, data or config;
- an execute bit;
- a file's name;
- the image;
- the command.

An empty folder or a path listed twice raises `ValueError`.

## The evaluator folder

The operator configures the evaluator in `JobRunnerSettings.evaluator` (see [Job runner](./job-runner.md)).
Neither a job spec nor a worker can choose it. The folder holds regular files and folders only: a link, a
socket or a file past the caps makes the hash fail with `ScoringError`. The folder must not overlap
`storage_root` or `data_root`.

Inside its container the evaluator sees these mounts:

| Mount | Access | Source |
| --- | --- | --- |
| `/evaluator` | read-only | the verified snapshot; the working folder |
| `/checkpoints` | read-only | the job's `checkpoints/` |
| `/outputs` | read-only | the job's `outputs/` |
| `/scores` | read-write | a fresh folder for this attempt |

It must write `/scores/scores.json`, at most 1 MiB:

```json
{"scores": [{"metric": "mse", "score": 0.125}]}
```

The file must hold at least one score, metrics must be unique, and scores must be finite. A link in place
of the file is refused. A non-zero exit, a missing file or a broken contract raises `ScoringError`, and no
scores are stored.

**Job files are untrusted input.** A job writes its own checkpoints, so the evaluator must read them as
data: JSON, safetensors, or `torch.load(weights_only=True)`. It must never unpickle them, because
unpickling runs the job's code inside the trust zone.

The sample evaluator in `tests/evaluator/sample_evaluator/` scores a linear model in `model.json` by mean
squared error on `data/test.csv`.

## The snapshot

What runs is what was hashed. On every hash or score, the job runner:
1. hashes the configured folder in place;
2. copies it to `<storage_root>/evaluators/<tree digest>/`, a name taken from the copy's own hash;
3. makes the copy read-only, keeping each file's execute bit.

An existing snapshot is hashed again before use. One whose content no longer matches its name is refused
with "changed after it was made". A copy left behind by a crash is removed once it is older than
`hash_timeout_seconds`. The container mounts the snapshot, never the configured folder.

## Scoring a job

`score_job(job_id)` first checks the job:

- The job must have succeeded.
- Its report must list no skipped or unlisted files, which rules out a link the job planted.
- `checkpoints/` and `outputs/` must hash exactly as the report says.

Any other case raises `ScoringError` before an evaluator starts. The runner then:

1. returns the stored scores if this evaluator has already scored the job;
2. otherwise starts a detached container, labelled `arf.kind=evaluator`, with its own attempt folder
   `scoring/<attempt>/`;
3. waits for the container to end, up to the evaluator's `max_wall_seconds` plus one grace period and a
   minute;
4. keeps its log in `scoring/<attempt>/log.txt`;
5. stores the result in the job folder as `scores-<evaluator hash>.json`, holding the `JobScores`, and
   writes it only once;
6. removes the container, but only once the outcome is kept, so a retry after a lost SSH call joins it
   instead of running the evaluator again.

A retried `score_job` joins a container that is still running instead of starting a second one. The
evaluator runs with the same isolation as a job: no network, a read-only root, no capabilities, and the
server account's uid. Its GPUs carry the `arf.gpus` label, so `start_job` counts them as busy. Calls that
start GPU containers, `start_job` and `score_job`, must not run at the same time.

`JobScores.scored_files_sha256` is the digest of the file listing the evaluator scored. It ties a score to
the exact checkpoint files.

## The lock

When the person approves G0, the gate must save `build_evaluator_lock_step(read_evaluator_hash())`; the
G0 gate itself is not built yet. That step
writes `state/evaluator-lock.json` and a `gate` event with stage `g0`, step `evaluator_lock`, and the lock
file in its outputs.

- **Written once, by G0.** A step that rewrites the lock with other bytes, or writes it without the G0
  `evaluator_lock` event naming those bytes, raises `StepRefusedError`. Saving the same lock again writes
  nothing.
- **Checked at open.** Opening a campaign fails with `CorruptRepoError` when the lock at HEAD is not one a
  G0 `evaluator_lock` event wrote with those exact bytes.
- No worker can write `state/`.

## Checking every score

`RepoWriter.save_result(task, result, session, stored_scores=…)` takes the job runner's stored scores,
keyed by run id. The caller reads them with `read_job_scores` for every run in the result. An accepted
result keeps all of its measurements. When any measurement fails the check, the same commit adds one
`score_flagged` event, a child of the `result_accepted` event, which names each flagged run. The reason
lists the causes in this order:

| Cause | Reason |
| --- | --- |
| No evaluator is locked yet, for example a resource probe scored during Intake | `scored before any evaluator hash was locked` |
| The score carries another evaluator's hash | `scored by evaluator <12 chars> but <12 chars> is locked` |
| The job runner never stored this exact score for this run, campaign, metric and evaluator, for example a worker that made it up or copied another job's | `scores the job runner did not produce: <run ids>` |

A score is judged by the lock in force when it entered the repo. Saving the very same result again after
the lock writes nothing, and the first flag stands. A rejected result stores no scores and gets no flag.

`find_repo_problems` re-derives the first two causes from each stored `result.json` and the lock at that
commit. It reports a score left unflagged and a flag that names no score of its result. The third cause
depends on scores kept outside the repo, so the audit cannot check it.

## Not done yet

- **No holdout evaluator.** A second evaluator with holdout data would need a second lock.
- **Scoring blocks the caller** until the evaluator ends or reaches its wall limit; there is no queue.
- **No quota on `/scores`.** The evaluator can fill the disk while it runs.
- **A run is not tied to its task.** A worker can still report a run of its own campaign that another
  task started. The `fidelity_level` and `seed` of a measurement are not checked either: `JobScores` holds
  neither.
- **`save_step` is not checked.** Only `save_result` flags scores. A controller step that writes a
  `result_accepted` event by hand skips the check, and the audit sees only the lock-based causes.
- **No reaper.** If the caller dies while an evaluator runs and nobody calls `score_job` again, the
  container stops at its wall limit and stays as an exited container. It holds no GPU; remove it by hand.
- **One server account.** The evaluator and the jobs run under the same uid. File modes keep the snapshot
  read-only, but they do not stop that account from changing the modes back.
