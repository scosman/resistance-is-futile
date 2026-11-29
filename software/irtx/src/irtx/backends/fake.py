"""Fake backend: records what was sent on a virtual clock; used in tests and the cloud VM."""

from __future__ import annotations

from collections.abc import Mapping

from irtx.model import (
    Capabilities,
    CheckStatus,
    Health,
    HealthCheck,
    IrFrame,
    IrSequence,
    SendResult,
)
from irtx.shaping import Chunk, transmit

DEFAULT_FAKE_CAPABILITIES = Capabilities(
    max_timings=1023,
    max_send_duration_us=500_000,
    max_space_us=None,
    carrier_range_hz=(20_000, 100_000),
    supports_unmodulated=True,
    supports_duty_cycle=True,
    emitter_count=2,
    emitter_selection=True,
    blocking_send=True,
)


class FakeTransmitter:
    def __init__(
        self,
        capabilities: Capabilities = DEFAULT_FAKE_CAPABILITIES,
        health: Health | None = None,
    ) -> None:
        self._capabilities = capabilities
        self._health = health or Health((HealthCheck("fake", CheckStatus.OK, "fake transmitter"),))
        self.sent: list[IrSequence] = []
        self.chunks: list[Chunk] = []
        self.now_s = 0.0

    def capabilities(self) -> Capabilities:
        return self._capabilities

    def health(self) -> Health:
        return self._health

    def send(self, sequence: IrSequence) -> SendResult:
        def emit(chunk: Chunk) -> None:
            self.chunks.append(chunk)
            self.now_s += chunk.duration_us / 1_000_000

        result = transmit(sequence, self._capabilities, emit, sleep=self._advance, clock=self._now)
        self.sent.append(sequence)
        return result

    def _advance(self, seconds: float) -> None:
        self.now_s += seconds

    def _now(self) -> float:
        return self.now_s


def describe(sequence: IrSequence, codes: Mapping[str, IrFrame] | None = None) -> str:
    """Human-readable decode of a sequence, naming frames that match a known code."""
    names = {frame: name for name, frame in (codes or {}).items()}
    lines = [
        f"sequence: {len(sequence.frames)} frame(s) x {sequence.repeat}, "
        f"gap {sequence.gap_ms:g} ms, {sequence.expected_duration_us / 1000:.1f} ms total"
    ]
    for index, frame in enumerate(sequence.frames, start=1):
        carrier = f"{frame.carrier_hz} Hz" if frame.carrier_hz else "unmodulated"
        duty = f", duty {frame.duty_cycle}%" if frame.duty_cycle is not None else ""
        name = names.get(frame)
        label = f"{name}: " if name else ""
        lines.append(
            f"  frame {index}: {label}{carrier}{duty}, {len(frame.timings)} timings, "
            f"{frame.duration_us / 1000:.1f} ms"
        )
    return "\n".join(lines)
