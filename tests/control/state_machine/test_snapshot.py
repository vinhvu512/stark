from datetime import UTC, datetime
from pathlib import Path

import pytest

from arf.control.config.merged_file import read_merged_config
from arf.control.repo.campaign import create_campaign_repo, open_campaign_repo
from arf.control.repo.git import GitRepo
from arf.control.repo.layout import CAMPAIGN_STATE_FILE, to_direction_state_path
from arf.control.repo.logs import CorruptRepoError
from arf.control.repo.step import EventDraft, RepoFile, Step
from arf.control.state_machine.snapshot import (
    CampaignSnapshot,
    build_snapshot_from_events,
    build_starting_snapshot,
    read_snapshot,
    to_state_file_content,
)
from arf.schemas.campaign_events import CampaignEvent, CampaignEventType
from arf.schemas.campaign_state import (
    CampaignStage,
    CampaignState,
    DirectionStage,
    DirectionState,
    ResumableStage,
    Transition,
    TransitionLevel,
)
from arf.schemas.ledger import DirectionOpened, LedgerEntry

from .conftest import REASON, build_campaign, build_idea

MERGED_CONFIG = Path(__file__).resolve().parents[1] / "config" / "merged_config_v1.json"
SAVED_AT = datetime(2026, 12, 2, 6, 0, tzinfo=UTC)
Campaign = CampaignStage
Direction = DirectionStage


def fixed_now() -> datetime:
    return SAVED_AT


def build_event(event_id: int, event_type: CampaignEventType, **fields: object) -> CampaignEvent:
    return CampaignEvent.model_validate(
        {
            "event_id": event_id,
            "event_type": event_type,
            "timestamp": SAVED_AT,
            "campaign_id": "camp-1",
            "step_sha256": f"{event_id:x}" * 64,
            "reason": REASON,
            **fields,
        }
    )


def build_campaign_event(event_id: int, from_stage: Campaign, to_stage: Campaign) -> CampaignEvent:
    transition = Transition(
        level=TransitionLevel.CAMPAIGN, from_state=from_stage, to_state=to_stage
    )
    return build_event(event_id, CampaignEventType.DECISION, transition=transition)


def build_direction_event(
    event_id: int,
    event_type: CampaignEventType,
    from_stage: Direction | None,
    to_stage: Direction,
    *,
    paused_at: ResumableStage | None = None,
) -> CampaignEvent:
    transition = Transition(
        level=TransitionLevel.DIRECTION,
        from_state=from_stage,
        to_state=to_stage,
        paused_at=paused_at,
    )
    return build_event(event_id, event_type, transition=transition, direction_id="d001")


def build_opened_entry(event_id: int) -> LedgerEntry:
    return DirectionOpened(
        kind="direction_opened", event_id=event_id, direction_id="d001", idea=build_idea(1)
    )


@pytest.fixture
def campaign_path(tmp_path: Path) -> Path:
    path = tmp_path / "camp-1"
    config = read_merged_config(MERGED_CONFIG)
    create_campaign_repo(path, campaign_id="camp-1", config=config, now=fixed_now)
    return path


def test_an_empty_log_replays_to_the_starting_snapshot() -> None:
    assert build_snapshot_from_events((), ()) == build_starting_snapshot()


def test_events_without_a_transition_leave_the_starting_snapshot() -> None:
    created = build_event(1, CampaignEventType.CAMPAIGN_CREATED, reason=None)
    noted = build_event(2, CampaignEventType.DECISION)
    assert build_snapshot_from_events((created, noted), ()) == build_starting_snapshot()


