"""Shared layer above backends: flatten repeats and gaps, chunk within capabilities."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from irtx.model import (
    Capabilities,
    IrFrame,
    IrSequence,
    SendResult,
    UnsupportedSequenceError,
)


@dataclass(frozen=True)
class Chunk:
    """One backend write: same modulation throughout, odd timing count, pulse first and last.

    ``gap_after_us`` is silence the shaping layer times in software after this chunk.
    """

    carrier_hz: int
    duty_cycle: int | None
    timings: tuple[int, ...]
    gap_after_us: int = 0

    @property
    def duration_us(self) -> int:
        return sum(self.timings)


def validate_frame(frame: IrFrame, caps: Capabilities) -> None:
    if frame.carrier_hz == 0:
        if not caps.supports_unmodulated:
            raise UnsupportedSequenceError("backend does not support unmodulated (carrier 0) IR")
    else:
        low, high = caps.carrier_range_hz
        if not low <= frame.carrier_hz <= high:
            raise UnsupportedSequenceError(
                f"carrier {frame.carrier_hz} Hz outside supported range {low}..{high} Hz"
            )
    if frame.duty_cycle is not None and not caps.supports_duty_cycle:
        raise UnsupportedSequenceError("backend does not support setting the duty cycle")
    if len(frame.timings) > caps.max_timings:
        raise UnsupportedSequenceError(
            f"frame has {len(frame.timings)} timings; backend max per send is {caps.max_timings}"
        )
    if caps.max_send_duration_us is not None and frame.duration_us > caps.max_send_duration_us:
        raise UnsupportedSequenceError(
            f"frame lasts {frame.duration_us} us; backend max per send is "
            f"{caps.max_send_duration_us} us"
        )
    if caps.max_space_us is not None:
        longest_space = max(frame.timings[1::2], default=0)
        if longest_space > caps.max_space_us:
            raise UnsupportedSequenceError(
                f"frame has a {longest_space} us space; backend max is {caps.max_space_us} us"
            )


def plan_chunks(sequence: IrSequence, caps: Capabilities) -> list[Chunk]:
    """Flatten into as few writes as the capabilities allow, never splitting a frame."""
    for frame in sequence.frames:
        validate_frame(frame, caps)

    gap = sequence.gap_us
    gap_fits_in_write = caps.max_space_us is None or gap <= caps.max_space_us
    chunks: list[Chunk] = []
    current: list[int] = []
    current_frame: IrFrame | None = None

    def close(gap_after_us: int) -> None:
        assert current_frame is not None
        chunks.append(
            Chunk(
                current_frame.carrier_hz,
                current_frame.duty_cycle,
                tuple(current),
                gap_after_us,
            )
        )

    for frame in sequence.emitted_frames():
        if current_frame is None:
            current, current_frame = list(frame.timings), frame
            continue
        joined_count = len(current) + 1 + len(frame.timings)
        joined_duration = sum(current) + gap + frame.duration_us
        fits = (
            gap_fits_in_write
            and frame.has_same_modulation(current_frame)
            and joined_count <= caps.max_timings
            and (caps.max_send_duration_us is None or joined_duration <= caps.max_send_duration_us)
        )
        if fits:
            current.extend((gap, *frame.timings))
        else:
            close(gap)
            current, current_frame = list(frame.timings), frame
    close(0)
    return chunks


def transmit(
    sequence: IrSequence,
    caps: Capabilities,
    emit: Callable[[Chunk], None],
    *,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> SendResult:
    """Send a sequence through a backend's ``emit``; times the gaps between chunks in software."""
    chunks = plan_chunks(sequence, caps)
    start = clock()
    for chunk in chunks:
        emit(chunk)
        if not caps.blocking_send:
            sleep(chunk.duration_us / 1_000_000)
        if chunk.gap_after_us:
            sleep(chunk.gap_after_us / 1_000_000)
    return SendResult(
        chunks=len(chunks),
        expected_s=sequence.expected_duration_us / 1_000_000,
        elapsed_s=clock() - start,
    )
