# Worker kit

Everything an ARF worker session starts with: skills, base rules, settings, hooks and subagents. It is
the workers' equivalent of this repo's own `.claude/` folder, which is for the people developing ARF and
is not committed.

No `arf` module is in this folder; it ships inside the `arf-workers` package as data. The harness adapter
in `arf.workers.harness` reads it when it sets up a worker's container, or a session without tools, which
has no container.

## Layout

```text
worker-kit/
├── skills/<task-type>/SKILL.md     how to do one task type; shared by every harness
├── claude-code/                    laid out as Claude Code expects, so it can be tried directly
│   ├── CLAUDE.md                   base rules every worker session gets
│   ├── rules/                      rules a role adds on top
│   ├── settings.json               permissions and hook wiring
│   ├── hooks/                      record every tool call; block writes to locked areas
│   └── agents/                     subagents a task type may use
└── pi/                             the same pieces in Pi's form
```

Only `skills/` exists so far. Create the other folders when the first file goes in them.

## Conventions

- **One skill folder per task type**, named in kebab-case after the task types in the Resource Router
  table (system design §4.4): for example `idea-generation`, `kill-review`, `paper-writing`.
- **Skills are shared by every harness.** Claude Code, with tools or without, and Pi all read the same
  `SKILL.md`; the adapter delivers it in its harness's form. Moving a task to another harness moves no
  instructions.
- **Rules, settings, hooks and subagents live under the harness that has them.**
- **A skill says how to do the task, not what to return.** The result shape is defined in `arf.schemas`.
  Refer to it; never redefine it in a skill.

## How a worker gets the kit

- The adapter gives each session the base pieces, the pieces for its role, and exactly one skill. A
  session never sees another task's skill; otherwise the writer could read the holdout reviewer's rubric,
  which is what it is scored against.
- The kit is mounted read-only. Hooks and settings are an extra layer of protection; the container's
  mounts and network policy are what actually stop a worker.
- Hooks run inside the worker container, which does not install `arf`. A hook must stand alone and import
  nothing from `arf`.

See `docs/codebase-architecture.md` for where the kit sits in the overall layout.
