"""Stage a case's inputs: the contract files and a frontier-scan run's Frontier Map.

For a historical case, pass the map of a frontier-scan run made with --as-of at the case's cutoff:
cutting a later map is not enough, because its claims and records were written with later knowledge.
Usage: python build_cases.py --map <frontier-scan result.json> --contract-dir <dir> --out <case dir>
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any


def to_without_run_times(node: Any) -> Any:
    """Drop the scan's own run timestamps (`ts`): they date the scan, not the literature."""
    if isinstance(node, dict):
        return {k: to_without_run_times(v) for k, v in node.items() if k != "ts"}
    if isinstance(node, list):
        return [to_without_run_times(v) for v in node]
    return node


def save_case(map_path: Path, contract_dir: Path, case_dir: Path) -> None:
    inputs = case_dir / "inputs"
    inputs.mkdir(parents=True, exist_ok=True)
    for name in ("contract.problem.json", "contract.venue.json"):
        shutil.copy(contract_dir / name, inputs / name)
    frontier_map = json.loads(map_path.read_text())
    payload = frontier_map["payload"]
    if isinstance(payload.get("records"), dict):  # some scans nest the records; flatten them
        frontier_map["payload"] = {**payload, **payload.pop("records")}
    clean_map = to_without_run_times(frontier_map)
    (inputs / "frontier_map.json").write_text(json.dumps(clean_map, indent=1))
    print(json.dumps({"papers": len(frontier_map["payload"]["papers"])}))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--map", required=True)
    parser.add_argument("--contract-dir", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    save_case(Path(args.map), Path(args.contract_dir), Path(args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
