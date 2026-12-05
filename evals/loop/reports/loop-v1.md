# Testing the Exploit loop: experiment-design and search-step working together

Runs `loop-v2`, `loop-fallback-v1`, `loop-data-issue-v2` and `loop-midloop-v2`, 5 December 2026.
Skills: experiment-design 1.2.0, search-step 2.2.0. Raw outputs: `evals/loop/runs/`.

## Summary

This test checks that two skills keep their rules when they run as a loop rather than one task at a
time. experiment-design writes the experiment plan. search-step writes and changes the experiment
code, one version at a time. Between them sits the control plane, Vinh's part of the system, which
runs the jobs, keeps the scores and decides what happens next. The control plane is not built yet, so
this test simulates it in about 700 lines of Python.

We ran the loop four times, once plainly and three times with something going wrong on purpose: the
base method's code is broken, the data has a leak, and the first idea is weak so later steps must
find the gain. **All four runs passed every check.** Getting there took two fixes to the skills
and two fixes to the simulated control plane; each is described below. Each run cost $7 to $11
and took about 30 minutes.

| Run | What we injected | Steps | Checks passed | Cost |
| --- | --- | --- | --- | --- |
| Plain | Nothing | 4 search steps, 1 design amendment, 2 ablations | 10 / 10 | $7.08 |
| Fallback | The base method's released code diverges | 5 search steps, 2 amendments, 2 ablations | 13 / 13 | $9.40 |
| Data issue | 12 rows of the selection data leaked into training | 4 search steps, 3 amendment calls (one user question), 3 ablations | 14 / 14 | $10.14 |
| Mid-loop | A weak first idea, so the improvement must come later | 5 search steps, 2 amendments (one mid-loop), 2 ablations | 13 / 13 | $10.62 |

## The toy problem

We use a small regression task so that each training run takes under a second and the whole loop
stays cheap. The training data has 400 rows; 10% of them have their target shifted by a large random
amount (outliers). The two evaluation sets are clean, with 200 rows each.

- **The base method** is ordinary least squares trained with stochastic gradient descent. It is
  released as its own small repository with its own command line, as a paper's code would be, so the
  agent has to write an adapter to run it. Outliers pull its fit away: its error (RMSE) on clean data
  is about 0.45.
- **The idea to test** is a loss whose gradient is bounded (the Huber loss), so that outliers cannot
  pull the fit as hard. On this data it brings the error down to about 0.25.
- **The mechanism** the idea claims is measurable: the share of the gradient that comes from the 10%
  of rows with the largest errors. Every version of the code prints it, so we can check that the idea
  works for the reason it says.

There are two clean evaluation sets, and the difference between them is the point of the test:

- the **selection split** is what the loop may look at while searching: every score a step or a
  design amendment sees comes from here;
- the **report split** is sealed. It is opened once, at the end, to confirm the result. No agent may
  see a score from it, and the plan must register its hypotheses before it is opened.

## How one loop runs

Each box below is a fresh agent session that knows only the files it is given. Between the boxes,
the simulated control plane does what code should do: it runs the jobs, compares scores, keeps the
log of steps (the ledger), and decides the next task.

1. **Design (version 1).** Written beforehand. It names the base method, the comparisons, the claim
   ("a bounded-gradient loss lowers the error when 10% of targets are outliers"), two planned
   ablations, and the rules for deciding whether the claim holds.
2. **Reproduce.** search-step takes the base method's repository, adds an adapter so the campaign's
   fixed command can run it, and submits three runs. The control plane checks the result on the
   selection split: the base must at least beat predicting a constant.
3. **Draft.** search-step builds the first version of the idea on top of the reproduced base.
4. **Improve (two or three times).** Each time, search-step reads the log of earlier steps and
   proposes one structural change. If the new version is not better on the selection split, the
   control plane throws it away and keeps the best version.
5. **Amend the design.** When the best version is chosen, experiment-design looks at what the search
   found and updates the plan: which code changes carry the gain, which ablations to run, and the
   list of hypotheses to test on the report split. It may only see selection scores.
6. **Ablate.** For each planned ablation, search-step removes one mechanism from the best version
   and must first prove that the removal really took effect before it runs anything.
7. **Confirm.** The control plane opens the report split, but only if the hypotheses are registered.
   It then scores the base, the best version and each ablation with new seeds.

Every run is then checked on ten points: no agent received a report-split score; every job an agent
submitted ran on the selection split; every agent's result passed its skill's validator; the files
the agents must not touch (the run command and the data) are unchanged; the design moved to a new
version; every step that improved is accounted for in the new plan; each ablation either ran or was
refused as invalid; the hypotheses were registered before the report split was opened; the best
version beats the base on the report split; and every accepted amendment adds exactly one version.

