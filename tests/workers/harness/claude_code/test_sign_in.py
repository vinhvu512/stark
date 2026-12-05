import pytest

from arf.schemas.tasks.catalog import Task
from arf.schemas.tasks.validation import to_task
from arf.workers.harness.claude_code.sign_in import (
    COMPETING_VARIABLES,
    SignInError,
    SubscriptionSignIn,
)

from .no_tool.conftest import SAMPLES

TOKEN = "subscription-token-for-tests"


@pytest.fixture
def task() -> Task:
    return to_task((SAMPLES / "tournament" / "task.json").read_text())


def test_subscription_credential_holds_the_token_and_pins_the_small_model(task: Task) -> None:
    credential = SubscriptionSignIn({"CLAUDE_CODE_OAUTH_TOKEN": TOKEN}).get_credential(
        task, model="m"
    )
    assert credential.mode == "subscription"
    assert credential.variables == {
        "CLAUDE_CODE_OAUTH_TOKEN": TOKEN,
        "ANTHROPIC_SMALL_FAST_MODEL": "m",
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": "m",
    }
    assert credential.secrets == (TOKEN,)
    assert credential.allowed_hosts == {"api.anthropic.com:443"}


@pytest.mark.parametrize("token", [None, "", "  "])
def test_missing_token_stops_before_any_session(token: str | None) -> None:
    environment = {} if token is None else {"CLAUDE_CODE_OAUTH_TOKEN": token}
    with pytest.raises(SignInError, match="CLAUDE_CODE_OAUTH_TOKEN"):
        SubscriptionSignIn(environment)


@pytest.mark.parametrize("competing", COMPETING_VARIABLES)
def test_credential_that_would_be_billed_instead_stops_everything(competing: str) -> None:
    with pytest.raises(SignInError, match=competing):
        SubscriptionSignIn({"CLAUDE_CODE_OAUTH_TOKEN": TOKEN, competing: "x"})


def test_error_never_quotes_the_token() -> None:
    with pytest.raises(SignInError) as raised:
        SubscriptionSignIn({"CLAUDE_CODE_OAUTH_TOKEN": TOKEN, "ANTHROPIC_API_KEY": "key-x"})
    assert TOKEN not in str(raised.value)
    assert "key-x" not in str(raised.value)