def test_the_replay_counts_a_visit_on_every_entry_and_keeps_the_pause_point() -> None:
    events = (
        build_campaign_event(1, Campaign.INTAKE, Campaign.AWAITING_G0),
        build_campaign_event(2, Campaign.AWAITING_G0, Campaign.INTAKE),
        build_direction_event(3, CampaignEventType.DECISION, None, Direction.PROPOSED),
        build_direction_event(4, CampaignEventType.PROMOTION, Direction.PROPOSED, Direction.PROBE),
        build_direction_event(
            5, CampaignEventType.PAUSE, Direction.PROBE, Direction.PAUSED, paused_at=Direction.PROBE
        ),
        build_direction_event(6, CampaignEventType.RESUME, Direction.PAUSED, Direction.PROBE),
        build_direction_event(
            7, CampaignEventType.PAUSE, Direction.PROBE, Direction.PAUSED, paused_at=Direction.PROBE
        ),
    )
    snapshot = build_snapshot_from_events(events, (build_opened_entry(3),))
    assert snapshot == CampaignSnapshot(
        campaign=CampaignState(
            stage=Campaign.INTAKE, visits=((Campaign.INTAKE, 2), (Campaign.AWAITING_G0, 1))
        ),
        directions=(
            DirectionState(
                direction_id="d001",
                idea=build_idea(1),
                stage=Direction.PAUSED,
                paused_at=Direction.PROBE,
                visits=((Direction.PROPOSED, 1), (Direction.PROBE, 2), (Direction.PAUSED, 2)),
            ),
        ),
    )


@pytest.mark.parametrize(
    ("events", "message"),
    [
        (
            (build_campaign_event(1, Campaign.EXPLORE, Campaign.AWAITING_G1),),
            "event 1 moves the campaign from explore, but it is in intake",
        ),
        (
            (build_direction_event(1, CampaignEventType.DECISION, None, Direction.PROPOSED),),
            "event 1 opens d001, which is open already or has no direction_opened",
        ),
        (
            (
                build_direction_event(
                    1, CampaignEventType.PROMOTION, Direction.PROPOSED, Direction.PROBE
                ),
            ),
            "event 1 moves a direction from proposed, but it is not there",
        ),
        (
            (
                build_direction_event(3, CampaignEventType.DECISION, None, Direction.PROPOSED),
                build_direction_event(4, CampaignEventType.DECISION, None, Direction.PROPOSED),
            ),
            "event 4 opens d001, which is open already",
        ),
    ],
)
def test_a_transition_that_does_not_start_where_the_replay_stands_is_corrupt(
    events: tuple[CampaignEvent, ...], message: str
) -> None:
    opened_entries = (build_opened_entry(3), build_opened_entry(4))
    with pytest.raises(CorruptRepoError, match=message):
        build_snapshot_from_events(events, opened_entries)


OPENED_AT_PROBE = (
    build_direction_event(3, CampaignEventType.DECISION, None, Direction.PROPOSED),
    build_direction_event(4, CampaignEventType.PROMOTION, Direction.PROPOSED, Direction.PROBE),
)


@pytest.mark.parametrize(
    ("events", "message"),
    [
        (
            (build_campaign_event(1, Campaign.INTAKE, Campaign.EXPLORE),),
            "event 1 moves the campaign from intake to explore, which no row allows",
        ),
        (
            (
                *OPENED_AT_PROBE,
                build_direction_event(
                    5, CampaignEventType.PROMOTION, Direction.PROBE, Direction.FULL
                ),
            ),
            "event 5 moves d001 from probe to full, which no row allows",
        ),
        (
            (
                *OPENED_AT_PROBE,
                build_direction_event(
                    5,
                    CampaignEventType.PAUSE,
                    Direction.PROBE,
                    Direction.PAUSED,
                    paused_at=Direction.FULL,
                ),
            ),
            "event 5 pauses d001 at full, but it was in probe",
        ),
        (
            (
                *OPENED_AT_PROBE,
                build_direction_event(
                    5,
                    CampaignEventType.PAUSE,
                    Direction.PROBE,
                    Direction.PAUSED,
                    paused_at=Direction.PROBE,
                ),
                build_direction_event(
                    6, CampaignEventType.RESUME, Direction.PAUSED, Direction.SUBSET
                ),
            ),
            "event 6 moves d001 from paused to subset, which no row allows",
        ),
        (
            (
                *OPENED_AT_PROBE,
                build_direction_event(
                    6, CampaignEventType.PROMOTION, Direction.PROBE, Direction.WON
                ),
            ),
            "event 6 moves d001 from probe to won, which no row allows",
        ),
    ],
)
def test_a_transition_no_table_row_allows_is_corrupt(
    events: tuple[CampaignEvent, ...], message: str
) -> None:
    with pytest.raises(CorruptRepoError, match=message):
        build_snapshot_from_events(events, (build_opened_entry(3),))


