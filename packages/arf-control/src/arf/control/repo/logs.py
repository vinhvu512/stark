"""The two append-only JSONL logs of a campaign repo: events and the Ledger."""

from pydantic import TypeAdapter

from arf.schemas.base import SchemaModel
from arf.schemas.campaign_events import CampaignEvent
from arf.schemas.ledger import LedgerEntry
from arf.schemas.violations import SchemaViolation, to_validated_json

EVENT_ADAPTER: TypeAdapter[CampaignEvent] = TypeAdapter(CampaignEvent)
LEDGER_ADAPTER: TypeAdapter[LedgerEntry] = TypeAdapter(LedgerEntry)


class CorruptRepoError(RuntimeError):
    """Committed content breaks an invariant; never repaired automatically."""

    def __init__(self, problems: tuple[str, ...]) -> None:
        self.problems = problems
        super().__init__("\n".join(problems))


def to_events(content: bytes) -> tuple[CampaignEvent, ...]:
    """Return every event of a log; raise CorruptRepoError on a bad line or id gap."""
    events = _to_lines(content, EVENT_ADAPTER, log_name="events")
    for expected_id, event in enumerate(events, start=1):
        if event.event_id != expected_id:
            raise CorruptRepoError((f"events: line {expected_id} has id {event.event_id}",))
    return events


def to_ledger_entries(content: bytes) -> tuple[LedgerEntry, ...]:
    return _to_lines(content, LEDGER_ADAPTER, log_name="ledger")


def to_jsonl_line(line: SchemaModel) -> bytes:
    return line.model_dump_json().encode("utf-8") + b"\n"


def _to_lines[LineT](
    content: bytes, adapter: TypeAdapter[LineT], *, log_name: str
) -> tuple[LineT, ...]:
    if content and not content.endswith(b"\n"):
        raise CorruptRepoError((f"{log_name}: the last line is not complete",))
    lines: list[LineT] = []
    for number, raw_line in enumerate(content.split(b"\n")[:-1], start=1):
        try:
            lines.append(to_validated_json(adapter, raw_line))
        except SchemaViolation as violation:
            raise CorruptRepoError(
                tuple(f"{log_name}: line {number}: {error}" for error in violation.errors)
            ) from None
    return tuple(lines)
