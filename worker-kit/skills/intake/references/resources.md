# Resource estimate

Users do not set a budget: the factory estimates what the campaign needs, reports it, and runs only if
the user can provide it (PRD §5.1, FR-O6).

In the MVP there is no scaling ladder: no `probe`, `subset`, `full` or `seeds` rungs. The campaign
generates a pool of at least 5 candidate ideas, runs the one with the highest score, and, if that idea
is killed, generates more ideas into the pool and runs the next best (project decision, 2026-12-02;
the loop's details are defined later in the tournament and kill-review skills). Intake therefore
estimates two things, for the campaign's typical idea.

## What to estimate

| Key | What it covers | Fields |
| --- | --- | --- |
| `idea_run` | Running one typical idea once, end to end, at the scale its paper needs: training or inference, a few strong baselines and the ablations the bar requires. Baselines and ablations are only fixed after an idea is selected, so this is a rough envelope, re-estimated then | `{gpu_hours, min_gpu, tokens, api_usd, wall_clock_h, basis}` |
| `idea_round` | One round of idea work with no GPU: the frontier scan (first round only), generating at least 5 ideas, refutation and scoring | `{tokens, api_usd, wall_clock_h, basis}` |

## How to estimate

Use the best basis available, and write it in `basis`:

1. **Reported compute.** If a material or a resolved paper reports GPU type and hours for the same
   model and data, scale from it.
2. **Training compute.** For transformer training, FLOPs ≈ 6 × parameters × training tokens; divide by
   the GPU's dense bf16 peak times a utilisation of 0.3 to 0.4. For inference-only work, about 2 ×
   parameters × tokens processed.
3. **Analogy.** The closest setting you can name, with its paper id.

Give each value as a range when the basis is weak (factor 3 either way is normal at intake) and set
`min_gpu` from memory needs (parameters, activations, cache). Wall-clock time divides GPU-hours by the
GPUs the user has.

## Fit

The user's GPUs, maximum budget and deadline come from the three resource questions asked at stage 3
(`questions.md`); each may be `unknown`.

`fits` is true when the user's hardware covers one `idea_run` within the deadline, the cost of one
`idea_run` plus two `idea_round`s stays within the maximum budget, and there is time left for at least
one more round if the first idea is killed. It is `"unknown"` when an answer it depends on is unknown:
then give the estimate anyway, say which answer would settle it, and flag it at G0. If it is false,
give options, each with what it gives up:
a smaller version of the problem (fewer scales or benchmarks, which caps the reachable level), another
framing that fits, or another venue the user would accept (never below `B`). Never shrink the bar
silently.
