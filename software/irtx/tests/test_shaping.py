import pytest

from irtx.model import Capabilities, IrFrame, IrSequence, UnsupportedSequenceError
from irtx.shaping import Chunk, plan_chunks, transmit
from tests.fakes import caps, frame

UP = frame(100, 50, 100)  # 3 timings, 250 us


def flattened(chunks: list[Chunk]) -> list[int]:
    """Reassemble chunks into one timing stream, turning software gaps back into spaces."""
    stream: list[int] = []
    for chunk in chunks:
        stream.extend(chunk.timings)
        if chunk.gap_after_us:
            stream.append(chunk.gap_after_us)
    return stream


class TestPlanChunks:
    def test_single_frame_is_one_chunk(self) -> None:
        assert plan_chunks(IrSequence.single(UP), caps()) == [Chunk(38_000, None, UP.timings, 0)]

    def test_repeats_and_gaps_flatten_into_one_write(self) -> None:
        chunks = plan_chunks(IrSequence.single(UP, repeat=3, gap_ms=2), caps())
        assert chunks == [
            Chunk(38_000, None, (100, 50, 100, 2000, 100, 50, 100, 2000, 100, 50, 100), 0)
        ]

    def test_splits_at_max_timings_on_frame_boundaries(self) -> None:
        # 3 frames of 3 timings joined by gaps = 11; a limit of 9 fits two frames.
        chunks = plan_chunks(IrSequence.single(UP, repeat=3, gap_ms=1), caps(max_timings=9))
        assert [len(c.timings) for c in chunks] == [7, 3]
        assert [c.gap_after_us for c in chunks] == [1000, 0]
        assert flattened(chunks) == [100, 50, 100, 1000] * 2 + [100, 50, 100]

    def test_splits_at_max_send_duration(self) -> None:
        seq = IrSequence.single(UP, repeat=4, gap_ms=1)
        chunks = plan_chunks(seq, caps(max_send_duration_us=1500))
        assert [c.duration_us for c in chunks] == [1500, 1500]  # 250 + 1000 gap + 250
        assert all(c.duration_us <= 1500 for c in chunks)

    def test_gap_longer_than_max_space_is_timed_in_software(self) -> None:
        chunks = plan_chunks(IrSequence.single(UP, repeat=3, gap_ms=5), caps(max_space_us=4000))
        assert [c.timings for c in chunks] == [UP.timings] * 3
        assert [c.gap_after_us for c in chunks] == [5000, 5000, 0]

    def test_no_duration_limit(self) -> None:
        seq = IrSequence.single(UP, repeat=100, gap_ms=100)
        assert len(plan_chunks(seq, caps(max_send_duration_us=None))) == 1

    def test_splits_at_modulation_changes(self) -> None:
        other = frame(100, carrier_hz=36_000)
        duty = frame(100, duty_cycle=50)
        chunks = plan_chunks(IrSequence((UP, UP, other, duty), gap_ms=1), caps())
        assert [(c.carrier_hz, c.duty_cycle, len(c.timings)) for c in chunks] == [
            (38_000, None, 7),
            (36_000, None, 1),
            (38_000, 50, 1),
        ]

    def test_mixed_frames_round_trip_through_chunks(self) -> None:
        long_frame = frame(*([300] * 7))
        seq = IrSequence((UP, long_frame), repeat=5, gap_ms=0.7)
        chunks = plan_chunks(seq, caps(max_timings=15, max_send_duration_us=4000))
        expected: list[int] = []
        for f in seq.emitted_frames():
            expected.extend((*f.timings, 700))
        assert flattened(chunks) == expected[:-1]
        assert all(len(c.timings) <= 15 and c.duration_us <= 4000 for c in chunks)
        assert all(len(c.timings) % 2 == 1 for c in chunks)

    @pytest.mark.parametrize(
        ("f", "capabilities", "message"),
        [
            (frame(*([1] * 11)), caps(max_timings=9), "11 timings"),
            (frame(600), caps(max_send_duration_us=500), "lasts 600 us"),
            (frame(1, 900, 1), caps(max_space_us=800), "900 us space"),
            (frame(1, carrier_hz=10_000), caps(), "outside supported range"),
            (frame(1, carrier_hz=0), caps(supports_unmodulated=False), "unmodulated"),
            (frame(1, duty_cycle=50), caps(supports_duty_cycle=False), "duty cycle"),
        ],
    )
    def test_rejects_unsendable_frames(
        self, f: IrFrame, capabilities: Capabilities, message: str
    ) -> None:
        with pytest.raises(UnsupportedSequenceError, match=message):
            plan_chunks(IrSequence.single(f), capabilities)

    def test_unmodulated_allowed_when_supported(self) -> None:
        chunks = plan_chunks(IrSequence.single(frame(1, carrier_hz=0)), caps())
        assert chunks[0].carrier_hz == 0


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def clock(self) -> float:
        return self.now


class TestTransmit:
    def test_emits_chunks_and_sleeps_software_gaps(self) -> None:
        clock = FakeClock()
        emitted: list[Chunk] = []
        seq = IrSequence.single(UP, repeat=3, gap_ms=5)
        result = transmit(
            seq, caps(max_space_us=4000), emitted.append, sleep=clock.sleep, clock=clock.clock
        )
        assert len(emitted) == 3
        assert clock.sleeps == [0.005, 0.005]
        assert result.chunks == 3
        assert result.expected_s == pytest.approx(seq.expected_duration_us / 1e6)
        assert result.elapsed_s == pytest.approx(0.010)

    def test_non_blocking_backend_waits_out_each_chunk(self) -> None:
        clock = FakeClock()
        seq = IrSequence.single(UP, repeat=2, gap_ms=5)
        transmit(
            seq,
            caps(blocking_send=False, max_space_us=4000),
            lambda chunk: None,
            sleep=clock.sleep,
            clock=clock.clock,
        )
        assert clock.sleeps == pytest.approx([0.00025, 0.005, 0.00025])

    def test_validation_happens_before_anything_is_emitted(self) -> None:
        emitted: list[Chunk] = []
        seq = IrSequence((UP, frame(1, carrier_hz=1)), gap_ms=1)
        with pytest.raises(UnsupportedSequenceError):
            transmit(seq, caps(), emitted.append)
        assert emitted == []
