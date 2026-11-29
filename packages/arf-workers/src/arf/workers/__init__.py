"""The worker side of the execution plane: harness adapters, sandbox policy, task types.

Workers keep no state between tasks; what a later task needs goes back through a result.
It imports `arf.schemas` (and later `arf.environment`), never `arf.control`,
`arf.evaluator` or `arf.jobrunner`.
"""
