"""The control plane: state machine, scheduler, allocator, router, repo writer, config, gates.

Deterministic code only: it never calls an LLM. It imports `arf.schemas` (and later
`arf.environment`), and reaches workers and the job runner only through interfaces in
`arf.schemas` that `arf.cli` supplies.
"""
