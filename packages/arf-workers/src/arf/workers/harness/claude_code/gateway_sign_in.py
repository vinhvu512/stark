"""Gateway sign-in: a LiteLLM proxy holds the provider key and issues one key per task."""

import json
import re
from collections.abc import Mapping
from email.message import Message
from http.client import HTTPException
from typing import IO, cast
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, OpenerDirector, Request, build_opener

from arf.schemas.events import SignInMode
from arf.schemas.tasks.catalog import Task
from arf.schemas.tasks.result import FailureKind
from arf.workers.harness.claude_code.sign_in import (
    SessionCredential,
    SignInError,
    assert_no_competing_credential,
)

ADMIN_KEY_VARIABLE = "ARF_GATEWAY_ADMIN_KEY"
TOKEN_VARIABLE = "ANTHROPIC_AUTH_TOKEN"
ALLOWED_ROUTES = ("/v1/messages", "/v1/messages/count_tokens")
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "host.docker.internal"})
DEFAULT_PORTS = {"http": 80, "https": 443}
MAX_REASON_CHARACTERS = 200
MAX_REPLY_BYTES = 1_000_000


class _RefuseRedirects(HTTPRedirectHandler):
    """Answer a redirect with its 3xx error: following it could carry the admin key elsewhere."""

    # gate-disable-next-line max-params -- urllib sets this override's signature
    def redirect_request(
        self,
        req: Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: Message,
        newurl: str,
    ) -> Request | None:
        return None


class GatewaySignIn:
    """A LiteLLM proxy: one virtual key per task, limited in budget, lifetime, model and routes."""

    def __init__(
        self,
        *,
        gateway_url: str,
        environment: Mapping[str, str],
        admin_key_variable: str = ADMIN_KEY_VARIABLE,
        key_margin_seconds: int = 300,
        request_timeout_seconds: float = 10,
    ) -> None:
        assert_no_competing_credential(environment)
        admin_key = environment.get(admin_key_variable, "").strip()
        if not admin_key:
            raise SignInError(f"{admin_key_variable} is not set")
        self._base_url, self._host_and_port = to_gateway_address(gateway_url)
        self._admin_key = admin_key
        self._key_margin_seconds = key_margin_seconds
        self._request_timeout_seconds = request_timeout_seconds
        self._opener: OpenerDirector = build_opener(_RefuseRedirects)
        self._revocation_failures: list[str] = []

    @property
    def revocation_failures(self) -> tuple[str, ...]:
        return tuple(self._revocation_failures)

    def get_credential(self, task: Task, *, model: str) -> SessionCredential:
        limits = task.limits
        reply = self._post_json(
            "/key/generate",
            {
                "models": [model],
                "max_budget": limits.max_cost_usd,
                "duration": f"{limits.max_wall_seconds + self._key_margin_seconds}s",
                "allowed_routes": list(ALLOWED_ROUTES),
                "metadata": {"arf_task_id": task.task_id, "arf_campaign_id": task.campaign_id},
            },
        )
        key = reply.get("key")
        if not isinstance(key, str) or not key.strip():
            raise SignInError("gateway reply holds no key", kind=FailureKind.NOT_STARTED)
        unmet_limit = find_unmet_limit(reply, model=model, max_budget=limits.max_cost_usd)
        if unmet_limit is not None:
            self._delete_key(key)
            raise SignInError(
                f"gateway issued a key without the requested {unmet_limit}",
                kind=FailureKind.NOT_STARTED,
            )
        return SessionCredential(
            mode=SignInMode.GATEWAY,
            variables={
                "ANTHROPIC_BASE_URL": self._base_url,
                TOKEN_VARIABLE: key,
                "ANTHROPIC_MODEL": model,
                "ANTHROPIC_SMALL_FAST_MODEL": model,
                "ANTHROPIC_DEFAULT_HAIKU_MODEL": model,
                "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS": "1",
            },
            allowed_hosts=frozenset({self._host_and_port}),
            secrets=(key, self._admin_key),
        )

    def revoke_credential(self, credential: SessionCredential) -> None:
        """Delete the task key; a failure is recorded, not raised, because the key still expires."""
        key = credential.variables.get(TOKEN_VARIABLE, "")
        if not key:
            self._revocation_failures.append("credential holds no key to delete")
            return
        self._delete_key(key)

    def _delete_key(self, key: str) -> None:
        try:
            self._post("/key/delete", {"keys": [key]})
        except SignInError as error:
            self._revocation_failures.append(self._to_safe_text(str(error), key))

    def _post_json(self, path: str, body: Mapping[str, object]) -> Mapping[str, object]:
        raw_reply = self._post(path, body)
        try:
            reply = json.loads(raw_reply)
        except ValueError:
            raise SignInError("gateway reply is not JSON", kind=FailureKind.NOT_STARTED) from None
        if not isinstance(reply, dict):
            raise SignInError("gateway reply is not a JSON object", kind=FailureKind.NOT_STARTED)
        return cast(Mapping[str, object], reply)

    def _post(self, path: str, body: Mapping[str, object]) -> bytes:
        request = Request(  # noqa: S310 - the scheme is checked in to_gateway_address
            self._base_url + path,
            data=json.dumps(body).encode(),
            method="POST",
            headers={
                "Authorization": f"Bearer {self._admin_key}",
                "Content-Type": "application/json",
            },
        )
        try:
            with self._opener.open(request, timeout=self._request_timeout_seconds) as reply:
                return reply.read(MAX_REPLY_BYTES)
        except HTTPError as error:
            reason = self._to_safe_text(f"{error.code} {error.reason}")
            raise SignInError(
                f"gateway answered {reason}", kind=to_failure_kind(error.code)
            ) from None
        except (URLError, HTTPException, OSError) as error:
            reason = self._to_safe_text(str(getattr(error, "reason", error)))
            raise SignInError(
                f"gateway unreachable: {reason}", kind=FailureKind.NOT_STARTED
            ) from None

    def _to_safe_text(self, text: str, *secrets: str) -> str:
        for secret in (self._admin_key, *secrets):
            text = text.replace(secret, "***")
        printable = re.sub(r"[^\x20-\x7e]", "?", text)
        return printable[:MAX_REASON_CHARACTERS]


