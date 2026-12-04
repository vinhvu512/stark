# Output records

The result's shape belongs to `arf.schemas` (`arf.result.tournament.v1`); until that schema
exists, use these names and add none. `scripts/validate_result.py` checks every rule marked (V).

## `payload`

| Field | Meaning |
| --- | --- |
| `restatements` | `{x, y}`: two sentences each, in your words (V) |
| `criteria` | One record per criterion, all five, in the order of `criteria.md` (V) |
| `both_below_min_level` | True when neither re-rated level reaches the contract minimum (V) |
| `debate_transcript` | Debate prompt only: 3 to 10 `{turn, role, point, cites[]}` (V) |

## A criterion record

| Field | Meaning |
| --- | --- |
| `criterion` | `significance`, `contribution_potential`, `scientific_grounding`, `experiment_quality` or `risk` (V) |
| `verdict` | `X`, `Y` or `tie`; for `risk`, the lower-risk direction (V) |
| `strength` | `clear` or `slight`; omitted for `tie` (V) |
| `reason` | At most 2 sentences (V) |
| `evidence_x`, `evidence_y` | At least one input path each, starting with `direction_x`, `refutation_x`, `direction_y`, `refutation_y`, `contract` or `taste_profile` (V) |
| `losing_side_best_point` | The strongest point for the side that lost; omitted for `tie` (V) |

There is no overall winner or score field (V): code combines the per-criterion ratings into the
overall score.
