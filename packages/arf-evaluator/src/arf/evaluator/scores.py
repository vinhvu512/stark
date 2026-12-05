"""What an evaluator reads and writes, and how its output is read back.

The command runs in `/evaluator` (the evaluator folder, read-only). It reads the job's
`/checkpoints` and `/outputs` (read-only) and writes `/scores/scores.json` as
`{"scores": [{"metric": ..., "score": ...}]}`. Checkpoints and outputs are written by the job,
so they are untrusted input: load JSON, safetensors or `torch.load(weights_only=True)`,
never pickle.
"""

from typing import Annotated

from pydantic import Field, ValidationError

from arf.schemas.base import SchemaModel
from arf.schemas.jobs import RunScore

SCORES_FILE = "scores.json"
MAX_SCORES_BYTES = 2**20


class EvaluatorOutput(SchemaModel):
    """The content of `scores.json`."""

    scores: Annotated[tuple[RunScore, ...], Field(min_length=1)]


def to_run_scores(content: bytes) -> tuple[RunScore, ...]:
    """Return the scores in `scores.json`; raise ValueError when too big or the wrong shape."""
    if len(content) > MAX_SCORES_BYTES:
        raise ValueError(f"{SCORES_FILE}: over {MAX_SCORES_BYTES} bytes")
    try:
        evaluator_output = EvaluatorOutput.model_validate_json(content)
    except ValidationError as error:
        raise ValueError(f"{SCORES_FILE}: {error.error_count()} problems in its shape") from error
    return evaluator_output.scores
