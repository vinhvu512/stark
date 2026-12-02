import json
import socket
from typing import Any

import pytest

from arf.schemas.tasks.catalog import Task
from arf.schemas.tasks.result import FailureKind
from arf.schemas.tasks.validation import to_task
from arf.workers.harness.claude_code.gateway_sign_in import GatewaySignIn, assert_gateway_url
from arf.workers.harness.claude_code.sign_in import COMPETING_VARIABLES, SignInError

from .gateway_stand_in import ADMIN_KEY, TASK_KEY, StandInGateway
from .no_tool.conftest import SAMPLES

MODEL = "claude-sonnet-5-5"


@pytest.fixture
def task() -> Task:
    return to_task((SAMPLES / "tournament" / "task.json").read_text())


def build_sign_in(gateway_url: str, **edits: Any) -> GatewaySignIn:
    return GatewaySignIn(
        gateway_url=gateway_url,
        environment={"ARF_GATEWAY_ADMIN_KEY": ADMIN_KEY},
        request_timeout_seconds=2,
        **edits,
    )


def find_closed_port_url() -> str:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{probe.getsockname()[1]}"


def test_key_request_carries_the_task_limits_and_the_admin_key(
    gateway: StandInGateway, task: Task
) -> None:
    build_sign_in(gateway.url).get_credential(task, model=MODEL)
    [request] = gateway.received
    assert request.path == "/key/generate"
    assert request.authorization == f"Bearer {ADMIN_KEY}"
    assert request.body == {
        "models": [MODEL],
        "max_budget": task.limits.max_cost_usd,
        "duration": f"{task.limits.max_wall_seconds + 300}s",
        "allowed_routes": ["/v1/messages", "/v1/messages/count_tokens"],
        "metadata": {"arf_task_id": task.task_id, "arf_campaign_id": task.campaign_id},
    }


def test_key_margin_extends_the_key_lifetime(gateway: StandInGateway, task: Task) -> None:
    build_sign_in(gateway.url, key_margin_seconds=60).get_credential(task, model=MODEL)
    assert gateway.received[0].body["duration"] == f"{task.limits.max_wall_seconds + 60}s"


def test_credential_points_the_session_at_the_gateway(gateway: StandInGateway, task: Task) -> None:
    credential = build_sign_in(gateway.url).get_credential(task, model=MODEL)
    assert credential.mode == "gateway"
    assert credential.variables == {
        "ANTHROPIC_BASE_URL": gateway.url,
        "ANTHROPIC_AUTH_TOKEN": TASK_KEY,
        "ANTHROPIC_MODEL": MODEL,
        "ANTHROPIC_SMALL_FAST_MODEL": MODEL,
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": MODEL,
        "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS": "1",
    }
    assert credential.allowed_hosts == {gateway.url.removeprefix("http://")}
    assert credential.secrets == (TASK_KEY, ADMIN_KEY)


def test_custom_admin_key_variable_is_read(gateway: StandInGateway, task: Task) -> None:
    GatewaySignIn(
        gateway_url=gateway.url,
        environment={"MY_ADMIN": ADMIN_KEY},
        admin_key_variable="MY_ADMIN",
    ).get_credential(task, model=MODEL)
    assert gateway.received[0].authorization == f"Bearer {ADMIN_KEY}"


@pytest.mark.parametrize("admin_key", [None, "", "  "])
def test_missing_admin_key_stops_before_any_request(admin_key: str | None) -> None:
    environment = {} if admin_key is None else {"ARF_GATEWAY_ADMIN_KEY": admin_key}
    with pytest.raises(SignInError, match="ARF_GATEWAY_ADMIN_KEY") as raised:
        GatewaySignIn(gateway_url="https://gateway.example.com", environment=environment)
    assert raised.value.kind == FailureKind.AUTH_FAILED


@pytest.mark.parametrize("competing", COMPETING_VARIABLES)
def test_host_credential_that_would_be_billed_instead_stops_everything(competing: str) -> None:
    with pytest.raises(SignInError, match=competing):
        GatewaySignIn(
            gateway_url="https://gateway.example.com",
            environment={"ARF_GATEWAY_ADMIN_KEY": ADMIN_KEY, competing: "x"},
        )


@pytest.mark.parametrize(
    "gateway_url",
    [
        "http://gateway.example.com",
        "http://10.0.0.5:4000",
        "ftp://localhost",
        "https://user:pass@gateway.example.com",
        "https://gateway.example.com?team=a",
        "https://gateway.example.com#top",
        "https://",
        "gateway.example.com",
    ],
)
def test_unsafe_gateway_url_is_refused(gateway_url: str) -> None:
    with pytest.raises(ValueError, match="gateway_url"):
        build_sign_in(gateway_url)


@pytest.mark.parametrize(
    ("gateway_url", "host_and_port"),
    [
        ("https://gateway.example.com", "gateway.example.com:443"),
        ("https://gateway.example.com:8443/litellm/", "gateway.example.com:8443"),
        ("http://localhost:4000", "localhost:4000"),
        ("http://127.0.0.1", "127.0.0.1:80"),
        ("http://[::1]:4000", "[::1]:4000"),
        ("http://host.docker.internal:4000", "host.docker.internal:4000"),
    ],
)
def test_safe_gateway_url_is_accepted(gateway_url: str, host_and_port: str) -> None:
    build_sign_in(gateway_url)
    base_url, accepted_host_and_port = assert_gateway_url(gateway_url)
    assert accepted_host_and_port == host_and_port
    assert base_url == gateway_url.rstrip("/")


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (401, FailureKind.AUTH_FAILED),
        (403, FailureKind.AUTH_FAILED),
        (429, FailureKind.RATE_LIMITED),
        (400, FailureKind.NOT_STARTED),
        (500, FailureKind.NOT_STARTED),
        (503, FailureKind.NOT_STARTED),
    ],
)
def test_gateway_error_status_maps_to_failure_kind(
    gateway: StandInGateway, task: Task, status: int, kind: FailureKind
) -> None:
    gateway.status = status
    with pytest.raises(SignInError) as raised:
        build_sign_in(gateway.url).get_credential(task, model=MODEL)
    assert raised.value.kind == kind
    assert str(status) in str(raised.value)


