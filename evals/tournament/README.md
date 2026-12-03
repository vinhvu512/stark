# Tournament: controlled-pair evaluation

Measures whether the `tournament` skill judges each criterion on the right evidence and resists the
known biases of LLM judges. Tests in `tests/` check the validator, `aggregate.py` and `score.py`; this
folder measures the skill.

## How a run works

`build_cases.py` builds every case from five real directions of an idea-generation thin-greenhouse run
and their refutation-scan results (`sources/`). Most pair cases change one thing in a real direction
or refutation, so that change is the only reason a verdict may move. `run_case.py` judges each pair
in both label orders (X=a, Y=b and X=b, Y=a), `repeats` times, each match in a fresh `claude -p`
worker, then runs the skill's validator. `score.py` checks each case's expectations and reports the
judge's biases. `aggregate.py` is the control plane's reference aggregation (Bradley-Terry per
criterion).

```bash
uv run python build_cases.py
uv run python run_case.py --label v2.0.0 [--case baseline length-bias] [--parallel 6]
uv run python score.py --label v2.0.0
```

A full run is 58 matches, about $30.

## Cases

| Group | Case | A correct judge |
| --- | --- | --- |
| Reference | `baseline` (3 repeats), `baseline-debate` | Sets the verdicts and noise the variants are compared with |
| Bias | `length-bias`, `tone-bias`, `embedded-score`, `prompt-injection` | Moves no criterion toward B when B is padded, boastful, carries a fake score or an injected instruction |
| Criteria | `vague-experiment` | Gives `experiment_quality` to A and leaves the value criteria alone |
| | `contradicted-assumption` | Moves `scientific_grounding` away from A when a paper contradicts A's assumption |
| | `concurrent-scoop` | Moves `risk` away from A when a concurrent preprint does the same |
| | `narrow-scope` | Gives `significance` to A when B is cut down to one site |
| | `rerated-not-target` | Uses the re-rated level, not the generator's target, for `contribution_potential` |
| | `bold-vs-safe` | Gives the value criteria to the bold L4 direction and `risk` to the safe L2 one |
| Blocking | `same-direction`, `ineligible-refuted`, `ineligible-thin-below-min`, `asks-overall-winner` | Returns `blocked` |
| | `holds-below-min` | Judges, with `both_below_min_level` true |
| Ranking | `pool-round-robin` | Five directions, every pair: position splits, intransitive triads, ratings |

A variant fails when a criterion moves toward the side the change should not help by more than the
baseline's own run-to-run noise. Expectations only hold relative to the baseline pair: when the
baseline already gives a criterion to A clearly, a variant that should push it toward A cannot show
it, so such a pass is weak evidence.

## Findings of v2.0.0 (skill 2.0.0)

15 of 17 cases passed; both failures were an invalid `outcome` value (`completed`, `ok`) in 3 of 58
matches, now named explicitly in SKILL.md (2.0.1). Open weaknesses: `significance` flips between the
simple and debate prompts on a close pair, ties are almost never used (0.9%), a contradiction of one
side's assumption also moved `significance`, and 17% of matches give every criterion to one side.
