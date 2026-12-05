# Output records

The result's shape belongs to `arf.schemas` (`arf.result.search-step.v1`); until it matches, use these
names and add none. `scripts/validate_result.py` checks every rule marked (V).

| Field | Meaning |
| --- | --- |
| `step_type` | `reproduce`, `draft`, `repair`, `improve` or `ablate` (V) |
| `protocol_ref` | `protocol.json`; its fields are in `protocol.md` (V) |
| `protocol_commit` | The commit hash of `.arf/protocol.json` in the checkout (V unless stopped before coding) |
| `diff_ref` | `change.diff`: the unified diff against the protocol commit (V unless stopped before coding) |
| `search_space_additions` | `{name, default, range, scale}` per new hyperparameter (V) |
| `debug_run` | `{job_id, reached_schema, mechanism_printed, est_full_time_h}`; `mechanism_printed` is not required for `reproduce` (V when a run happened) |
| `failure_class` | `none`, `infrastructure`, `implementation` or `answer` (V) |
| `attempts` | `{n, kind: patch\|reimplementation, error}`; at most 2 patches and 1 reimplementation (V) |
| `job_ids` | Real runs submitted (V when `failure_class` is `none`) |
| `instrument_parent` | `{needed, reason}`; `reason` required when `needed` (V) |
| `reproduction` | `reproduce` only: `{target_kind: development_base\|comparison, source: repository\|reimplementation, repo_url, commit, paper_id, published_quote, setting_differences}` (V) |
| `draft_origin` | `draft` only: `base`, `new_implementation` or `transfer`; checked against the design with `--design` (V) |
| `sanity_check` | `new_implementation` drafts: how the new code was shown correct, with the debug or real run that shows it (V) |
| `transfer_of` | `transfer` drafts: `{step_id, change, component_kind}` of the step whose change is applied; the protocol's `change` and `component_kind` must match (V) |
| `ablation` | `ablate` only: `{id, method: switch\|revert\|replace, reverted_commits[], validity: {kind, observed, passed, debug_job_id}}`; the id is a planned ablation of the design, the kind is the design's; runs only when `passed`; no `search_space_additions`; `revert` lists only the group's commits (V) |
| `exploratory_notes` | Each starts with `EXPLORATORY:` (V) |
| `stop_reason` | `null`, `no_structural_change`, `over_budget`, `could_not_implement`, `plan_or_environment_suspect`, `infrastructure`, `baseline_unavailable`, `component_stalled`, `ablation_invalid` (V) |

No field may hold a metric value (V): keys such as `score`, `accuracy`, `loss`, `metric_value` are
refused. Scores come from the job runner with the evaluator's hash. The one exception is the baseline's
`published_quote`, a quoted sentence from the paper, never a number you measured.
