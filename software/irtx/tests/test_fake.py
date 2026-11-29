import pytest

from irtx.backends.fake import FakeTransmitter, describe
from irtx.model import CheckStatus, Health, HealthCheck, IrSequence, UnsupportedSequenceError
from tests.fakes import caps, frame

UP = frame(500, 400, 500)


def test_records_sequences_and_chunks_on_a_virtual_clock() -> None:
    tx = FakeTransmitter(caps(max_space_us=1000))
    seq = IrSequence.single(UP, repeat=3, gap_ms=2)
    result = tx.send(seq)
    assert tx.sent == [seq]
    assert [c.timings for c in tx.chunks] == [UP.timings] * 3
    assert result.elapsed_s == pytest.approx(seq.expected_duration_us / 1e6)
    assert tx.now_s == pytest.approx(result.elapsed_s)


def test_failed_send_is_not_recorded() -> None:
    tx = FakeTransmitter(caps(supports_unmodulated=False))
    with pytest.raises(UnsupportedSequenceError, match="unmodulated"):
        tx.send(IrSequence.single(frame(1, carrier_hz=0)))
    assert tx.sent == []


def test_configurable_capabilities_and_health() -> None:
    health = Health((HealthCheck("x", CheckStatus.FAIL, "broken"),))
    tx = FakeTransmitter(caps(emitter_count=1), health)
    assert tx.capabilities().emitter_count == 1
    assert tx.health() is health
    assert FakeTransmitter().health().ok


def test_describe_names_known_codes() -> None:
    other = frame(100, carrier_hz=0, duty_cycle=25)
    seq = IrSequence((UP, other), repeat=2, gap_ms=1.5)
    assert describe(seq, {"volume_up": UP}).splitlines() == [
        "sequence: 2 frame(s) x 2, gap 1.5 ms, 7.5 ms total",
        "  frame 1: volume_up: 38000 Hz, 3 timings, 1.4 ms",
        "  frame 2: unmodulated, duty 25%, 1 timings, 0.1 ms",
    ]


def test_describe_without_codes() -> None:
    assert "frame 1: 38000 Hz" in describe(IrSequence.single(UP))
