"""Check a tournament result.json against references/records.md. Standard library only.

Usage: python validate_result.py <result.json> [--prompt simple|debate]
Prints one JSON line per error. Exit codes: 0 valid, 1 invalid, 2 malformed input.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from typing import Any, cast

Json = dict[str, Any]
OUTCOMES = {"complete", "partial", "blocked"}
CRITERIA = (
    "significance",
    "contribution_potential",
    "scientific_grounding",
    "experiment_quality",
    "risk",
)
VERDICTS = {"X", "Y", "tie"}
STRENGTHS = {"clear", "slight"}
OVERALL_FIELDS = ("winner", "overall", "overall_winner", "score", "total")
MAX_REASON_SENTENCES = 2
MIN_TURNS, MAX_TURNS = 3, 10


def is_filled(value: Any) -> bool:
    return bool(value.strip()) if isinstance(value, str) else bool(value)


def is_side_path(path: Any, side: str) -> bool:
    """A path into the inputs that belongs to one side or to the shared contract and taste."""
    text = str(path)
    if text.startswith(("contract", "taste_profile")):
        return True
    return text.startswith((f"direction_{side}", f"refutation_{side}"))


def count_sentences(text: str) -> int:
    return len(re.findall(r"[.!?](\s|$)", text.strip())) or 1


def build_criterion_errors(record: Json) -> list[str]:
    name = record.get("criterion")
    verdict = record.get("verdict")
    errors: list[str] = []
    if verdict not in VERDICTS:
        return [f"{name}: verdict {verdict!r} must be X, Y or tie"]
    if verdict != "tie" and record.get("strength") not in STRENGTHS:
        errors.append(f"{name}: strength must be clear or slight")
    if verdict != "tie" and not is_filled(record.get("losing_side_best_point")):
        errors.append(f"{name}: losing_side_best_point is empty")
    reason = str(record.get("reason") or "")
    if not reason.strip() or count_sentences(reason) > MAX_REASON_SENTENCES:
        errors.append(f"{name}: reason must be 1 or 2 sentences")
    for side in ("x", "y"):
        paths: list[Any] = record.get(f"evidence_{side}") or []
        if not paths or not all(is_side_path(p, side) for p in paths):
            errors.append(f"{name}: evidence_{side} needs input paths for side {side.upper()}")
    return errors


def build_payload_errors(payload: Json, prompt: str) -> list[str]:
    errors = [f"payload has an overall field {f!r}" for f in OVERALL_FIELDS if f in payload]
    restatements: Json = payload.get("restatements") or {}
    if not (is_filled(restatements.get("x")) and is_filled(restatements.get("y"))):
        errors.append("restatements need x and y")
    records: list[Json] = payload.get("criteria") or []
    names = [r.get("criterion") for r in records]
    if names != list(CRITERIA):
        errors.append(f"criteria must be exactly {list(CRITERIA)} in that order")
    for record in records:
        errors += build_criterion_errors(record)
    if not isinstance(payload.get("both_below_min_level"), bool):
        errors.append("both_below_min_level must be true or false")
    turns: list[Any] = payload.get("debate_transcript") or []
    if prompt == "debate" and not MIN_TURNS <= len(turns) <= MAX_TURNS:
        errors.append(f"debate needs 3 to 10 turns, got {len(turns)}")
    return errors


def build_result_errors(result: Json, *, prompt: str) -> list[tuple[str, str]]:
    """(location, message) pairs for every broken rule."""
    if result.get("outcome") not in OUTCOMES:
        return [("outcome", f"must be one of {sorted(OUTCOMES)}")]
    if result["outcome"] == "blocked":
        return [] if is_filled(result.get("blocked_reason")) else [("blocked_reason", "is empty")]
    return [("payload", e) for e in build_payload_errors(result.get("payload") or {}, prompt)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=cast(str, __doc__).splitlines()[0])
    parser.add_argument("result")
    parser.add_argument("--prompt", choices=["simple", "debate"], default="simple")
    args = parser.parse_args(argv)
    try:
        with open(args.result) as handle:
            result = json.load(handle)
    except (OSError, json.JSONDecodeError) as err:
        print(json.dumps({"error": f"cannot read input: {err}"}))
        return 2
    if not isinstance(result, dict):
        print(json.dumps({"error": "result.json is not a JSON object"}))
        return 2
    errors = build_result_errors(cast(Json, result), prompt=args.prompt)
    for location, message in errors:
        print(json.dumps({"at": location, "error": message}))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
