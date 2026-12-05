# Failure classes and the repair budget

Classify every failure before touching code. An infrastructure error or an unfinished implementation is
never evidence against the idea (system design §4.2); only an answer is.

| `failure_class` | Signs | What to do |
| --- | --- | --- |
| `infrastructure` | Job runner, GPU, driver, network, package registry or auth error; the same code ran before | Do not touch the code. Return the logs with `failure_class: "infrastructure"` |
| `implementation` | Exception, shape error, NaN from a bug, OOM caused by the change, the debug run never reaches the output schema | Repair the same version (budget below) |
| `answer` | The run completed and produced the metric, good or bad | The version is frozen. Any further change is a new step |
| `none` | Debug run passed and the real run was submitted | |

## Repair budget (`implementation`)

1. Up to **two patches** on the same failure, each recorded in `attempts[]` with its error.
2. Then **one clean reimplementation** from the protocol, not from the broken code.
3. Then stop with `stop_reason: "could_not_implement"` and every attempt's error. If two clean attempts
   fail the same way, say `plan_or_environment_suspect`: that is not evidence against the idea.

This is ARIS's 2 + 2 rule shortened to 2 + 1: after a stop, the control plane may retry the step with a
stronger model, so a second reimplementation inside one task buys little. One infrastructure error must
not abandon an idea (AI Scientist v1), and patching must not go on forever (EvoScientist).

For `reproduce`, a baseline that still does not run after the budget stops with
`stop_reason: "baseline_unavailable"` (`reproduce.md`).

## Over budget

If the debug run's time estimate exceeds `step_budget`, shrink the change (a smaller model or fewer
steps, within what the experiment design allows) or stop with `stop_reason: "over_budget"`. Never let
the job runner time out.
