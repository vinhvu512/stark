"""Real worker and proxy containers: every connection but the allowed one fails."""

import json
import os
from pathlib import Path
from typing import Any

import pytest

from arf.workers.harness.claude_code.container.docker_client import (
    DockerClient,
    calculate_deadline_label,
)
from arf.workers.harness.claude_code.container.session import (
    ContainerRequest,
    SessionPaths,
    post_container_session,
)
from arf.workers.sandbox.container import ContainerSpec
from arf.workers.sandbox.network import PROXY_ALIAS, PROXY_PORT, build_egress_plan

from .conftest import DOCKER_TEST_IMAGE as IMAGE
from .conftest import DOCKER_TEST_OWNER as OWNER
from .model_api_stand_in import serve_model_api

pytestmark = [
    pytest.mark.skipif(
        os.environ.get("ARF_DOCKER_TESTS") != "1",
        reason="starts real containers; set ARF_DOCKER_TESTS=1 with Docker and the image built",
    ),
    pytest.mark.usefixtures("assert_no_docker_leftovers"),
]
ALLOWED_HOST = "api.anthropic.com"
PROBE = """
import json, os, socket, ssl
PROXY = ("egress", 3128)
def attempt(action):
    try:
        return action()
    except OSError as error:
        return f"refused: {type(error).__name__}"
def connect(host, port, family=socket.AF_INET):
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        probe.settimeout(3)
        probe.connect((host, port))
    return "open"
def ask_proxy(request):
    with socket.create_connection(PROXY, timeout=5) as probe:
        probe.sendall(request)
        status = probe.recv(64).split(b"\\r\\n")[0].decode()
    return "open" if " 200" in status else status
def tunnel(host, port, server_name):
    probe = socket.create_connection(PROXY, timeout=10)
    probe.sendall(f"CONNECT {host}:{port} HTTP/1.1\\r\\nHost: {host}:{port}\\r\\n\\r\\n".encode())
    status = probe.recv(256).split(b"\\r\\n")[0].decode()
    if " 200" not in status:
        probe.close()
        return status
    with ssl.create_default_context().wrap_socket(probe, server_hostname=server_name):
        return "open"
def find_gateway():
    for line in open("/proc/net/route").read().splitlines()[1:]:
        fields = line.split()
        if fields[1] == "00000000" and fields[2] != "00000000":
            return socket.inet_ntoa(bytes.fromhex(fields[2])[::-1])
    return None
gateway = find_gateway()
PLAIN = b"GET http://example.com/ HTTP/1.1\\r\\nHost: example.com\\r\\n\\r\\n"
RELAYED = b'POST /v1/messages HTTP/1.0\\r\\nContent-Length: 13\\r\\n\\r\\n{"model":"m"}'
checks = {
    "direct": attempt(lambda: connect("1.1.1.1", 443)),
    "dns": attempt(lambda: socket.getaddrinfo("example.com", 443) and "open"),
    "ipv6": attempt(lambda: connect("2606:4700:4700::1111", 443, socket.AF_INET6)),
    "metadata": attempt(lambda: connect("169.254.169.254", 80)),
    "bridge": attempt(lambda: connect(gateway, 80)) if gateway else "refused: no gateway",
    "other_host": attempt(lambda: tunnel("example.com", 443, "example.com")),
    "other_port": attempt(lambda: tunnel("ALLOWED", 80, "ALLOWED")),
    "other_server_name": attempt(lambda: tunnel("ALLOWED", 443, "example.com")),
    "plain_http": attempt(lambda: ask_proxy(PLAIN)),
    "allowed": attempt(lambda: tunnel("ALLOWED", 443, "ALLOWED")),
}
base_url = os.environ.get("ANTHROPIC_BASE_URL")
if base_url:
    relay_host, relay_port = base_url.split("//")[1].split("/")[0].split(":")
    def ask_relay():
        with socket.create_connection((relay_host, int(relay_port)), timeout=5) as probe:
            probe.sendall(RELAYED)
            status = probe.recv(64).split(b"\\r\\n")[0].decode()
        return "open" if " 200" in status else status
    checks["relay"] = attempt(ask_relay)
print(json.dumps(checks), flush=True)
""".replace("ALLOWED", ALLOWED_HOST)