def to_gateway_address(gateway_url: str) -> tuple[str, str]:
    """Return the gateway's base URL and its `host:port`; raise ValueError if either is unsafe."""
    parts = urlsplit(gateway_url)
    if parts.scheme not in DEFAULT_PORTS:
        raise ValueError("gateway_url must start with https:// (or http:// for a local gateway)")
    host = parts.hostname
    if not host:
        raise ValueError("gateway_url has no host")
    if "@" in parts.netloc:
        raise ValueError("gateway_url must not hold a user name or password")
    if parts.query or parts.fragment:
        raise ValueError("gateway_url must not hold a query or a fragment")
    if parts.scheme == "http" and host not in LOCAL_HOSTS:
        raise ValueError(f"gateway_url uses http:// for {host}; only a local gateway may")
    port = parts.port or DEFAULT_PORTS[parts.scheme]
    host_and_port = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
    return gateway_url.rstrip("/"), host_and_port


def to_failure_kind(status_code: int) -> FailureKind:
    if status_code in (401, 403):
        return FailureKind.AUTH_FAILED
    if status_code == 429:
        return FailureKind.RATE_LIMITED
    return FailureKind.NOT_STARTED


def find_unmet_limit(reply: Mapping[str, object], *, model: str, max_budget: float) -> str | None:
    """Name the first limit the gateway's reply does not state as requested, or None."""
    stated_budget = reply.get("max_budget")
    if isinstance(stated_budget, bool) or not isinstance(stated_budget, int | float):
        return "budget"
    if stated_budget > max_budget:
        return "budget"
    if reply.get("models") != [model]:
        return "model"
    if not (reply.get("expires") or reply.get("duration")):
        return "expiry"
    stated_routes = reply.get("allowed_routes")
    if not isinstance(stated_routes, list) or not stated_routes:
        return "route limit"
    if not set(cast(list[object], stated_routes)) <= set(ALLOWED_ROUTES):
        return "route limit"
    return None
