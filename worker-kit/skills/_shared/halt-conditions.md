# Halt conditions

Return `outcome: "blocked"` with a one-line `blocked_reason`, instead of improvising, when:

- a required input role is missing, unreadable, or fails its hash;
- the task asks for something outside the skill (another task type's job);
- an input changes while you work (audits and reviews);
- continuing would break a boundary in `boundaries.md`.

Return `outcome: "partial"` with `stop_reason` when a limit (budget, time, outage) stops you after
useful work; return what is complete, never a half-built record. Never fill a missing input from memory.
