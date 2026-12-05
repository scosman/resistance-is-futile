"""The `Amp` interface: the seam between policy (the Controller) and the amp.

The Controller says what each zone should be doing (`set_desired`), records what the amp
reports when a change was made at the amp (`adopt`), and asks for maintenance (`request`).
How the amp gets there (IR presses and anchors, or serial commands) is the implementation's.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol

from stereo.amp.model import AmpState, ZoneDesired, ZoneId, ZoneState


@dataclass(frozen=True)
class FixJob:
    """HA "Fix stereo volume": realign the listed zones (each with a desired state, on or off).
    IR: re-send each zone's power code (and, if desired on, its input) whatever the believed
    state, then re-anchor each zone that is on and step back. Serial: re-read the amp, then set
    input and level again on each zone that is on and desired on."""

    zones: tuple[ZoneId, ...]


@dataclass(frozen=True)
class NightlyJob:
    """The daily maintenance; the amp ends in standby."""

    zones: tuple[ZoneId, ...]


type AmpJob = FixJob | NightlyJob
type JobOutcome = Literal["done", "dropped"]


@dataclass(frozen=True)
class AmpCallbacks:
    on_change: Callable[[AmpState], None]
    """Any state change (believed or reported)."""
    on_external: Callable[[ZoneId, ZoneState], None]
    """A change made at the amp (knob, remote, front panel)."""
    on_job_done: Callable[[AmpJob, JobOutcome], None]
    on_connection: Callable[[bool], None]
    """The transmitter (IR) or the amp link (serial)."""


class Amp(Protocol):
    @property
    def state(self) -> AmpState: ...

    @property
    def connected(self) -> bool: ...

    def inputs(self, zone: ZoneId) -> frozenset[str]: ...

    def desired(self, zone: ZoneId) -> ZoneDesired | None: ...

    def set_desired(self, zone: ZoneId, d: ZoneDesired, *, playing: bool) -> None:
        """Synchronous: records and wakes the loop. ValueError for an input the zone lacks."""
        ...

    def adopt(self, zone: ZoneId, d: ZoneDesired, *, playing: bool) -> None:
        """Like `set_desired`, but `d` already reflects the amp: record it, send nothing."""
        ...

    def request(self, job: AmpJob) -> None: ...

    @property
    def maintaining(self) -> bool:
        """A standby repair or nightly reset is running (the Controller's nightly blocker)."""
        ...

    @property
    def idle(self) -> bool: ...

    async def wait_idle(self) -> None: ...

    async def start(self) -> None:
        """Open the transmitter or port."""
        ...

    async def stop(self) -> None:
        """Close; idempotent."""
        ...

    async def run(self) -> None:
        """The amp task. Raises on a bug (fail-stop)."""
        ...
