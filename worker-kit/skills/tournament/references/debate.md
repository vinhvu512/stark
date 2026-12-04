# Debate prompt (top-rated pairs)

Co-Scientist found that a single-turn comparison shows a "second player advantage", and that a
simulated debate among experts "almost eliminated this bias" and was "significantly more effective when
comparing high Elo rating top ideas". The control plane asks for `params.prompt = debate` on pairs near
the top of a cell.

## Panel

Simulate three experts with no prior preference for either direction:

| Role | Speaks for |
| --- | --- |
| Domain expert | What the field needs; which result would change practice or belief |
| Methods skeptic | Confounds, missing controls, rival explanations, whether the experiment can decide |
| Area chair of the venue | The venue's bar and taste; what reviewers would challenge first |

## Turns

3 to 5 turns, at most 10. Each turn is one expert's argument of at most 80 words that cites fields of
the inputs. The first turn states each direction's strongest case; later turns must answer a point
already raised. Stop when no new point is raised. Record each turn in `debate_transcript` as
`{turn, role, point, cites[]}`.

Then judge the five criteria as in `criteria.md`, citing the turns that decided each verdict.