def test_unreachable_gateway_has_not_started(task: Task) -> None:
    with pytest.raises(SignInError) as raised:
        build_sign_in(find_closed_port_url()).get_credential(task, model=MODEL)
    assert raised.value.kind == FailureKind.NOT_STARTED
    assert ADMIN_KEY not in str(raised.value)


@pytest.mark.parametrize("raw_reply", [b"not json", b"[]", b"{}", b'{"key": "  "}', b'{"key": 7}'])
def test_reply_without_a_usable_key_has_not_started(
    gateway: StandInGateway, task: Task, raw_reply: bytes
) -> None:
    gateway.raw_reply = raw_reply
    with pytest.raises(SignInError) as raised:
        build_sign_in(gateway.url).get_credential(task, model=MODEL)
    assert raised.value.kind == FailureKind.NOT_STARTED


@pytest.mark.parametrize(
    "edits",
    [
        {"max_budget": None},
        {"max_budget": 1_000_000},
        {"max_budget": "5"},
        {"models": ["another-model"]},
        {"models": [MODEL, "another-model"]},
        {"expires": "", "duration": None},
        {"allowed_routes": None},
        {"allowed_routes": []},
        {"allowed_routes": ["/v1/messages", "/key/generate"]},
    ],
)
def test_key_without_the_requested_limits_is_deleted_and_refused(
    gateway: StandInGateway, task: Task, edits: dict[str, Any]
) -> None:
    gateway.reply_edits = edits
    with pytest.raises(SignInError) as raised:
        build_sign_in(gateway.url).get_credential(task, model=MODEL)
    assert raised.value.kind == FailureKind.NOT_STARTED
    assert gateway.paths() == ["/key/generate", "/key/delete"]
    assert gateway.received[1].body == {"keys": [TASK_KEY]}
    assert TASK_KEY not in str(raised.value)


def test_redirect_is_not_followed(gateway: StandInGateway, task: Task) -> None:
    gateway.status = 307
    with pytest.raises(SignInError) as raised:
        build_sign_in(gateway.url).get_credential(task, model=MODEL)
    assert raised.value.kind == FailureKind.NOT_STARTED
    assert gateway.redirect_hits == 0


def test_revoke_deletes_the_task_key(gateway: StandInGateway, task: Task) -> None:
    sign_in = build_sign_in(gateway.url)
    sign_in.revoke_credential(sign_in.get_credential(task, model=MODEL))
    delete = gateway.received[-1]
    assert delete.path == "/key/delete"
    assert delete.authorization == f"Bearer {ADMIN_KEY}"
    assert delete.body == {"keys": [TASK_KEY]}
    assert sign_in.revocation_failures == ()


def test_revoke_against_a_dead_gateway_records_the_failure(
    gateway: StandInGateway, task: Task
) -> None:
    sign_in = build_sign_in(gateway.url)
    credential = sign_in.get_credential(task, model=MODEL)
    dead_sign_in = build_sign_in(find_closed_port_url())
    dead_sign_in.revoke_credential(credential)
    assert len(dead_sign_in.revocation_failures) == 1
    assert "unreachable" in dead_sign_in.revocation_failures[0]


def test_revoke_records_an_error_answer_without_raising(
    gateway: StandInGateway, task: Task
) -> None:
    sign_in = build_sign_in(gateway.url)
    credential = sign_in.get_credential(task, model=MODEL)
    gateway.status = 500
    sign_in.revoke_credential(credential)
    assert len(sign_in.revocation_failures) == 1
    assert "500" in sign_in.revocation_failures[0]


def test_revoke_of_a_credential_without_a_key_is_recorded(
    task: Task, gateway: StandInGateway
) -> None:
    sign_in = build_sign_in(gateway.url)
    credential = sign_in.get_credential(task, model=MODEL)
    sign_in.revoke_credential(credential._replace(variables={}))
    assert len(sign_in.revocation_failures) == 1
    assert gateway.paths() == ["/key/generate"]


def test_no_secret_reaches_an_error_or_a_recorded_failure(
    gateway: StandInGateway, task: Task
) -> None:
    gateway.raw_reply = json.dumps({"key": TASK_KEY, "detail": ADMIN_KEY}).encode()
    sign_in = build_sign_in(gateway.url)
    with pytest.raises(SignInError) as refused:
        sign_in.get_credential(task, model=MODEL)
    gateway.raw_reply = None
    credential = sign_in.get_credential(task, model=MODEL)
    gateway.status = 401
    sign_in.revoke_credential(credential)
    gateway.status = 429
    with pytest.raises(SignInError) as rate_limited:
        sign_in.get_credential(task, model=MODEL)
    texts = [str(refused.value), str(rate_limited.value), *sign_in.revocation_failures]
    for text in texts:
        assert ADMIN_KEY not in text
        assert TASK_KEY not in text
