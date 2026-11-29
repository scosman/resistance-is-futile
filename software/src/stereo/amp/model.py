"""Amp state model: zones and volume levels."""

from enum import StrEnum


class ZoneId(StrEnum):
    MAIN = "main"
    ZONE2 = "zone2"


type Level = int
"""Volume in half-dB: -40.0 dB == -80. Integers so stepping never drifts."""


def db_to_level(db: float) -> Level:
    doubled = db * 2
    level = round(doubled)
    if abs(doubled - level) > 1e-9:
        raise ValueError(f"{db} dB is not a multiple of 0.5 dB")
    return level


def level_to_db(level: Level) -> float:
    return level / 2
