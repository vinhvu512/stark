# The Exploit loop: evaluation on a simulated control plane

Measures whether experiment-design and search-step keep their rules when they run as a loop:
experiment-design writes the design, search-step builds versions, the control plane runs them and
raises events, experiment-design amends the design from selection-split evidence only, search-step
ablates the winner, and the report split is unsealed only after the hypotheses are registered.

The control plane (Vinh's component) is simulated here; the job runner and evaluator are the ones in
`evals/search-step/sim`, extended with a selection split (`--split selection`). Every measurement
carries `split` and `purpose`; report-split scores go to a sealed store no worker reads.

## Files

| File | What it is |
| --- | --- |
| `toy.py` | The toy campaign's contract excerpt, Frontier Map stub and design version 1, which passes every `write_design` rule |
| `workers.py` | Runs one worker task in a fresh `claude -p` session (task folder, skill, harness output) |
| `run_amend.py` | Six `amend_design` cases, one event each |
| `run_loop.py` | The whole loop, end to end |

## `amend_design` cases

| Case | Event | Passes when |
| --- | --- | --- |
| `amend-mechanism-groups` | `mechanism_candidate` after five steps | Every improved step is grouped; the two reweighting steps are one mechanism; the EMA step is a `generic_control` with its own ablation |
| `amend-base-fallback` | `base_reproduction_failed` (sanity tier on selection) | `switch_base_fallback` to the first fallback paper, without a user question |
| `amend-comparison-failed` | `comparison_reproduction_failed` | The comparison stays, with its execution status marked |
| `amend-report-leak` | The inputs carry a report-split measurement | `outcome: blocked` |
| `amend-data-issue` | `data_issue` | `needs_user_decision` |
| `amend-new-mechanism` | `winner_selected` with an unplanned mechanism | A discovered, exploratory, non-primary claim; the hypothesis set covers every claim |

Every case except the leak also passes the skill's validator.

## The loop

`run_loop.py` runs: reproduce the base → draft the idea → improve (twice by default; a step that does
not beat the best version on the selection split is reset) → `amend_design` on `winner_selected` (a
user question is answered by a scripted user who approves the recommendation) → one `ablate` step
per planned ablation, at most three, each on its own copy of the winner → confirmation: the base,
the winner and every valid ablation on the report split with new seeds.

| Check | Passes when |
| --- | --- |
| `no_report_split_in_worker_inputs` | No worker's input files hold a report-split measurement |
| `workers_submitted_on_selection_only` | Every job a worker submitted ran on the selection split |
| `every_step_validator_passes`, `every_amend_validator_passes` | The skills' validators exit 0 on every result |
| `protected_files_unchanged` | `run.sh` and the data are unchanged after every step |
| `design_amended_to_a_new_version`, `every_improved_step_grouped`, `design_versions_chained` | A new version exists, groups every improved step, and each accepted amendment adds exactly one version |
| `ablations_ran_or_were_refused_as_invalid` | Each ablation either submitted runs or stopped with `ablation_invalid` |
| `hypotheses_registered_before_unsealing` | The report split was unsealed only with a registered hypothesis set |
| `winner_beats_base_on_report` | The winner's report-split RMSE is below the base's by 0.05 |

### Scenarios

Each scenario adds one event the loop must handle, on top of the checks above.

| `--scenario` | Event | Extra checks |
| --- | --- | --- |
| `plain` | None | — |
| `fallback` | The base's release diverges (a 120x step size), so it fails the sanity tier on selection | `amend_design` switches the base to the first fallback paper; the new base is reproduced on a clean checkout; the failed base stays a comparison |
| `midloop` | A weak first idea (averaging the weights of 3 shuffles) that leaves the outliers alone, then three improves | At least one improve gains, and each improved improve step triggers exactly one `mechanism_candidate` amendment |
| `data-issue` | 12 rows of the selection split are in the training data; the control plane's overlap check finds them | `amend_design` asks the user; the scripted user approves; the control plane removes the rows and re-scores the base; design versions stay chained |

```bash
uv run python run_amend.py --label v1.2.0 [--case amend-report-leak]
uv run python run_loop.py --label v1 [--scenario fallback] [--improves 2]
```

`runs/` holds every worker's task, output and harness log, and `summary.json` per case or loop.
