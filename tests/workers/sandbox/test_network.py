import pytest

from arf.workers.sandbox.network import EgressPlan, build_egress_plan

ANTHROPIC_HOST = "api.anthropic.com:443"
PROXY_VARIABLES = {"HTTPS_PROXY": "http://egress:3128"}


def test_subscription_allows_the_tls_host_and_points_the_worker_at_the_proxy():
    plan = build_egress_plan(frozenset({ANTHROPIC_HOST}), {})
    assert plan == EgressPlan(("--allow", ANTHROPIC_HOST), PROXY_VARIABLES, False)


def test_https_gateway_is_allowed_through_the_proxy_and_not_relayed():
    plan = build_egress_plan(
        frozenset({"gateway.example.com:8443"}),
        {"ANTHROPIC_BASE_URL": "https://gateway.example.com:8443/v1"},
    )
    assert plan.proxy_arguments == ("--allow", "gateway.example.com:8443")
    assert plan.worker_variables == PROXY_VARIABLES
    assert plan.needs_host_alias is False


@pytest.mark.parametrize("local_host", ["localhost", "127.0.0.1", "host.docker.internal", "[::1]"])
def test_local_http_gateway_is_relayed_and_kept_out_of_the_allow_list(local_host: str):
    plan = build_egress_plan(
        frozenset({f"{local_host}:4000", ANTHROPIC_HOST}),
        {"ANTHROPIC_BASE_URL": f"http://{local_host}:4000/prefix"},
    )
    assert plan.proxy_arguments == (
        "--allow",
        ANTHROPIC_HOST,
        "--relay",
        "8080=host.docker.internal:4000",
    )
    assert plan.worker_variables == {
        "ANTHROPIC_BASE_URL": "http://egress:8080/prefix",
        "HTTPS_PROXY": "http://egress:3128",
        "NO_PROXY": "egress",
    }
    assert plan.needs_host_alias is True


def test_relay_alone_points_the_worker_at_no_proxy():
    plan = build_egress_plan(
        frozenset({"localhost:4000"}), {"ANTHROPIC_BASE_URL": "http://localhost:4000"}
    )
    assert plan.proxy_arguments == ("--relay", "8080=host.docker.internal:4000")
    assert plan.worker_variables == {"ANTHROPIC_BASE_URL": "http://egress:8080"}


def test_relay_with_outside_hosts_keeps_model_calls_off_the_proxy():
    plan = build_egress_plan(
        frozenset({"localhost:4000", "api.openalex.org:443"}),
        {"ANTHROPIC_BASE_URL": "http://localhost:4000/v1"},
    )
    assert plan.proxy_arguments == (
        "--allow",
        "api.openalex.org:443",
        "--relay",
        "8080=host.docker.internal:4000",
    )
    assert plan.worker_variables["HTTPS_PROXY"] == "http://egress:3128"
    assert plan.worker_variables["NO_PROXY"] == "egress"


def test_local_http_gateway_without_a_port_relays_to_port_80():
    plan = build_egress_plan(
        frozenset({"localhost:80"}), {"ANTHROPIC_BASE_URL": "http://localhost/v1"}
    )
    assert plan.proxy_arguments == ("--relay", "8080=host.docker.internal:80")
    assert plan.worker_variables == {"ANTHROPIC_BASE_URL": "http://egress:8080/v1"}


def test_http_to_a_remote_host_is_not_relayed():
    plan = build_egress_plan(
        frozenset({"gateway.example.com:80"}),
        {"ANTHROPIC_BASE_URL": "http://gateway.example.com/v1"},
    )
    assert plan.proxy_arguments == ("--allow", "gateway.example.com:80")
    assert plan.worker_variables == PROXY_VARIABLES
    assert plan.needs_host_alias is False


@pytest.mark.parametrize("entry", ["api.anthropic.com", "api.anthropic.com:https", ":443"])
def test_refuses_an_allowed_host_not_written_as_host_and_port(entry: str):
    with pytest.raises(ValueError, match="host:port"):
        build_egress_plan(frozenset({entry}), {})
