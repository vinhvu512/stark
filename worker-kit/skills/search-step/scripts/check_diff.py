"""Check a search step's uncommitted diff before launch. Standard library and git only.

Refuses edits outside the allowed paths, edits to protected files, diffs that change only literal
values (also inside expressions), a protocol not committed before the code, and more changed files
than declared components (references/changes.md). With --ablation, checks an ablate step instead
(references/ablate.md): a switch may be literal-only but only on its key, and nothing outside the
ablated files changes. Writes the diff to --out when given.
Usage: python check_diff.py --root <checkout> --allowed src/ [--protected eval/ run.sh]
       [--protocol-path .arf/protocol.json] [--search-space conf/space.yaml]
       [--ablation ablation.json] [--out change.diff]
Prints one JSON line per finding. Exit codes: 0 ok, 1 refused, 2 cannot read the diff.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import subprocess
import sys
from collections import Counter
from typing import Any, cast

VALUE = r"(-?[\d.]+(e-?\d+)?|true|false|True|False|None|null|'[^']{0,40}'|\"[^\"]{0,40}\")"
SETTING_LINE = re.compile(
    rf"^\s*(?P<key>[\w.\-\[\]\"']+)\s*[:=]\s*{VALUE}\s*,?\s*(#.*)?$"
    rf"|^.*\b(?P<arg>default)\s*=\s*{VALUE}.*$"
)
SELECTOR_KEY = re.compile(
    r"optim|sched|model|arch|loss|activ|norm|attn|attention|policy|algorithm|method|backbone"
    r"|encoder|decoder|layer_type|block|kind|type",
    flags=re.I,
)
STRING_VALUE = re.compile(r"[:=]\s*['\"][^'\"]*['\"]")
NUMBER = re.compile(r"(?<![\w.])-?\d+(\.\d+)?(e-?\d+)?(?![\w.])")
COMMENT_LINE = re.compile(r"^\s*(#|//|$)")
TEST_PATH = re.compile(r"(^|/)(tests?/|test_[^/]*$|[^/]*_test\.py$)")
CONFIG_FILE = re.compile(r"\.(json|ya?ml|toml|cfg|ini)$")
JSON_KEY = re.compile(r"[\"']?(?P<key>[\w.\-]+)[\"']?\s*[:=]")


def read_git(root: str, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", root, *args], capture_output=True, text=True, check=True
    )
    return completed.stdout


def read_diff(root: str) -> str:
    """The uncommitted changes against HEAD, new untracked files included (intent-to-add)."""
    read_git(root, "add", "--intent-to-add", "--all")
    return read_git(root, "diff", "--unified=0", "HEAD")


def find_changed_files(diff: str) -> list[str]:
    return re.findall(r"^\+\+\+ b/(.+)$", diff, flags=re.M)


def find_changed_lines(diff: str) -> list[tuple[str, str]]:
    """(sign, text) for every added or removed line, file headers excluded."""
    return [
        (line[0], line[1:])
        for line in diff.splitlines()
        if line[:1] in "+-" and not line.startswith(("+++", "---"))
    ]


def is_under(path: str, prefixes: list[str]) -> bool:
    return any(
        path == p or path.startswith(p.rstrip("/") + "/") or fnmatch.fnmatch(path, p)
        for p in prefixes
    )


def is_setting_value(line: str) -> bool:
    """A literal assigned to a setting; a string that selects a component is not a value."""
    found = SETTING_LINE.match(line)
    if found is None:
        return False
    key = found.group("key") or line  # an argparse default names its option on the same line
    return not (STRING_VALUE.search(line) and SELECTOR_KEY.search(key))


def to_number_free(line: str) -> str:
    return NUMBER.sub("<N>", line.strip())


def is_literal_only(lines: list[tuple[str, str]]) -> bool:
    """True when every code change is a setting value, or a line whose numbers alone changed."""
    code = [(sign, text) for sign, text in lines if not COMMENT_LINE.match(text)]
    rest = [(sign, text) for sign, text in code if not is_setting_value(text)]
    added = Counter(to_number_free(text) for sign, text in rest if sign == "+")
    removed = Counter(to_number_free(text) for sign, text in rest if sign == "-")
    return bool(code) and added == removed


def build_findings(diff: str, allowed: list[str], protected: list[str]) -> list[dict[str, str]]:
    files = find_changed_files(diff)
    findings = [
        {"file": f, "error": "outside allowed_paths"} for f in files if not is_under(f, allowed)
    ]
    findings += [{"file": f, "error": "protected file"} for f in files if is_under(f, protected)]
    if not files:
        findings.append({"file": "-", "error": "empty diff"})
    elif is_literal_only(find_changed_lines(diff)):
        findings.append({"file": "-", "error": "no_structural_change: only literal values changed"})
    return findings


def read_setting_keys(lines: list[tuple[str, str]]) -> set[str]:
    keys: set[str] = set()
    for _sign, text in lines:
        found = JSON_KEY.match(text.strip())
        if found:
            keys.add(found.group("key"))
    return keys


def build_ablation_findings(diff: str, ablation: dict[str, Any]) -> list[dict[str, str]]:
    """A switch changes only its key in config; a revert or replacement stays in its files."""
    files = [f for f in find_changed_files(diff) if not f.startswith(".arf/")]
    method = ablation.get("method")
    if method == "switch":
        findings = [
            {"file": f, "error": "a switch ablation changes config files only"}
            for f in files
            if not CONFIG_FILE.search(f)
        ]
        keys = read_setting_keys(find_changed_lines(diff)) - {str(ablation.get("switch_key"))}
        if keys:
            findings.append({"file": "-", "error": f"switch ablation also changes {sorted(keys)}"})
        return findings
    allowed: list[Any] = ablation.get("files") or []
    outside = [f for f in files if f not in {str(a) for a in allowed}]
    budget = 1 if method == "replace" else 0  # a replacement may add its one module
    return [{"file": f, "error": "outside the ablated mechanism's files"} for f in outside[budget:]]


def build_protocol_findings(root: str, protocol_path: str, diff: str) -> list[dict[str, str]]:
    """The protocol is committed at HEAD, before the code, and the code leaves it unchanged."""
    last_commit = read_git(root, "log", "-1", "--format=%H", "--", protocol_path).strip()
    if not last_commit:
        return [{"file": protocol_path, "error": "protocol not committed before the code"}]
    findings: list[dict[str, str]] = []
    if last_commit != read_git(root, "rev-parse", "HEAD").strip():
        findings.append(
            {
                "file": protocol_path,
                "error": "code committed after the protocol; keep it uncommitted",
            }
        )
    if protocol_path in find_changed_files(diff):
        findings.append({"file": protocol_path, "error": "protocol edited after its commit"})
    return findings


def build_component_findings(
    diff: str, protocol: dict[str, Any], *, search_space: str | None
) -> list[dict[str, str]]:
    """More changed code files than declared components needs a justification."""
    declared: list[Any] = protocol.get("components_touched") or []
    code_files = [
        f
        for f in find_changed_files(diff)
        if f != search_space and not TEST_PATH.search(f) and not f.startswith(".arf/")
    ]
    if len(code_files) <= max(1, len(declared)) or protocol.get("justification"):
        return []
    message = f"{len(code_files)} files changed but {len(declared)} component(s) declared"
    return [{"file": ", ".join(code_files), "error": message}]


def read_protocol(root: str, protocol_path: str) -> dict[str, Any]:
    try:
        with open(f"{root}/{protocol_path}") as handle:
            return cast(dict[str, Any], json.load(handle))
    except (OSError, json.JSONDecodeError):
        return {}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=cast(str, __doc__).splitlines()[0])
    parser.add_argument("--root", required=True)
    parser.add_argument("--allowed", nargs="+", required=True)
    parser.add_argument("--protected", nargs="*", default=[])
    parser.add_argument("--protocol-path", help="the protocol file committed before the code")
    parser.add_argument("--search-space", help="the search-space file; not a code component")
    parser.add_argument("--ablation", help="the ablate step's {method, switch_key, files} (JSON)")
    parser.add_argument("--out", help="write the diff here")
    args = parser.parse_args(argv)
    try:
        diff = read_diff(args.root)
        findings = build_findings(diff, args.allowed, args.protected)
        if args.ablation:
            with open(args.ablation) as handle:
                ablation = cast(dict[str, Any], json.load(handle))
            findings = [f for f in findings if not f["error"].startswith("no_structural")]
            findings += build_ablation_findings(diff, ablation)
        if args.protocol_path:
            findings += build_protocol_findings(args.root, args.protocol_path, diff)
            protocol = read_protocol(args.root, args.protocol_path)
            findings += build_component_findings(diff, protocol, search_space=args.search_space)
    except (OSError, subprocess.CalledProcessError) as err:
        print(json.dumps({"error": f"cannot read the diff: {err}"}))
        return 2
    if args.out:
        with open(args.out, "w") as handle:
            handle.write(diff)
    for finding in findings:
        print(json.dumps(finding))
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
