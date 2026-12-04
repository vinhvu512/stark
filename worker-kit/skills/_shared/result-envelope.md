# Result envelope

Every skill writes `$ARF_OUT/result.json` in the shape of its `arf.result.<task-type>.v1` schema
(`arf.schemas`). Until a schema exists, the skill's references define the payload; never add fields of
your own. Layer-1 fields every result has:

| Field | Meaning |
| --- | --- |
| `outcome` | `complete`, `partial` (useful but a limit stopped you) or `blocked` (cannot start or continue) |
| `stop_reason` | For `partial`: which limit, in one line |
| `blocked_reason` | For `blocked`: which input or rule, in one line |
| `summary` | At most 150 words (the skill may set less), for the next reader |
| `payload` | The task's content, defined by the skill |
| `claims[]` | Statements with evidence references (`evidence-contract.md`) |
| `gaps[]` | What you could not do or read, and why: outages, budget, missing inputs |
| `open_questions[]` | Questions for a person; never blocks the task |
| `memory_proposals[]` | Proposed memory entries; the control plane decides |
| `self_checks[]` | The checks you ran; the control plane reruns them |

`status` is written by the adapter, never by the worker.
