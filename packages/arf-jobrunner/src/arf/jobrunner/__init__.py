"""The job runner: training jobs as Docker containers on a GPU machine, and their checkpoints.

It runs in the controller's process and reaches the machine over SSH. Its state lives on that
machine, so jobs outlive the controller. It imports `arf.schemas` and may import `arf.evaluator`.
"""
