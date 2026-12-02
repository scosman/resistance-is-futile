"""The amp driver protocol: the seam between policy and transport (IR now, RS-232 later)."""

from dataclasses import dataclass
from typing import Literal, Protocol

from stereo.amp.model import SAFE_LEVEL, AmpState, Level, LevelRange, ZoneId


@dataclass(frozen=True)
class ZoneCaps:
    step: int
    """Half-dB per press."""
    floor: Level
    """Level after stepping down past the bottom of the range."""
    top: Level
    """Highest level the amp can reach."""
    cap: Level
    """Nothing may ever take the zone above this."""
    presets: tuple[Level, ...]
    """Usable anchors."""
    anchor: Literal["preset", "floor"]
    range_presses: int
    inputs: frozenset[str]

    def unknown_range(self) -> LevelRange:
        return LevelRange(self.floor, self.top)

    def anchor_ceiling(self, lo: Level) -> Level:
        """Highest level an anchor may land on: a drop from `lo`, or else no higher than
        -40 dB and never above the cap (a zone may be capped below -40 dB)."""
        return max(lo, min(SAFE_LEVEL, self.cap))


class SafetyError(AssertionError):
    """A send would break a volume safety invariant. Raised explicitly (not `assert`), so it
    holds under `python -O` too."""


class AmpDriver(Protocol):
    """Every method updates `state` only from what is known to have happened."""

    @property
    def state(self) -> AmpState: ...

    @property
    def connected(self) -> bool: ...

    @property
    def chunk_presses(self) -> int:
        """The most presses one `step` call takes."""
        ...

    def caps(self, zone: ZoneId) -> ZoneCaps: ...

    async def zone_power(self, zone: ZoneId, on: bool, *, resync: bool = False) -> None:
        """`resync`: re-sent because the believed power state may be wrong (Fix), so an on
        may wake the amp even if a zone is believed on."""
        ...

    async def power_off(self) -> None:
        """Everything off: the final step of the nightly reset."""
        ...

    async def select_input(self, zone: ZoneId, name: str) -> None: ...

    async def step(self, zone: ZoneId, presses: int) -> None:
        """Signed volume presses, 1 <= |presses| <= the chunk size."""
        ...

    async def preset(self, zone: ZoneId, level: Level) -> None: ...

    async def wait_ready(self) -> None:
        """Return once the amp accepts commands (after the power-on settle)."""
        ...
