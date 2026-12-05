# What counts as one structural change

A step changes exactly one of: the **architecture**, the **objective**, the **data pipeline**, the
**training algorithm**, or the **inference procedure**. Changing a value inside the declared search
space is not a step; it belongs to the tuner, which gives every direction and the baseline the same
trial budget (FR-X3, FR-X6).

| Change | Step? | Why |
| --- | --- | --- |
| Replace a fixed per-head budget with one re-planned during decoding | Yes | Inference procedure |
| Add an auxiliary loss that aligns two representations | Yes | Objective |
| Swap the optimizer from Adam to SGD with momentum | Yes | Training algorithm (a component selector, not a value) |
| Learning rate 3e-4 → 1e-4 | No | Hyperparameter: the tuner's job |
| `lr = base_lr * 1.0` → `lr = base_lr * 0.5` inside the code | No | Tuning hidden in an expression |
| Change the random seed | No | Never progress (karpathy/autoresearch issues #131, #251, #651) |
| Add a module and its loss weight | Yes, one change | The weight goes into the search space with a default and range |
| Add a module and change the data augmentation | No: two changes | Split into two steps, or justify why they cannot be separated |

## Self-checks before launch (`scripts/check_diff.py`)

1. **Literal-only diff.** Every changed code line either assigns a number, a boolean or a short string
   to a setting, or differs from a removed line only in its numbers. Stop with
   `stop_reason: "no_structural_change"`. A string that selects a component (keys such as `optimizer`,
   `scheduler`, `model`, `arch`, `loss`, `activation`, `norm`, `attention`, `policy`, `algorithm`)
   counts as structural.
2. **Outside `allowed_paths`**, or touching a protected file (evaluator, the evaluation split's loader,
   run command, seeds, environment): stop; the mounts would refuse it anyway.
3. **Protocol order.** `.arf/protocol.json` must be committed before the code changes and left
   unchanged by them.
4. **Components.** The changed code files, not counting the search-space file and tests, must not
   outnumber `components_touched`. A component spread over several files is declared once with a
   `justification` naming the files.

## New hyperparameters

Every new knob is read from the config file and added to `search_space_additions` with `name`,
`default`, `range` and `scale` (`linear` or `log`). Use the most standard default from the literature
or from the analogous existing knob. Do not search over it inside the step: "do not do any
cross-validation in here" (ERA).
