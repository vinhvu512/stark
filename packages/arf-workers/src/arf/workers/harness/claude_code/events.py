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


class TokenCounts(NamedTuple):
    """Writing to the cache is new input; only reading from it is cached input."""

    new_input: int
    cached_input: int
    output: int


class SessionReport(NamedTuple):
    """What a session reported; `final` is None when it ended without one valid final event.

    `api_errors` are the API error names the session met, oldest first, such as "rate_limit".
    `stream_problem` says why the stream itself cannot be trusted, such as two final events.
    `models` holds every model the session named, in messages and in the final usage.
    """

    final: "FinalEvent | None"
    was_timed_out: bool
    exit_code: int
    stderr: str
    tokens: TokenCounts
    answering_model: str | None
    api_errors: tuple[str, ...] = ()
    stream_problem: str | None = None
    models: frozenset[str] = frozenset()


class _Event(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, allow_inf_nan=False)


class _Usage(_Event):
    input_tokens: Tokens = 0
    cache_creation_input_tokens: Tokens | None = 0
    cache_read_input_tokens: Tokens | None = 0
    output_tokens: Tokens = 0

    def to_token_counts(self) -> TokenCounts:
        return TokenCounts(
            new_input=self.input_tokens + (self.cache_creation_input_tokens or 0),
            cached_input=self.cache_read_input_tokens or 0,
            output=self.output_tokens,
        )


class _Message(_Event):
    id: str
    model: NonEmptyText
    usage: OrNone[_Usage] = None


class _AssistantEvent(_Event):
    type: Literal["assistant"]
    message: _Message
    error: OrNone[str] = None


class _SystemEvent(_Event):
    """`api_retry` events name the API error a request met; `init` starts a session."""

    type: Literal["system"]
    subtype: OrNone[str] = None
    error: OrNone[str] = None


class _ModelUsage(_Event):
    input_tokens: Tokens = Field(default=0, alias="inputTokens")
    cache_creation_tokens: Tokens = Field(default=0, alias="cacheCreationInputTokens")
    cache_read_tokens: Tokens = Field(default=0, alias="cacheReadInputTokens")
    output_tokens: Tokens = Field(default=0, alias="outputTokens")

    def to_token_counts(self) -> TokenCounts:
        return TokenCounts(
            new_input=self.input_tokens + self.cache_creation_tokens,
            cached_input=self.cache_read_tokens,
            output=self.output_tokens,
        )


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
    api_error_status: OrNone[int] = None


type _StreamEvent = _AssistantEvent | _SystemEvent | FinalEvent
EVENT_ADAPTER: TypeAdapter[_StreamEvent] = TypeAdapter(
    Annotated[_StreamEvent, Field(discriminator="type")]
)


def to_report(
    lines: Sequence[str], *, was_timed_out: bool, exit_code: int, stderr: str
) -> SessionReport:
    """Read the event stream; unknown events and broken lines are skipped."""
    events = [event for event in map(_find_event, lines) if event is not None]
    finals = [event for event in events if isinstance(event, FinalEvent)]
    # A second final event can only be forged, so none of them is believed.
    final = finals[0] if len(finals) == 1 else None
    messages = _to_messages(events)
    return SessionReport(
        final=final,
        was_timed_out=was_timed_out,
        exit_code=exit_code,
        stderr=stderr,
        tokens=_calculate_tokens(final, list(messages.values())),
        answering_model=next((message.model for message in reversed(messages.values())), None),
        api_errors=_to_api_errors(events),
        stream_problem=_find_stream_problem(events, final_count=len(finals)),
        models=_to_models(list(messages.values()), final),
    )


def _to_models(messages: Sequence[_Message], final: FinalEvent | None) -> frozenset[str]:
    """Every model a message names, and every model the final usage counts."""
    final_models = frozenset(final.model_usage or {}) if final is not None else frozenset[str]()
    return frozenset(message.model for message in messages) | final_models


def _find_event(line: str) -> _StreamEvent | None:
    try:
        return EVENT_ADAPTER.validate_python(json.loads(line))
    except (ValueError, RecursionError):
        return None


def _to_messages(events: Sequence[_StreamEvent]) -> dict[str, _Message]:
    messages: dict[str, _Message] = {}
    for event in events:
        if isinstance(event, _AssistantEvent) and event.message.model != SYNTHETIC_MODEL:
            # One message arrives as several events with growing usage.
            messages[event.message.id] = event.message
    return messages


def _to_api_errors(events: Sequence[_StreamEvent]) -> tuple[str, ...]:
    api_errors: list[str] = []
    for event in events:
        match event:
            case _SystemEvent(subtype="api_retry", error=str(error)) if error:
                api_errors.append(error)
            case _AssistantEvent(error=str(error)) if error:
                api_errors.append(error)
            case _:
                continue
    return tuple(api_errors)


def _find_stream_problem(events: Sequence[_StreamEvent], *, final_count: int) -> str | None:
    start_count = sum(
        1 for event in events if isinstance(event, _SystemEvent) and event.subtype == "init"
    )
    if final_count > 1:
        return f"the session wrote {final_count} final events"
    if start_count > 1:
        return f"the session started {start_count} times"
    return None


def _calculate_tokens(final: FinalEvent | None, messages: Sequence[_Message]) -> TokenCounts:
    if final is not None and final.model_usage:
        usages: Sequence[_ModelUsage | _Usage] = list(final.model_usage.values())
    else:
        usages = [message.usage for message in messages if message.usage is not None]
    counts = [usage.to_token_counts() for usage in usages]
    return TokenCounts(
        new_input=sum(count.new_input for count in counts),
        cached_input=sum(count.cached_input for count in counts),
        output=sum(count.output for count in counts),
    )