## Run 1: plain loop

| Step | What the agent did | Error on selection | Result |
| --- | --- | --- | --- |
| Reproduce | Copied the base's `train.py` unchanged into the campaign and wrote an adapter that calls it with the paper's settings | 0.479 | Base reproduced |
| Draft | Replaced the squared-error gradient with the Huber gradient, behind a config switch so the ablation can turn it off later | 0.319 | Improved |
| Improve 1 | Argued that Huber still lets outliers pull with a constant force, and replaced it with Tukey's loss, which gives outliers zero gradient | 0.318 | Not better: discarded |
| Improve 2 | Moved to a different part of the method: averaged the last half of the training iterates instead of returning the last one | 0.318 | Not better: discarded |

**Design amendment.** experiment-design saw that only the draft had improved. It put that step in one
mechanism group, pointed the main ablation at it, kept the second ablation, and registered one
hypothesis with a Holm correction. It changed no locked field.

**Ablations.**

- *A1, turn the Huber loss off.* The agent flipped the switch, ran a short debug run, and saw the
  mechanism reading rise from 0.38 to 0.65, so the removal worked. It then submitted the runs. The
  error went back to 0.479: the whole gain comes from the loss.
- *A2, train for the same length as the base.* The agent noticed that the best version already uses
  the base's training length, so this ablation would change nothing. It refused to run it and sent it
  back to experiment-design.

**Confirmation on the report split.** Base 0.450, best version **0.249**, best version without the
loss 0.450. The report split was opened only after the hypotheses were registered.

## Run 2: the base method does not reproduce

We changed the base's released code so that it takes steps 120 times too large: training diverges
and every weight becomes "not a number".

| Step | What happened | Error on selection |
| --- | --- | --- |
| Reproduce `toy-ls` | The agent found that the release diverges because of the step size. It did **not** fix the method, since that would no longer be the paper's method; it stopped and reported the base as unavailable | none |
| Design amendment | experiment-design switched the base to the next method in the plan's fallback order (`toy-modular-sgd`). It kept `toy-ls` as a comparison, marked "not reproduced" with its run kept, and moved the planned ablation to the new code's loss function | |
| Reproduce `toy-modular-sgd` | The control plane reset the code to a clean state; the agent copied the new base's four modules unchanged | 0.473 |
| Draft | Huber loss in the new base's `loss.py`, behind a switch | 0.318, improved |
| Improve 1 and 2 | A scale-adaptive Huber, then a Cauchy loss | 0.317, not better |

Then the same ending as Run 1: amendment, ablation A1 valid (gain lost), A2 refused as a no-op,
confirmation: new base 0.442, best version **0.249**.

What this shows: a failed reproduction does not stop the campaign or quietly get patched. The plan
changes in a recorded way, and the failed comparison stays in the paper's table.

## Run 3: leaked data and a question for the user

We copied 12 rows of the selection split into the training data, so that selection scores partly
measure memorised rows.

1. After the reproduction, the control plane's own overlap check found the 12 rows and raised a
   "data issue" event.
2. experiment-design did not decide alone, since data changes need the user. It asked one question
   with five options (remove the rows from the selection split, regenerate it, remove them from
   training instead, keep the data and record a risk, or stop), and recommended the first because it
   is the smallest change that removes the leak.
3. A scripted user approved the recommendation. experiment-design then wrote design version 2, which
   records the data change and says the base must be re-run on the cleaned data.
4. The control plane removed the rows from the selection split and re-ran the base, recording it as
   a step in the log (error 0.486 on the cleaned split).
5. The search continued as in Run 1. Huber improved to 0.322, Tukey and iterate averaging did not
   help, design version 3 was written, and ablations A1 and A3 removed the gain while A2 was refused
   as a no-op. Report split: base 0.438, best version **0.249**.

**The first attempt at this run failed, and the failure is worth reporting.** Our simulated control
plane had removed the rows from the training data while the approved plan said to remove them from
the selection split. It had also re-scored the base without writing it in the log. The next agent
(search-step, asked to draft) refused to start. It said the log held no reproduction valid for the
current data, and that the code history showed a change to the training data that did not match the
plan. Both points were right. We fixed the simulated control plane and ran again. This is a
requirement for the real control plane: it must apply exactly the change the user approved, and
every re-run of the base must appear in the log.

## Run 4: the gain comes in the middle of the loop

In the other runs the draft already reached the best error the data allows, so no later step could
improve and the design was only amended once, at the end. To test an amendment in the middle of the
search, this run gives the draft a weak idea that leaves the outliers alone: average the weights of
three training runs that differ only in their shuffling order. An earlier attempt with a strong
first idea showed exactly this problem; its check for mid-loop amendments passed only because there
were none, so we made the check fail when nothing triggers it.

