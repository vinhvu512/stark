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