def test_a_replay_that_breaks_a_cross_level_rule_is_corrupt() -> None:
    events = (
        build_campaign_event(1, Campaign.INTAKE, Campaign.AWAITING_G0),
        build_campaign_event(2, Campaign.AWAITING_G0, Campaign.EXPLORE),
        build_campaign_event(3, Campaign.EXPLORE, Campaign.AWAITING_G1),
        build_campaign_event(4, Campaign.AWAITING_G1, Campaign.PORTFOLIO),
        build_campaign_event(5, Campaign.PORTFOLIO, Campaign.WRITING),
    )
    with pytest.raises(CorruptRepoError, match="writing needs exactly one won direction"):
        build_snapshot_from_events(events, ())


def test_one_state_always_gives_the_same_file_bytes() -> None:
    forward = CampaignState(
        stage=Campaign.EXPLORE, visits=((Campaign.INTAKE, 1), (Campaign.EXPLORE, 2))
    )
    backward = CampaignState(
        stage=Campaign.EXPLORE, visits=((Campaign.EXPLORE, 2), (Campaign.INTAKE, 1))
    )
    assert to_state_file_content(forward) == to_state_file_content(backward)
    assert to_state_file_content(forward).endswith(b"}\n")


def test_a_new_campaign_without_state_files_reads_as_the_starting_snapshot(
    campaign_path: Path,
) -> None:
    git = GitRepo(campaign_path)
    assert read_snapshot(git, git.read_head()) == build_starting_snapshot()


def test_state_files_that_agree_with_the_events_read_back_as_the_replay(
    campaign_path: Path,
) -> None:
    expected_campaign = CampaignState(
        stage=Campaign.AWAITING_G0, visits=((Campaign.INTAKE, 1), (Campaign.AWAITING_G0, 1))
    )
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        state_file = RepoFile(CAMPAIGN_STATE_FILE, to_state_file_content(expected_campaign))
        repo.writer.save_step(Step(files=(state_file,), events=(build_contract_ready_draft(),)))
        snapshot = read_snapshot(repo.git, repo.git.read_head())
    assert snapshot == CampaignSnapshot(campaign=expected_campaign)


@pytest.mark.parametrize(
    ("planted_files", "problem"),
    [
        ((), f"{CAMPAIGN_STATE_FILE}: does not match the replayed transitions"),
        (
            ((CAMPAIGN_STATE_FILE, to_state_file_content(build_campaign(Campaign.AWAITING_G0))),),
            f"{CAMPAIGN_STATE_FILE}: does not match the replayed transitions",
        ),
        (
            (
                (
                    CAMPAIGN_STATE_FILE,
                    to_state_file_content(
                        CampaignState(
                            stage=Campaign.AWAITING_G0,
                            visits=((Campaign.INTAKE, 1), (Campaign.AWAITING_G0, 1)),
                        )
                    ),
                ),
                (to_direction_state_path("d009"), b"{}\n"),
            ),
            f"{to_direction_state_path('d009')}: does not match the replayed transitions",
        ),
    ],
)
def test_state_files_that_disagree_with_the_events_are_corrupt(
    campaign_path: Path, planted_files: tuple[tuple[str, bytes], ...], problem: str
) -> None:
    with open_campaign_repo(campaign_path, now=fixed_now) as repo:
        repo_files = tuple(RepoFile(path, content) for path, content in planted_files)
        repo.writer.save_step(Step(files=repo_files, events=(build_contract_ready_draft(),)))
        with pytest.raises(CorruptRepoError) as raised:
            read_snapshot(repo.git, repo.git.read_head())
    assert raised.value.problems == (problem,)


def build_contract_ready_draft() -> EventDraft:
    transition = Transition(
        level=TransitionLevel.CAMPAIGN, from_state=Campaign.INTAKE, to_state=Campaign.AWAITING_G0
    )
    return EventDraft(event_type=CampaignEventType.DECISION, reason=REASON, transition=transition)
