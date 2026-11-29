import pytest

from irtx.timing_test import Pattern, build_timing_sequence, expected_steps, format_expectation
from tests.fakes import frame

UP = frame(1)
DOWN = frame(2)


@pytest.mark.parametrize(
    ("pattern", "frames", "steps"),
    [
        (Pattern.UP, (UP,), 4),
        (Pattern.DOWN, (DOWN,), -4),
        (Pattern.REVERSE, (UP, UP, UP, DOWN), 8),
    ],
)
def test_patterns(pattern: Pattern, frames: tuple[object, ...], steps: int) -> None:
    seq = build_timing_sequence(pattern, 4, 120, UP, DOWN)
    assert seq.frames == frames
    assert (seq.repeat, seq.gap_ms) == (4, 120)
    assert expected_steps(pattern, 4) == steps


def test_count_must_be_positive() -> None:
    with pytest.raises(ValueError, match="count"):
        build_timing_sequence(Pattern.UP, 0, 100, UP, DOWN)


def test_format_expectation() -> None:
    assert format_expectation(-40, 8, 0.5) == (
        "expected end point: -36 dB (start -40 dB, +8 steps of 0.5 dB)"
    )
    assert format_expectation(None, -3, 0.5) == (
        "expected end point: -1.5 dB from the start level (-3 steps)"
    )
