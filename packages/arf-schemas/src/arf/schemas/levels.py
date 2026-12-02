"""Ordered scales shared by every schema."""

from enum import StrEnum
from typing import Literal


class FidelityLevel(StrEnum):
    """Levels of the scaling ladder, cheapest first, then the confirmation run."""

    PROBE = "probe"
    SUBSET = "subset"
    FULL = "full"
    SEEDS = "seeds"
    CONFIRM = "confirm"


class ContributionLevel(StrEnum):
    """Levels of the Contribution Ladder, from tuning only to a new research direction."""

    L0 = "L0"
    L1 = "L1"
    L2 = "L2"
    L3 = "L3"
    L4 = "L4"
    L5 = "L5"


TargetContributionLevel = Literal[
    ContributionLevel.L1, ContributionLevel.L2, ContributionLevel.L3, ContributionLevel.L4
]


class VenueTier(StrEnum):
    """Venue ranks under CORE, lowest first."""

    C = "C"
    B = "B"
    A = "A"
    A_STAR = "A*"


class AutonomyLevel(StrEnum):
    """How many gates a human approves: all three at A1, none at A4."""

    A1 = "A1"
    A2 = "A2"
    A3 = "A3"
    A4 = "A4"
