"""How a Claude Code session pays for the model: a subscription token or a gateway key."""

from collections.abc import Mapping
from typing import NamedTuple, Protocol

from arf.schemas.events import SignInMode
from arf.schemas.tasks.catalog import Task
from arf.schemas.tasks.result import FailureKind

SUBSCRIPTION_TOKEN_VARIABLE = "CLAUDE_CODE_OAUTH_TOKEN"
# Claude Code prefers each of these over a subscription token, so one left on the host would be
# billed in its place.
COMPETING_VARIABLES = (
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_BASE_URL",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
)
ANTHROPIC_API_HOST = "api.anthropic.com:443"


class SignInError(Exception):
    """No session may start; `kind` says whether to wait, retry or fix the setup."""

    def __init__(self, reason: str, *, kind: FailureKind = FailureKind.AUTH_FAILED) -> None:
        super().__init__(reason)
        self.kind = kind


class SessionCredential(NamedTuple):
    """What one session gets: the variables to set, where it may connect, what must never leak.

    `allowed_hosts` are `host:port` pairs. `secrets` are values the adapter scans the session's
    output for before trusting it.
    """

    mode: SignInMode
    variables: Mapping[str, str]
    allowed_hosts: frozenset[str]
    secrets: tuple[str, ...]


class SignIn(Protocol):
    def get_credential(self, task: Task, *, model: str) -> SessionCredential:
        """Return the credential of one session of `task` on `model`; raise SignInError if none."""
        ...

    def revoke_credential(self, credential: SessionCredential) -> None:
        """End what `get_credential` issued; called once the session is over, also on failure."""
        ...


class SubscriptionSignIn:
    """A Claude subscription: the long-lived token `claude setup-token` prints."""

    def __init__(self, environment: Mapping[str, str]) -> None:
        assert_no_competing_credential(environment)
        token = environment.get(SUBSCRIPTION_TOKEN_VARIABLE, "").strip()
        if not token:
            raise SignInError(f"{SUBSCRIPTION_TOKEN_VARIABLE} is not set")
        self._token = token

    def get_credential(self, task: Task, *, model: str) -> SessionCredential:
        return SessionCredential(
            mode=SignInMode.SUBSCRIPTION,
            variables={
                SUBSCRIPTION_TOKEN_VARIABLE: self._token,
                # WebFetch reads pages with the small model; pinned so a session runs on one model.
                "ANTHROPIC_SMALL_FAST_MODEL": model,
                "ANTHROPIC_DEFAULT_HAIKU_MODEL": model,
            },
            allowed_hosts=frozenset({ANTHROPIC_API_HOST}),
            secrets=(self._token,),
        )

    def revoke_credential(self, credential: SessionCredential) -> None:
        """A subscription token outlives its sessions; it is revoked by hand on claude.ai."""


def assert_no_competing_credential(environment: Mapping[str, str]) -> None:
    """Raise SignInError when the host holds a credential Claude Code would bill instead."""
    competing = [name for name in COMPETING_VARIABLES if environment.get(name, "").strip()]
    if competing:
        raise SignInError(f"unset {', '.join(competing)}: it would be billed instead")
