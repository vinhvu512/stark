# Claims, anti-claim and minimum convincing evidence

"Every experiment must defend a claim ... If it does not change a reviewer belief, cut it" (ARIS
`/experiment-plan`). Start from what the paper would say, then plan only the runs that support or
refute it.

## Claims (`claims[]`, at most 2 primary)

| Field | Meaning |
| --- | --- |
| `id` | `C1`, `C2` |
| `kind` | `primary` (the mechanism-level contribution) or `supporting` (a property the primary needs, e.g. it holds on a second benchmark) |
| `statement` | One sentence a reviewer could check, built from the bundle's hypothesis and the refutation result's `surviving_delta`; never stronger than the re-rated level allows |
| `mechanism` | The quantity the mechanism moves (the bundle's `mechanism_prediction`), so search-step can instrument it |
| `evidence_needed` | The minimum result that would convince a reviewer of the venue: which comparison, on which benchmark, with what margin over which baseline |
| `origin` | `initial` (written by `write_design`; never changed or removed later) or `discovered` (added by `amend_design`) |
| `status` | `confirmatory` for initial claims; `exploratory` for discovered ones |

At most two primary claims; supporting claims only when the level needs them (L3: holds on at least two
benchmarks).

## Discovered claims

When the search shows a mechanism the design did not predict, `amend_design` may add a claim; it never
edits an initial one. A discovered claim is found on the same data that would be used to support it,
so it starts `exploratory` and needs:

| Field | Meaning |
| --- | --- |
| `provenance` | `{amendment_version, trigger_id, run_ids, ledger_steps}`: where it came from |
| `confirmatory_protocol` | `{decision_rule, split: "report"}`: how it will be confirmed on data the loop never saw |
| `novelty_check` | `{status: pending\|done, refutation_result}`: a refutation-scan must clear it before the paper calls it new |

It is `supporting`, never `primary`, unless the user approves `promote_claim` at a gate.

## Hypothesis set (`hypothesis_set`)

Before the report split is unsealed (at `winner_selected`), register every claim, initial and
discovered, with the multiple-testing correction: `{claim_ids, correction: holm|bonferroni, alpha,
registered_at_version}`. After unsealing nothing is added. The correction does not replace keeping
the report split out of the loop; it only accounts for the number of tests.

## Anti-claim (`anti_claim`)

The cheapest alternative explanation of a gain, and the run that rules it out: for example "the gain
comes from more parameters" (a parameter-matched baseline), "from longer training" (equal steps), "from
EMA or label smoothing" (the same controls in both arms). It becomes an ablation.

## Scope with the refutation result

Read the refutation result's `surviving_delta` and `strongest_objection`. A claim must not cover what
the closest papers already do; the strongest objection usually names the comparison a reviewer will
ask for, and that comparison must be in the design.
