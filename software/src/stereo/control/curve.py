"""`VolumeCurve`: AirPlay volume (and HA slider percent) to a zone's Denon level.

Linear in dB, because AirPlay's own slider is linear in its dB ("set volume to 80" is -6
AirPlay dB). AirPlay -30 maps to the zone's `min_db`, 0 to its `cap_db`. Every result is on the
zone's step grid and within [min, cap], so no caller can ask for more than the cap.
"""

import math
from typing import Self

from stereo.amp.model import Level
from stereo.config import ZoneConfig

AIRPLAY_MIN_DB = -30.0
AIRPLAY_MAX_DB = 0.0
AIRPLAY_MUTE_DB = -144.0


def valid_airplay_db(db: float | None) -> bool:
    """A receiver volume the policy may act on: finite, and mute or within [-30, 0]."""
    return (
        db is not None
        and math.isfinite(db)
        and (db == AIRPLAY_MUTE_DB or AIRPLAY_MIN_DB <= db <= AIRPLAY_MAX_DB)
    )


class VolumeCurve:
    def __init__(self, min_level: Level, cap_level: Level, step: int) -> None:
        if step <= 0 or cap_level <= min_level:
            raise ValueError(f"bad curve: min {min_level}, cap {cap_level}, step {step}")
        if min_level % step or cap_level % step:
            raise ValueError(f"min {min_level} and cap {cap_level} must be multiples of {step}")
        self.min_level = min_level
        self.cap_level = cap_level
        self.step = step

    @classmethod
    def for_zone(cls, z: ZoneConfig) -> Self:
        return cls(z.min_level, z.cap_level, z.step)

    def from_airplay(self, airplay_db: float) -> Level:
        """Mute (-144) and anything below -30 give the minimum; anything above 0 the cap."""
        if math.isnan(airplay_db):
            raise ValueError("airplay_db is NaN")
        fraction = (min(max(airplay_db, AIRPLAY_MIN_DB), AIRPLAY_MAX_DB) - AIRPLAY_MIN_DB) / 30
        return self._on_grid(self.min_level + fraction * (self.cap_level - self.min_level))

    def from_pct(self, pct: float) -> Level:
        """HA slider (Record Volume) on the AirPlay scale: 0 % is AirPlay -30, 100 % is 0."""
        return self.from_airplay(pct / 100 * 30 + AIRPLAY_MIN_DB)

    def to_pct(self, level: Level) -> float:
        """For HA display: where `level` sits on the slider, clamped to 0..100."""
        fraction = (level - self.min_level) / (self.cap_level - self.min_level)
        return min(max(fraction * 100, 0.0), 100.0)

    def offset(self, level: Level, offset_db: float) -> Level:
        """Option 1 Zone 2: another zone's `level` plus `offset_db`, on this curve's grid and
        range. (controller.md passes the other curve as an argument; the receiving curve is the
        one that quantizes and clamps, so it is called on that one instead.)"""
        return self._on_grid(level + offset_db * 2)

    def clamp(self, level: Level) -> Level:
        return self._on_grid(level)

    def _on_grid(self, level: float) -> Level:
        # Nearest step, ties toward quieter; then within [min, cap] (both on the grid).
        steps = math.ceil(level / self.step - 0.5)
        return min(max(steps * self.step, self.min_level), self.cap_level)
