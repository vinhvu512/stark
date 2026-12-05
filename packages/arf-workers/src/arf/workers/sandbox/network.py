"""Where a worker may connect: the egress proxy's arguments and the worker's proxy settings."""

from collections.abc import Mapping
from typing import NamedTuple
from urllib.parse import SplitResult, urlsplit, urlunsplit

PROXY_ALIAS = "egress"
PROXY_PORT = 3128
RELAY_PORT = 8080
HOST_ALIAS = "host.docker.internal"
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", HOST_ALIAS})
BASE_URL_VARIABLE = "ANTHROPIC_BASE_URL"
PROXY_VARIABLE = "HTTPS_PROXY"
PROXY_URL = f"http://{PROXY_ALIAS}:{PROXY_PORT}"


class EgressPlan(NamedTuple):
    """`worker_variables` replace any credential variable of the same name."""

    proxy_arguments: tuple[str, ...]
    worker_variables: Mapping[str, str]
    needs_host_alias: bool


def build_egress_plan(
    allowed_hosts: frozenset[str], credential_variables: Mapping[str, str]
) -> EgressPlan:
    """Return the plan; raise ValueError for a host that is not written `host:port`.

    TLS leaves through CONNECT. Plain http is relayed, and only to a gateway on this machine.
    """
    local_gateway = _find_local_http_gateway(credential_variables.get(BASE_URL_VARIABLE))
    if local_gateway is None:
        return EgressPlan(
            proxy_arguments=_build_allow_arguments(allowed_hosts),
            worker_variables={PROXY_VARIABLE: PROXY_URL},
            needs_host_alias=False,
        )
    gateway_port = local_gateway.port or 80
    hostname = local_gateway.hostname or ""
    host_key = f"[{hostname}]" if ":" in hostname else hostname
    remaining_hosts = allowed_hosts - {f"{host_key}:{gateway_port}"}
    relayed_url = urlunsplit(("http", f"{PROXY_ALIAS}:{RELAY_PORT}", local_gateway.path, "", ""))
    # Claude Code would send its plain-http model calls through HTTPS_PROXY too; NO_PROXY keeps
    # them on the relay.
    proxy_variables = (
        {PROXY_VARIABLE: PROXY_URL, "NO_PROXY": PROXY_ALIAS} if remaining_hosts else {}
    )
    return EgressPlan(
        proxy_arguments=(
            *_build_allow_arguments(remaining_hosts),
            "--relay",
            f"{RELAY_PORT}={HOST_ALIAS}:{gateway_port}",
        ),
        worker_variables={BASE_URL_VARIABLE: relayed_url, **proxy_variables},
        needs_host_alias=True,
    )


def _build_allow_arguments(allowed_hosts: frozenset[str]) -> tuple[str, ...]:
    arguments: list[str] = []
    for allowed_host in sorted(allowed_hosts):
        host, separator, port = allowed_host.rpartition(":")
        if not separator or not host or not port.isdigit():
            raise ValueError(f"{allowed_host!r}: an allowed host is written host:port")
        arguments += ["--allow", allowed_host]
    return tuple(arguments)


def _find_local_http_gateway(base_url: str | None) -> SplitResult | None:
    if base_url is None:
        return None
    parts = urlsplit(base_url)
    if parts.scheme != "http" or parts.hostname not in LOCAL_HOSTS:
        return None
    return parts
