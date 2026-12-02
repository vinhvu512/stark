# Configuration

What a campaign runs with: which files there are, how they merge, and what a contract may change (system
design §4.6). For people who write config files and for developers. The exact shapes are the models in
`arf.schemas.config` and `arf.schemas.contract`.

## Layers

People write TOML. Later layers override earlier ones:

| Layer | Sections it may set |
| --- | --- |
| defaults (required) | `system`, `budgets`, `model_tiers`, `router`, `tasks`, `ladder` |
| system | `system`, `budgets`, `ladder` |
| roles | `model_tiers`, `router`, `tasks` |
| venue | `venue` |
| taste | `taste` |
| contract | The eight contract blocks and `overrides` |

- Tables merge key by key. Any other value replaces the lower one, lists included.
- `routing`, `levels` and each `model_tiers.<tier>` are replaced whole, because TOML cannot remove a key. For
  the same reason a layer cannot unset `escalation` or either `llm_usd`. Every task with a harness has
  `max_tokens` and `max_turns`.
- The config is checked after every layer, so a bad value cannot hide under a higher layer. Rules that span
  layers run once at the end: the two shares add up to at most 1, `false_kill_check_share` is at least
  `system.minimum_false_kill_check_share`, amounts stay within `system.ceilings`, the contract's estimate fits
  the budgets, and what runs is what `overrides` approved.
- A venue file names its `template` and `rubric` as paths beside itself, without symlinks. The merged config
  keeps their SHA-256.
- A config that breaks a rule raises `ConfigError`, which names the file and the field: its place in the
  merged config, or in the contract itself when the contract breaks its own schema.
- A file holds at most 64 KB and a line 4 KB. Letters outside ASCII take 2 to 4 bytes, so break long text over
  lines with `"""`. A line that starts with `[` holds at most 64 dots, text lines included.

## Budgets

`llm_tokens` counts input and output tokens, without input read from a cache. `llm_usd` is optional; without
it there is no limit on money, the normal case on a subscription. It is at list price, so it is not a bill.
`stop_share` applies to each amount, whichever is reached first, and no amount is ever converted to another.
A `system.ceilings.llm_usd` needs a `budgets.llm_usd`.

## What a contract may change

Only what `overrides` has a field for:

- `budgets`: `llm_tokens` and `gpu_hours` (both required, they are the approved amounts), `llm_usd`,
  `exploration_share`, `false_kill_check_share`
- `tasks.<task type>`: `max_wall_seconds`, `max_cost_usd`, `max_turns`, `max_tokens`
- `ladder.<level>`: `data_fraction`, `step_budget`, `seeds`

Never a harness, a model, a tool list, the router, a ceiling or `stop_share`.

The contract is what the campaign follows, also for what it shares with the venue and the taste: read
`contract.target.deadline` and `contract.taste`. A deadline the contract leaves out is taken from the venue; a
taste list it leaves out is empty. `venue.deadline` and `taste` stay in the merged config so that a person
approving the contract can see where it differs.

Contract text is at most 4,000 characters and holds no invisible characters: an LLM writes it and a person
approves it. That excludes emoji built with joiners or variation selectors, and scripts that need
joiners, such as Persian.

## Loading

```python
from arf.control.config.layers import ConfigFiles, read_layer, read_layers
from arf.control.config.merge import build_campaign_config, build_config_with_contract
from arf.control.config.merged_file import read_merged_config, save_merged_config
from arf.schemas.config import ConfigLayer

config = build_campaign_config(read_layers(ConfigFiles(defaults=defaults_path, venue=venue_path)))
save_merged_config(config, merged_path)  # OSError when it cannot be written

contract = read_layer(ConfigLayer.CONTRACT, contract_path)
approved = build_config_with_contract(read_merged_config(merged_path), contract)
```

Intake needs routing before a contract exists, so a config without one is valid. At G0 the contract is added
to the saved config; layer files edited in between change nothing. Because the saved config is checked on its
own, layers must also fit together without the contract.

`arf.schemas.contract.to_contract(raw_toml)` checks a contract alone. `contract_samples/contract.toml` is a
valid one and `generated/contract.schema.json` its JSON Schema, which cannot state every rule.

A new field needs a default or a new `schema_version`, or saved configs stop loading. A new task type, a new
fidelity level or a stricter rule needs a new `schema_version`.

## Where the default numbers come from

| Value | Source |
| --- | --- |
| `stop_share` 0.8, `exploration_share` 0.3 | System design |
| `search_step` strong, mid at probe, escalation after two failures | System design §4.4 |
| Task limits | The sample tasks; not measured |
| Other routing | System design §4.4, with every harness `claude_code` and tier `alt` as `strong`: one family for now |
| Model names, ladder, budgets, ceilings, `false_kill_check_share` and its minimum, `max_retries` | Starting values, not measured |