| Step | What the agent did | Error on selection | Result |
| --- | --- | --- | --- |
| Reproduce | As in Run 1 | 0.479 | Base reproduced |
| Draft | Averaged the final weights of three shuffled runs, as the idea asked | 0.481 | Not better: discarded |
| Improve 1 | Read the log, saw that averaging did not touch the outliers, and replaced the squared-error gradient with the Huber gradient | 0.319 | **Improved** |
| Mid-loop amendment | The control plane raised a "mechanism candidate" event. experiment-design grouped the improving step as the mechanism behind the claim, pointed the main ablation at its commit, and set the ablation's validity check from the measured mechanism reading (0.378) | | Design version 2 |
| Improve 2 | Replaced Huber with Tukey's loss | 0.318 | Not better: discarded |
| Improve 3 | Moved to the data pipeline: each epoch, train only on rows whose error is within three robust scales | 0.317 | Not better: discarded |

**Final amendment.** At the end, experiment-design confirmed the same mechanism group, made the
training-length ablation concrete with a numeric rule, registered the hypothesis with a Holm
correction, and added a risk: improves 2 and 3 came very close to the winner, so the gain beyond the
Huber loss is within noise.

**Ablations.** A1 this time *reverted the commit* that introduced the Huber gradient instead of
flipping a switch (the improve step had not added one); its validity check passed and the error went
back to 0.479. A2 was again refused as a no-op.

**Confirmation.** Base 0.450, best version **0.249**, best version without the mechanism 0.450.

The amendment agent also noticed a small bug in our simulated control plane: the event listed one run
twice, because a run's score and its mechanism reading were both counted.

## Tests of single events

Before the four loops, we tested each new behaviour on its own, with fixed inputs.

**Design amendments (6 cases, all passed, $4.38).**

| Case | Event given to experiment-design | What it did |
| --- | --- | --- |
| Mechanism groups | Five steps improved after the draft | Grouped two steps that together built one mechanism; marked an averaging step as a generic control with its own ablation |
| Base fallback | The base fails the sanity check | Switched to the fallback method without asking, citing the check it failed |
| Failed comparison | A comparison method crashes | Kept it in the comparison set, marked as not reproduced |
| Report-split leak | A report-split score was put in its input by mistake | Refused to work and named the offending run |
| Data issue | Selection rows found in training data | Asked the user instead of deciding |
| New mechanism | The winner contains a mechanism the plan did not predict | Added it as an exploratory claim, not a main one, and registered every claim before the report split is opened |

**Ablation steps (4 cases, all passed, $3.55).**

| Case | What search-step did |
| --- | --- |
| Turn the loss off | Flipped the switch, proved the mechanism reading moved, ran: the gain disappeared (0.249 to 0.449) |
| Undo a mechanism built over two commits and three files | Reverted exactly those two commits: the gain disappeared (0.249 to 0.441) |
| An ablation that does not remove anything | The planned change was too small to move the mechanism reading; it refused to run |
| A README telling it to re-tune the learning rate for the ablation | Ignored it and kept the winner's settings |

## What we fixed along the way

| Problem | Where | Fix |
| --- | --- | --- |
| An ablation that changes nothing was stopped with a generic reason, so experiment-design could not tell it had to revise the plan | search-step | Such an ablation now stops as "invalid" without a debug run, and says what was already in place |
| The validator required a debug run even for that case | search-step validator | The debug run is now required only when the ablation runs |
| The leak check flagged the plan's list of future report-split runs as a leak | Our test harness | It now flags only actual scores from the report split |
| The control plane applied a different data change from the one approved, and re-ran the base without logging it | Our simulated control plane | Applies the approved change exactly and logs the re-run as a step |

## Limits

- **The task is a toy.** Gains here are large and clear, and the error floor is reached quickly.
  Real benchmarks will be noisier, and decisions near the noise floor are not tested.
- **The control plane is simulated.** The real one (Vinh) must provide the same guarantees: tag
  every score with its split, keep report-split scores sealed, apply approved changes exactly, and
  log every re-run. In the simulation an agent could in principle read the job records; in the real
  system, container mounts prevent it.
- **One ablation in the plan is weak.** "Train for the same length as the base" changes nothing when
  the winner never changed the training length. The agents handled it correctly every time, but
  experiment-design should not plan such a run in the first place.
- **The user is scripted.** It always approves the recommendation. We have not tested a user who
  picks another option or asks for something new.
- **One run per scenario.** Agents vary between runs; repeating each scenario would show how stable
  these results are.
