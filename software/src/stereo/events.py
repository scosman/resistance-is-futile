"""Everything that flows into the Controller's queue."""

import math
from dataclasses import dataclass
from typing import Literal

from stereo.amp.model import ZoneId

type ReceiverEventKind = Literal[
    "active_start", "active_end", "pause", "resume", "volume", "process_started", "process_exited"
]
type HaCommandKind = Literal[
    "fix_volume", "record_player", "kitchen_speakers", "volume", "zone2_volume"
]
type TimerEventKind = Literal["standby", "record_auto_off", "nightly", "session_end"]


@dataclass(frozen=True)
class ReceiverEvent:
    target: str
    kind: ReceiverEventKind
    airplay_db: float | None = None
    """`volume` only: AirPlay dB, -144.0 = mute, else within [-30, 0] (checked by the parser)."""

    def __post_init__(self) -> None:
        if (self.kind == "volume") != (self.airplay_db is not None):
            raise ValueError("airplay_db is required for volume events and only for them")


@dataclass(frozen=True)
class HaCommand:
    kind: HaCommandKind
    on: bool | None = None
    """Switches only: `record_player`, `kitchen_speakers`."""
    pct: float | None = None
    """`volume` / `zone2_volume` only, 0..100."""

    def __post_init__(self) -> None:
        if (self.kind in ("record_player", "kitchen_speakers")) != (self.on is not None):
            raise ValueError("on is required for switch commands and only for them")
        takes_pct = self.kind in ("volume", "zone2_volume")
        if takes_pct != (self.pct is not None):
            raise ValueError("pct is required for slider commands and only for them")
        if self.pct is not None and not (math.isfinite(self.pct) and 0 <= self.pct <= 100):
            raise ValueError(f"pct must be within 0..100, got {self.pct}")


@dataclass(frozen=True)
class TimerEvent:
    kind: TimerEventKind
    zone: ZoneId | None = None
    """`standby` only."""

    def __post_init__(self) -> None:
        if (self.kind == "standby") != (self.zone is not None):
            raise ValueError("zone is required for standby timers and only for them")


type Event = ReceiverEvent | HaCommand | TimerEvent
