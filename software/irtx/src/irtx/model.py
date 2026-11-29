"""Backend-neutral IR data model: frames, sequences, capabilities, health."""

from __future__ import annotations

import enum
from collections.abc import Iterable
from dataclasses import dataclass, field


class TransmitterError(Exception):
    """A backend could not emit IR (device missing, permission, driver error)."""


class UnsupportedSequenceError(TransmitterError):
    """A sequence cannot be sent within a backend's declared capabilities."""


MIN_DUTY_CYCLE = 1
MAX_DUTY_CYCLE = 99


@dataclass(frozen=True)
class IrFrame:
    """One IR burst: alternating pulse/space durations in microseconds.

    Timings start and end with a pulse (odd count). ``carrier_hz`` 0 means unmodulated.
    """

    carrier_hz: int
    timings: tuple[int, ...]
    duty_cycle: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "timings", tuple(self.timings))
        if isinstance(self.carrier_hz, bool) or not isinstance(self.carrier_hz, int):
            raise ValueError(f"carrier_hz must be an integer, got {self.carrier_hz!r}")
        if self.carrier_hz < 0:
            raise ValueError(f"carrier_hz must be >= 0, got {self.carrier_hz}")
        if self.duty_cycle is not None and not MIN_DUTY_CYCLE <= self.duty_cycle <= MAX_DUTY_CYCLE:
            raise ValueError(
                f"duty_cycle must be {MIN_DUTY_CYCLE}..{MAX_DUTY_CYCLE}, got {self.duty_cycle}"
            )
        if not self.timings:
            raise ValueError("timings must not be empty")
        for value in self.timings:
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"timings must be positive integers, got {value!r}")
        if len(self.timings) % 2 == 0:
            raise ValueError(
                f"timings must start and end with a pulse (odd count), got {len(self.timings)}"
            )

    @property
    def duration_us(self) -> int:
        return sum(self.timings)

    def has_same_modulation(self, other: IrFrame) -> bool:
        return (self.carrier_hz, self.duty_cycle) == (other.carrier_hz, other.duty_cycle)


@dataclass(frozen=True)
class IrSequence:
    """Frames sent ``repeat`` times in total, ``gap_ms`` of silence between any two frames."""

    frames: tuple[IrFrame, ...]
    repeat: int = 1
    gap_ms: float = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "frames", tuple(self.frames))
        if not self.frames:
            raise ValueError("a sequence needs at least one frame")
        if self.repeat < 1:
            raise ValueError(f"repeat must be >= 1, got {self.repeat}")
        if self.gap_ms < 0:
            raise ValueError(f"gap_ms must be >= 0, got {self.gap_ms}")
        if self.frame_count > 1 and self.gap_us == 0:
            raise ValueError("gap_ms must be > 0 when more than one frame is sent")

    @classmethod
    def single(cls, frame: IrFrame, repeat: int = 1, gap_ms: float = 0) -> IrSequence:
        return cls(frames=(frame,), repeat=repeat, gap_ms=gap_ms)

    @property
    def gap_us(self) -> int:
        return round(self.gap_ms * 1000)

    @property
    def frame_count(self) -> int:
        return len(self.frames) * self.repeat

    def emitted_frames(self) -> Iterable[IrFrame]:
        for _ in range(self.repeat):
            yield from self.frames

    @property
    def expected_duration_us(self) -> int:
        frames_us = sum(frame.duration_us for frame in self.frames) * self.repeat
        return frames_us + self.gap_us * (self.frame_count - 1)


class Emitters(enum.Enum):
    """Emitter jack selection; the value is the LIRC transmitter mask (bit per jack)."""

    ONE = 1
    TWO = 2
    BOTH = 3

    @classmethod
    def parse(cls, text: str) -> Emitters:
        choices = {"1": cls.ONE, "2": cls.TWO, "both": cls.BOTH}
        try:
            return choices[text.strip().lower()]
        except KeyError:
            raise ValueError(f"emitter must be one of 1, 2, both; got {text!r}") from None

    @property
    def label(self) -> str:
        return {Emitters.ONE: "1", Emitters.TWO: "2", Emitters.BOTH: "both"}[self]


@dataclass(frozen=True)
class Capabilities:
    """What a backend can emit in a single send; the shaping layer works within these."""

    max_timings: int
    max_send_duration_us: int | None
    max_space_us: int | None
    carrier_range_hz: tuple[int, int]
    supports_unmodulated: bool
    supports_duty_cycle: bool
    emitter_count: int
    emitter_selection: bool
    blocking_send: bool

    def __post_init__(self) -> None:
        if self.max_timings < 1 or self.max_timings % 2 == 0:
            raise ValueError(f"max_timings must be odd and >= 1, got {self.max_timings}")
        low, high = self.carrier_range_hz
        if not 0 < low <= high:
            raise ValueError(f"invalid carrier range {self.carrier_range_hz}")
        if self.emitter_count < 1:
            raise ValueError(f"emitter_count must be >= 1, got {self.emitter_count}")


class CheckStatus(enum.Enum):
    OK = "ok"
    WARN = "warn"
    FAIL = "FAIL"


@dataclass(frozen=True)
class HealthCheck:
    name: str
    status: CheckStatus
    detail: str


@dataclass(frozen=True)
class Health:
    checks: tuple[HealthCheck, ...] = field(default_factory=tuple)

    @property
    def ok(self) -> bool:
        return all(check.status is not CheckStatus.FAIL for check in self.checks)


@dataclass(frozen=True)
class SendResult:
    chunks: int
    expected_s: float
    elapsed_s: float
