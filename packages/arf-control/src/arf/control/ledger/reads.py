"""Finding an idea or a direction again in the Ledger committed at HEAD."""

from collections.abc import Sequence
from dataclasses import dataclass

from arf.control.repo.campaign import CampaignRepo
from arf.control.repo.layout import LEDGER_FILE
from arf.control.repo.logs import to_ledger_entries
from arf.schemas.ledger import (
    DirectionOpened,
    IdeaDropped,
    IdeaKey,
    IdeaRecorded,
    KillVerdictRecorded,
    LedgerEntry,
)
from arf.schemas.tasks.task_types.kill_review import KillVerdict


@dataclass(frozen=True)
class IdeaHistory:
    """Everything the Ledger says about one idea, in the order it was written."""

    recorded: IdeaRecorded
    drops: tuple[IdeaDropped, ...]
    directions: tuple[DirectionOpened, ...]
    verdicts: tuple[KillVerdictRecorded, ...]


def read_ledger(repo: CampaignRepo) -> tuple[LedgerEntry, ...]:
    return to_ledger_entries(repo.git.read_file_at(repo.git.read_head(), LEDGER_FILE) or b"")


def find_idea_history(entries: Sequence[LedgerEntry], key: IdeaKey) -> IdeaHistory | None:
    recorded = next(
        (entry for entry in entries if isinstance(entry, IdeaRecorded) and entry.to_key() == key),
        None,
    )
    if recorded is None:
        return None
    directions = tuple(
        entry for entry in entries if isinstance(entry, DirectionOpened) and entry.idea == key
    )
    direction_ids = {direction.direction_id for direction in directions}
    return IdeaHistory(
        recorded=recorded,
        drops=tuple(
            entry for entry in entries if isinstance(entry, IdeaDropped) and entry.idea == key
        ),
        directions=directions,
        verdicts=tuple(
            verdict
            for direction_id in sorted(direction_ids)
            for verdict in find_direction_verdicts(entries, direction_id)
        ),
    )


def find_direction_verdicts(
    entries: Sequence[LedgerEntry], direction_id: str
) -> tuple[KillVerdictRecorded, ...]:
    return tuple(
        entry
        for entry in entries
        if isinstance(entry, KillVerdictRecorded) and entry.direction_id == direction_id
    )


def is_idea_stopped(history: IdeaHistory) -> bool:
    """Dropped before it became a direction, or one of its directions was killed."""
    is_killed = any(verdict.verdict is KillVerdict.KILL for verdict in history.verdicts)
    return bool(history.drops) or is_killed
