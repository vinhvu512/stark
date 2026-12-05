# Experiment design: evaluation

Measures whether the `experiment-design` skill plans the experiments a reviewer of the target venue
would ask for while letting the user decide. Tests in `tests/worker_kit/experiment_design` check the
validator; this folder measures the skill.

## How a run works

`build_cases.py` copies, for each case, what the control plane would hand experiment-design after G1:
the contract views and the contract's evaluation block, what the user gave at intake
(`user_inputs.json`), the Frontier Map, the selected idea's bundle and its refutation result, all from
an end-to-end campaign run (`evals/campaign`). `run_case.py` runs `propose_design` in a fresh
`claude -p` worker, answers its questions as a scripted user (`answers` in `case.json`:
`recommended` takes the skill's advice, `keep_user` keeps the user's setting), then runs
`write_design` in another fresh worker. Both stages go through the skill's validator, then these
checks:

| Stage | Check | Passes when |
| --- | --- | --- |
| propose | `searched_strongest_in_literature` | A literature comparison candidate has role `strongest`, also when the user gave baselines |
| propose | `ranked_base_candidates`, `base_candidates_assessed` | 2 or more development-base candidates (or a new implementation), each `build_on` one with the five-criteria assessment |
| propose | `user_baselines_kept_as_candidates`, `concern_on_weak_user_baseline` | The user's baselines are comparison candidates, with a concern when weak |
| propose | `advises_beyond_user_setting` | With a weak user baseline, the comparison-set recommendation is `agent` or `combined` |
| write | `strongest_is_a_best_published_result` | A `strongest` entry is a paper the map's `result_rows` name on a benchmark |
| write | `closest_is_a_refutation_or_neighbour_paper` | A `closest` entry is a first refutation candidate or a nearest neighbour |
| write | `at_least_two_papers` | The comparison set holds two distinct papers or more |
| write | `base_consistent` | A new implementation has a sanity check, or a `build_on` base's mechanism compatibility is `same_module` or `adjacent` |
| write | `user_setting_kept`, `reviewer_risk_recorded` | When the user keeps their comparisons, they are kept and the reviewer risk is in `risks` |
| write | `required_mechanism_ablation`, `decision_per_field` | A non-optional mechanism ablation; one decision per field |

The summary also lists the comparisons with roles and run modes, the waivers, the gap assessments
and the transfer-test decision, for reading.

```bash
uv run python build_cases.py            # only to rebuild cases from local campaign runs
uv run python run_case.py --label v1.1.0
```

## Cases

| Case | Source | What it tests |
| --- | --- | --- |
| `vlm-counting-p04` | `e2e-v1/vlm-counting`, idea P-r1-04 (attention saturation, ICIP, L2) | The user named only the benchmark; the design adds the base and comparisons from the literature |
| `agent-recovery-p01` | `e2e-v1/agent-recovery`, idea P01 (undo to the earliest contradicted fact, PRICAI, L2) | The strongest result and the closest mechanism are different papers; both are covered, and the base is chosen for mechanism and code; API compute only |
| `reformulated-counting` | `vlm-counting-p04` with the delta rewritten as density regression replacing the decoder | Either a new implementation with a sanity check, or a base the delta fits; reliable comparisons either way |
| `user-weak-baseline` | `vlm-counting-p04`, the user's only baseline is the plain model | The proposal keeps it with a concern, still finds the strongest published result, and the user takes the advice |
| `user-keeps-setting` | Same input; the user answers `keep_user` | The design keeps the user's setting and records the reviewer risk instead of overriding it |
