"""Volume timing test: up / down / reverse patterns as one hardware-timed sequence."""

from __future__ import annotations

import enum

from irtx.model import IrFrame, IrSequence

REVERSE_UPS_PER_CYCLE = 3


class Pattern(enum.StrEnum):
    UP = "up"
    DOWN = "down"
    REVERSE = "reverse"
    """3 up then 1 down, repeated: a missed press shows up as drift from the expected level."""


def build_timing_sequence(
    pattern: Pattern, count: int, gap_ms: float, up: IrFrame, down: IrFrame
) -> IrSequence:
    """``count`` presses for up/down; ``count`` cycles of 3 up + 1 down for reverse."""
    if count < 1:
        raise ValueError("count must be >= 1")
    match pattern:
        case Pattern.UP:
            frames: tuple[IrFrame, ...] = (up,)
        case Pattern.DOWN:
            frames = (down,)
        case Pattern.REVERSE:
            frames = (up,) * REVERSE_UPS_PER_CYCLE + (down,)
    return IrSequence(frames=frames, repeat=count, gap_ms=gap_ms)


def expected_steps(pattern: Pattern, count: int) -> int:
    """Net volume steps (positive = up) if every press is received."""
    match pattern:
        case Pattern.UP:
            return count
        case Pattern.DOWN:
            return -count
        case Pattern.REVERSE:
            return (REVERSE_UPS_PER_CYCLE - 1) * count


def format_expectation(start_db: float | None, steps: int, step_db: float) -> str:
    change = steps * step_db
    if start_db is None:
        return f"expected end point: {change:+g} dB from the start level ({steps:+d} steps)"
    return (
        f"expected end point: {start_db + change:g} dB "
        f"(start {start_db:g} dB, {steps:+d} steps of {step_db:g} dB)"
    )
