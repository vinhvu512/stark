# Ablating one mechanism (`step_type: ablate`)

An ablation answers one question: does the gain disappear when the mechanism is removed or replaced,
everything else equal? experiment-design wrote the question before the runs (`ablations[]`, with a
`claim_id`, a `mechanism_target`, an `intervention`, a `validity_check`, the `expected_observation`
and an `interpretation_rule`). You implement it on the winner's code and prove the intervention did
what it says before any real run. An ablation that does not remove its mechanism gives a wrong
conclusion with full confidence, so it is never submitted.

## Inputs

| Input | What you take from it |
| --- | --- |
| `ablation` | The design's entry: id, intervention, validity check |
| `mechanism_group` | The ledger steps and commits that built the mechanism; several commits may form one mechanism |
| `parent_version` | The winner's checkout |
| `search_space` | The tuned values in force; they stay as they are (`protocol.ablation_tuning: inherit_winner`) |

## Procedure

1. **Protocol** (`protocol.md`): `change: "ablate <id>: <intervention>"`, the target's
   `component_kind`, `prediction` = the ablation's `expected_observation`, and `held_fixed` naming
   the tuned values. Commit it before any code change, as for every step.
2. **Implement, in this order of preference** (`ablation.method`):

   | `method` | When | How |
   | --- | --- | --- |
   | `switch` | The mechanism already has an off switch in config | Flip that key only. This is the one step where a literal-only diff is right; `check_diff.py --ablation` allows it on the declared key and refuses any other key |
   | `revert` | The mechanism came from commits of its group | `git revert --no-commit` those commits only, then fix what no longer fits; list them in `reverted_commits` |
   | `replace` | The intervention replaces the mechanism (a same-size control, a plain loss) | Build the declared replacement and nothing else |

   Never add hyperparameters, re-tune, or "fix" anything else: any other change makes the ablation
   measure two things.
3. **Validity before submission.** Run the debug run and evaluate the design's `validity_check` on it:

   | `kind` | What you show in `validity.observed` |
   | --- | --- |
   | `component_inactive` | The instrumented counter or the bypass path: the module did not run, or its output is the declared null |
   | `mechanism_shift` | The mechanism reading against the winner's, in the declared direction, by at least the threshold |
   | `replacement_matched` | Parameter count and compute of the replacement against the original, within the tolerance |
   | `structural` | The diff or config line that proves the intervention |

   The standard is the one the design declared for this intervention; nothing requires a return to
   the parent's level. Passed: submit with the contract's seeds. Not passed: stop with
   `stop_reason: "ablation_invalid"`, the observation, and no jobs; experiment-design revises the
   ablation.
   An intervention that changes nothing on the winner (the control is already at the value the
   ablation would set, the switch is already off) cannot remove a mechanism: stop with
   `ablation_invalid` too, before any debug run, and say what was already in place.
4. **Check the diff** with `scripts/check_diff.py --ablation <file>`, where the file holds
   `{method, switch_key, files}` (`files`: the group's files for `revert` and `replace`).

## Not your call

Whether the ablation supports the claim: the `interpretation_rule` is applied by result-analysis to
the evaluator's scores. Ablation steps do not enter the no-repeat or stall rules (`ledger.md`).
