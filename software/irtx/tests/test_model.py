import pytest

from irtx.model import (
    Capabilities,
    CheckStatus,
    Emitters,
    Health,
    HealthCheck,
    IrFrame,
    IrSequence,
)
from tests.fakes import caps, frame


class TestIrFrame:
    def test_normalises_list_to_tuple_and_sums_duration(self) -> None:
        f = IrFrame(38_000, [500, 400, 600])  # type: ignore[arg-type]
        assert f.timings == (500, 400, 600)
        assert f.duration_us == 1500
        assert hash(f) == hash(frame(500, 400, 600))

    @pytest.mark.parametrize(
        ("kwargs", "message"),
        [
            ({"timings": ()}, "must not be empty"),
            ({"timings": (500, 400)}, "odd count"),
            ({"timings": (500, 0, 500)}, "positive"),
            ({"timings": (500, -1, 500)}, "positive"),
            ({"timings": (500, 1.5, 500)}, "positive"),
            ({"timings": (True,)}, "positive"),
            ({"carrier_hz": -1}, "carrier_hz must be >= 0"),
            ({"carrier_hz": 38_000.0}, "integer"),
            ({"duty_cycle": 0}, "duty_cycle"),
            ({"duty_cycle": 100}, "duty_cycle"),
        ],
    )
    def test_rejects_invalid(self, kwargs: dict[str, object], message: str) -> None:
        args: dict[str, object] = {"carrier_hz": 38_000, "timings": (500,)} | kwargs
        with pytest.raises(ValueError, match=message):
            IrFrame(**args)  # type: ignore[arg-type]

    def test_unmodulated_and_duty_allowed(self) -> None:
        assert frame(1, carrier_hz=0).carrier_hz == 0
        assert frame(1, duty_cycle=33).duty_cycle == 33

    def test_same_modulation(self) -> None:
        assert frame(1).has_same_modulation(frame(2, 3, 4))
        assert not frame(1).has_same_modulation(frame(1, carrier_hz=36_000))
        assert not frame(1).has_same_modulation(frame(1, duty_cycle=50))


class TestIrSequence:
    def test_expected_duration_counts_gaps_between_every_frame(self) -> None:
        seq = IrSequence((frame(100), frame(200, 50, 200)), repeat=3, gap_ms=1)
        assert seq.frame_count == 6
        assert seq.gap_us == 1000
        assert seq.expected_duration_us == 3 * (100 + 450) + 5 * 1000
        assert list(seq.emitted_frames()) == [frame(100), frame(200, 50, 200)] * 3

    def test_single(self) -> None:
        seq = IrSequence.single(frame(100), repeat=2, gap_ms=0.5)
        assert seq.frames == (frame(100),)
        assert seq.expected_duration_us == 700

    def test_single_frame_needs_no_gap(self) -> None:
        assert IrSequence.single(frame(100)).expected_duration_us == 100

    @pytest.mark.parametrize(
        ("frames", "repeat", "gap", "message"),
        [
            ((), 1, 0, "at least one frame"),
            ((frame(1),), 0, 0, "repeat"),
            ((frame(1),), 1, -1, "gap_ms"),
            ((frame(1),), 2, 0, "gap_ms must be > 0"),
            ((frame(1), frame(2)), 1, 0.0001, "gap_ms must be > 0"),
        ],
    )
    def test_rejects_invalid(
        self, frames: tuple[IrFrame, ...], repeat: int, gap: float, message: str
    ) -> None:
        with pytest.raises(ValueError, match=message):
            IrSequence(frames, repeat=repeat, gap_ms=gap)


class TestEmitters:
    @pytest.mark.parametrize(
        ("text", "expected"), [("1", Emitters.ONE), ("2", Emitters.TWO), (" Both ", Emitters.BOTH)]
    )
    def test_parse(self, text: str, expected: Emitters) -> None:
        assert Emitters.parse(text) is expected
        assert Emitters.parse(expected.label) is expected

    def test_parse_rejects(self) -> None:
        with pytest.raises(ValueError, match="1, 2, both"):
            Emitters.parse("3")

    def test_mask_values(self) -> None:
        assert [e.value for e in Emitters] == [1, 2, 3]


class TestCapabilities:
    def test_rejects_even_max_timings(self) -> None:
        with pytest.raises(ValueError, match="odd"):
            caps(max_timings=1024)

    def test_rejects_bad_carrier_range(self) -> None:
        with pytest.raises(ValueError, match="carrier range"):
            caps(carrier_range_hz=(40_000, 30_000))

    def test_rejects_no_emitters(self) -> None:
        with pytest.raises(ValueError, match="emitter_count"):
            caps(emitter_count=0)

    def test_default_fake_is_valid(self) -> None:
        assert isinstance(caps(), Capabilities)


def test_health_ok_ignores_warnings() -> None:
    ok = HealthCheck("a", CheckStatus.OK, "")
    warn = HealthCheck("b", CheckStatus.WARN, "")
    fail = HealthCheck("c", CheckStatus.FAIL, "")
    assert Health().ok
    assert Health((ok, warn)).ok
    assert not Health((ok, fail)).ok
