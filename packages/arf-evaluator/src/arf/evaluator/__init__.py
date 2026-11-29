"""The evaluator trust zone: scores a checkpoint and returns the score with the evaluator hash.

It also holds holdout data. Only the job runner calls it, and workers never see its code.
It imports `arf.schemas` only.
"""