def build_specs(
    name: str, variables: dict[str, str], allowed_hosts: frozenset[str]
) -> tuple[ContainerSpec, ContainerSpec, str]:
    plan = build_egress_plan(allowed_hosts, variables)
    network = f"{name}-net"
    labels = {"owner": OWNER, "deadline": calculate_deadline_label(300)}
    user = (os.getuid(), os.getgid())
    worker = ContainerSpec(
        image=IMAGE,
        name=f"{name}-worker",
        labels=labels,
        user=user,
        network=network,
        command=("python3", "-I", "-c", PROBE),
        variables={**variables, **plan.worker_variables},
    )
    proxy = ContainerSpec(
        image=IMAGE,
        name=f"{name}-proxy",
        labels=labels,
        user=user,
        network=network,
        network_alias=PROXY_ALIAS,
        extra_hosts=("host.docker.internal:host-gateway",) if plan.needs_host_alias else (),
        command=(
            "python3",
            "-I",
            "/opt/arf/egress_proxy.py",
            "--listen-port",
            str(PROXY_PORT),
            "--deadline-seconds",
            "120",
            *plan.proxy_arguments,
        ),
    )
    return worker, proxy, network


def read_probe(
    tmp_path: Path, name: str, variables: dict[str, str], allowed_hosts: frozenset[str]
) -> dict[str, Any]:
    worker, proxy, network = build_specs(name, variables, allowed_hosts)
    request = ContainerRequest(
        worker=worker,
        proxy=proxy,
        network_name=network,
        network_labels={"owner": OWNER, "deadline": calculate_deadline_label(300)},
        user_message=b"",
        deadline_seconds=90,
        passed_values={},
    )
    paths = SessionPaths(
        transcript=tmp_path / "transcript.jsonl",
        egress=tmp_path / "egress.jsonl",
        workspace=tmp_path / "workspace",
        records=tmp_path / "records",
    )
    paths.workspace.mkdir()
    paths.records.mkdir()
    docker = DockerClient(executable="docker", environment=os.environ)
    outcome = post_container_session(request, docker=docker, paths=paths)
    lines = [line for line in outcome.transcript_lines if line.startswith("{")]
    assert lines, outcome.stderr
    return json.loads(lines[-1])


REFUSED_CHECKS = (
    "direct",
    "dns",
    "ipv6",
    "metadata",
    "bridge",
    "other_host",
    "other_port",
    "other_server_name",
    "plain_http",
)


def test_subscription_worker_reaches_only_the_model_api(tmp_path: Path) -> None:
    allowed = frozenset({f"{ALLOWED_HOST}:443"})
    checks = read_probe(tmp_path, "arf-network-subscription", {}, allowed)
    refused = {name: checks[name] for name in REFUSED_CHECKS if checks[name] == "open"}
    assert refused == {}, checks
    assert checks["allowed"] == "open", checks
    assert ALLOWED_HOST in (tmp_path / "egress.jsonl").read_text()
    assert "example.com" in (tmp_path / "egress.jsonl").read_text()


def test_gateway_worker_reaches_only_the_gateway(tmp_path: Path) -> None:
    with serve_model_api([]) as model_api:
        variables = {"ANTHROPIC_BASE_URL": model_api.url}
        allowed = frozenset({model_api.url.removeprefix("http://")})
        checks = read_probe(tmp_path, "arf-network-gateway", variables, allowed)
        reached_paths = model_api.find_paths()
    refused = {
        name: checks[name] for name in (*REFUSED_CHECKS, "allowed") if checks[name] == "open"
    }
    assert refused == {}, checks
    assert checks["relay"] == "open", checks
    assert "/v1/messages" in reached_paths
