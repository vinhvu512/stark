import json
import sys
from pathlib import Path
from typing import Any

FAKE_DOCKER = r"""#!{python}
import json, os, pathlib, signal, sys, time
STATE = pathlib.Path({state!r})
arguments = sys.argv[1:]
with (STATE / "calls.jsonl").open("a") as calls:
    calls.write(json.dumps({{"argv": arguments, "environment": dict(os.environ)}}) + "\n")
CONTAINERS = STATE / "containers"
CONTAINERS.mkdir(exist_ok=True)

def fail(text, code=1):
    sys.stderr.write(text + "\n")
    sys.exit(code)

def flag(name):
    return (STATE / name).exists()

def find_spec(name):
    return json.loads((CONTAINERS / f"{{name}}.json").read_text())

def find_mount(spec, target):
    for option in spec["mounts"]:
        fields = dict(part.split("=", 1) for part in option.split(",") if "=" in part)
        if fields.get("target") == target:
            return pathlib.Path(fields["source"])
    raise SystemExit(f"no mount at {{target}}")

def wait_until_removed(name, seconds):
    (CONTAINERS / f"{{name}}.pid").write_text(str(os.getpid()))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(137))
    ends_at = time.time() + seconds
    while time.time() < ends_at and not (CONTAINERS / f"{{name}}.removed").exists():
        time.sleep(0.05)

def start_worker(name):
    spec = find_spec(name)
    (STATE / "stdin.txt").write_bytes(sys.stdin.buffer.read())
    scenario = json.loads((STATE / "scenario.json").read_text())
    workspace, records = find_mount(spec, "/workspace"), find_mount(spec, "/records")
    for relative_path, content in scenario.get("files", {{}}).items():
        (workspace / relative_path).parent.mkdir(parents=True, exist_ok=True)
        (workspace / relative_path).write_text(content)
    for relative_path, target in scenario.get("links", {{}}).items():
        (workspace / relative_path).parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, workspace / relative_path)
    for relative_path in scenario.get("locked", []):
        os.chmod(workspace / relative_path, 0)
    for index, record in enumerate(scenario.get("records", [])):
        (records / f"record-{{index}}.json").write_text(json.dumps(record))
    for line in scenario.get("lines", []):
        print(line, flush=True)
    sys.stderr.write(scenario.get("stderr", ""))
    if scenario.get("sleep"):
        wait_until_removed(name, scenario["sleep"])
    sys.exit(scenario.get("exit_code", 0))

command = arguments[0]
if command == "version":
    if flag("no_docker"):
        fail("Cannot connect to the Docker daemon")
    print("27.3.1" if flag("old_docker") else "28.5.2")
elif command == "image":
    if flag("no_image"):
        fail("No such image")
    print("sha256:fake")
elif command == "network":
    if arguments[1] == "create" and flag("fail_network"):
        fail("could not find an available address pool")
    if arguments[1] == "ls":
        listing = STATE / "network_listing.txt"
        print(listing.read_text() if listing.exists() else "", end="")
elif command == "create":
    name = arguments[arguments.index("--name") + 1]
    if flag(f"fail_create_{{name.rsplit('-', 1)[-1]}}"):
        fail("create failed", 125)
    variables = [option[6:] for option in arguments if option.startswith("--env=")]
    passed = [variable for variable in variables if "=" not in variable]
    spec = {{
        "argv": arguments,
        "mounts": [option[8:] for option in arguments if option.startswith("--mount=")],
        "passed": {{variable: variable in os.environ for variable in passed}},
    }}
    (CONTAINERS / f"{{name}}.json").write_text(json.dumps(spec))
    print(name)
elif command == "start":
    name = arguments[-1]
    if name.endswith("-proxy"):
        if not flag("proxy_silent"):
            print(json.dumps({{"event": "ready", "port": 3128}}), flush=True)
        wait_until_removed(name, 60)
    else:
        start_worker(name)
elif command in ("kill", "rm"):
    for name in [argument for argument in arguments[1:] if not argument.startswith("-")]:
        (CONTAINERS / f"{{name}}.removed").write_text("")
        pid_path = CONTAINERS / f"{{name}}.pid"
        if pid_path.exists():
            try:
                os.kill(int(pid_path.read_text()), signal.SIGTERM)
            except ProcessLookupError:
                pass
    if command == "rm" and flag("fail_rm"):
        fail("removal failed")
elif command == "inspect" and "{{{{.State.Running}}}}" in arguments:
    print("true" if flag("worker_running") else "false")
elif command == "inspect":
    print("true" if flag("oom") else "false")
elif command == "ps":
    print((STATE / "ps_listing.txt").read_text() if flag("ps_listing.txt") else "", end="")
else:
    fail(f"unknown command {{command}}")
"""


class FakeDocker:
    def __init__(self, folder: Path) -> None:
        self.state = folder / "state"
        self.state.mkdir(parents=True)
        self.executable = folder / "docker"
        self.executable.write_text(FAKE_DOCKER.format(python=sys.executable, state=str(self.state)))
        self.executable.chmod(0o755)

    def save_scenario(self, **scenario: Any) -> None:
        lines = [
            line if isinstance(line, str) else json.dumps(line)
            for line in scenario.pop("lines", [])
        ]
        (self.state / "scenario.json").write_text(json.dumps({**scenario, "lines": lines}))

    def save_flag(self, name: str, content: str = "") -> None:
        (self.state / name).write_text(content)

    def read_calls(self) -> list[dict[str, Any]]:
        calls_path = self.state / "calls.jsonl"
        return (
            [json.loads(line) for line in calls_path.read_text().splitlines()]
            if calls_path.exists()
            else []
        )

    def find_commands(self, command: str) -> list[list[str]]:
        return [call["argv"] for call in self.read_calls() if call["argv"][0] == command]

    def find_created_names(self) -> set[str]:
        return {path.stem for path in (self.state / "containers").glob("*.json")}

    def read_spec(self, suffix: str) -> dict[str, Any]:
        paths = sorted((self.state / "containers").glob(f"*-{suffix}.json"))
        return json.loads(paths[-1].read_text())
