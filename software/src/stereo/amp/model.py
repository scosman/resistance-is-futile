"""Amp state model: zones, volume levels and what the software believes the amp is doing.

Over IR the amp is never read back, so the believed level is a range that is exact after a
preset, after reaching the floor, or after confirmed steps from an exact level, and widens
when a send fails part-way.
"""

import dataclasses
import math
from collections.abc import Mapping
from dataclasses import dataclass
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


SAFE_LEVEL: Level = -80
"""-40 dB: the highest level an anchor may jump up to from below."""


@dataclass(frozen=True)
class LevelRange:
    """The amp's real level is somewhere in [lo, hi]."""

    lo: Level
    hi: Level

    def __post_init__(self) -> None:
        if self.lo > self.hi:
            raise ValueError(f"empty level range [{self.lo}, {self.hi}]")

    @classmethod
    def at(cls, level: Level) -> LevelRange:
        return cls(level, level)

    @property
    def exact(self) -> bool:
        return self.lo == self.hi

    def __contains__(self, level: object) -> bool:
        return isinstance(level, int) and self.lo <= level <= self.hi

    def shifted(self, delta: int, floor: Level, top: Level) -> LevelRange:
        """After presses known to have landed: both ends move, clamped to the zone's range."""
        return LevelRange(_clamp(self.lo + delta, floor, top), _clamp(self.hi + delta, floor, top))

    def spread(self, delta: int, floor: Level, top: Level) -> LevelRange:
        """After presses of which any number (0 to all) may have landed: only the far end moves."""
        moved = _clamp((self.hi if delta > 0 else self.lo) + delta, floor, top)
        return LevelRange(self.lo, moved) if delta > 0 else LevelRange(moved, self.hi)

    def including(self, level: Level) -> LevelRange:
        """After a preset that may or may not have landed."""
        return LevelRange(min(self.lo, level), max(self.hi, level))


def _clamp(level: Level, floor: Level, top: Level) -> Level:
    return max(floor, min(level, top))


@dataclass(frozen=True)
class ZoneState:
    """What the software believes one zone is doing."""

    on: bool | None
    """None = unknown: a power send failed after it started. Assuming either outcome could leave
    presses going to a zone that is really off, so the believed level would drift from the real
    one. Unknown makes the discrete code go again."""
    input: str | None
    """None = unknown."""
    level: LevelRange
    surround: str | None = None
    """The amp's reported surround mode, main only (e.g. "5CH STEREO"); None = unknown / not
    read."""


@dataclass(frozen=True)
class AmpState:
    zones: Mapping[ZoneId, ZoneState]
    ready_at: float = -math.inf
    """Monotonic time from which the amp accepts commands (power-on settle)."""

    @property
    def standby(self) -> bool:
        """No zone is known to be on. A zone in an unknown power state counts as off, so the
        settle delay is waited for whenever the amp might be waking."""
        return not any(zone.on is True for zone in self.zones.values())

    def with_zone(self, zone: ZoneId, **changes: object) -> AmpState:
        zones = dict(self.zones)
        zones[zone] = dataclasses.replace(zones[zone], **changes)  # type: ignore[arg-type]
        return dataclasses.replace(self, zones=zones)


@dataclass(frozen=True)
class ZoneDesired:
    """What the Controller wants a zone to be doing. `level` is already curved and capped."""

    on: bool
    input: str
    level: Level
    surround: str | None = None
    """The mode to send (a protocol MS name, e.g. "7CH STEREO"); None = no mode control."""
