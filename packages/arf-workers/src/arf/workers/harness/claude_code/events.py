"""What a Claude Code session reports: its event stream, read into one report."""

import json
from collections.abc import Sequence
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    ValidatorFunctionWrapHandler,
    WrapValidator,
)

from arf.schemas.base import MAX_COUNT, MAX_NUMBER, NonEmptyText

# The model name of messages the CLI writes itself, such as an API error.
SYNTHETIC_MODEL = "<synthetic>"
type Tokens = Annotated[int, Field(ge=0, le=MAX_COUNT)]


def _to_valid_or_none(raw: Any, to_valid: ValidatorFunctionWrapHandler) -> Any:
    try:
        return to_valid(raw)
    except ValidationError:
        return None


# One odd field must not cost us the event around it.
type OrNone[FieldT] = Annotated[FieldT | None, WrapValidator(_to_valid_or_none)]


class SessionReport(NamedTuple):
    """What a session reported; `final` is None when it ended without a final event."""

    final: "FinalEvent | None"
    was_timed_out: bool
    exit_code: int
    stderr: str
    input_tokens: int
    output_tokens: int
    answering_model: str | None


class _Event(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, allow_inf_nan=False)


class _Usage(_Event):
    input_tokens: Tokens = 0
    cache_creation_input_tokens: Tokens | None = 0
    cache_read_input_tokens: Tokens | None = 0
    output_tokens: Tokens = 0

    def calculate_input_tokens(self) -> int:
        cached_tokens = (self.cache_creation_input_tokens, self.cache_read_input_tokens)
        return self.input_tokens + sum(tokens or 0 for tokens in cached_tokens)


class _Message(_Event):
    id: str
    model: NonEmptyText
    usage: OrNone[_Usage] = None


class _AssistantEvent(_Event):
    type: Literal["assistant"]
    message: _Message


class _ModelUsage(_Event):
    input_tokens: Tokens = Field(default=0, alias="inputTokens")
    cache_creation_tokens: Tokens = Field(default=0, alias="cacheCreationInputTokens")
    cache_read_tokens: Tokens = Field(default=0, alias="cacheReadInputTokens")
    output_tokens: Tokens = Field(default=0, alias="outputTokens")

    def calculate_input_tokens(self) -> int:
        return self.input_tokens + self.cache_creation_tokens + self.cache_read_tokens


class FinalEvent(_Event):
    """`is_error` decides: an unknown model ends with subtype "success" and `is_error` true."""

    type: Literal["result"]
    subtype: str
    is_error: bool
    answer_text: OrNone[str] = Field(default=None, alias="result")
    errors: OrNone[tuple[str, ...]] = None
    structured_output: Any = None
    total_cost_usd: OrNone[Annotated[float, Field(ge=0, le=MAX_NUMBER)]] = None
    model_usage: OrNone[dict[str, _ModelUsage]] = Field(default=None, alias="modelUsage")


EVENT_ADAPTER: TypeAdapter[_AssistantEvent | FinalEvent] = TypeAdapter(
    Annotated[_AssistantEvent | FinalEvent, Field(discriminator="type")]
)


def to_report(
    lines: Sequence[str], *, was_timed_out: bool, exit_code: int, stderr: str
) -> SessionReport:
    """Read the event stream; unknown events and broken lines are skipped."""
    final: FinalEvent | None = None
    messages: dict[str, _Message] = {}
    for line in lines:
        match _find_event(line):
            case FinalEvent() as event:
                final = event
            case _AssistantEvent(message=message) if message.model != SYNTHETIC_MODEL:
                # One message arrives as several events with growing usage.
                messages[message.id] = message
            case _:
                continue
    input_tokens, output_tokens = _calculate_tokens(final, list(messages.values()))
    return SessionReport(
        final=final,
        was_timed_out=was_timed_out,
        exit_code=exit_code,
        stderr=stderr,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        answering_model=next((message.model for message in reversed(messages.values())), None),
    )


def _find_event(line: str) -> _AssistantEvent | FinalEvent | None:
    try:
        return EVENT_ADAPTER.validate_python(json.loads(line))
    except (ValueError, RecursionError):
        return None


def _calculate_tokens(final: FinalEvent | None, messages: Sequence[_Message]) -> tuple[int, int]:
    if final is not None and final.model_usage:
        usages: Sequence[_ModelUsage | _Usage] = list(final.model_usage.values())
    else:
        usages = [message.usage for message in messages if message.usage is not None]
    return (
        sum(usage.calculate_input_tokens() for usage in usages),
        sum(usage.output_tokens for usage in usages),
    )
