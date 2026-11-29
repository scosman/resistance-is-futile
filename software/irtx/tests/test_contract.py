"""Contract every Transmitter backend must meet (esphome adds itself in the main plan)."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from irtx.backends.fake import FakeTransmitter
from irtx.backends.lirc import LircSettings, LircTransmitter
from irtx.model import IrSequence, UnsupportedSequenceError
from irtx.transmitter import Transmitter
from tests.fakes import FakeLircKernel, frame, make_dev_tree, make_sysfs

PRESS = frame(*([400] * 95))  # 38 ms


@dataclass
class Backend:
    transmitter: Transmitter
    written: Callable[[], list[tuple[int, ...]]]
    """Timing buffers the backend handed to its hardware, in order."""


def fake_backend(_: Path) -> Backend:
    tx = FakeTransmitter()
    return Backend(tx, lambda: [chunk.timings for chunk in tx.chunks])


def lirc_backend(tmp_path: Path) -> Backend:
    dev = make_dev_tree(tmp_path / "dev", "lirc0", stable="lirc0")
    sysfs = make_sysfs(tmp_path / "sys", module_loaded=True, bound={"lirc0": "mceusb"})
    kernel = FakeLircKernel()
    node = kernel.add(dev / "lirc0")
    tx = LircTransmitter(
        LircSettings(), kernel, dev_root=dev, sysfs_root=sysfs, sleep=lambda seconds: None
    )
    return Backend(tx, lambda: [write.timings for write in node.writes])


@pytest.fixture(params=[fake_backend, lirc_backend], ids=["fake", "lirc"])
def backend(request: pytest.FixtureRequest, tmp_path: Path) -> Backend:
    factory: Callable[[Path], Backend] = request.param
    return factory(tmp_path)


def test_capabilities_are_usable(backend: Backend) -> None:
    caps = backend.transmitter.capabilities()
    assert caps.max_timings >= 95
    low, high = caps.carrier_range_hz
    assert low <= 38_000 <= high
    assert caps.emitter_count >= 1


def test_health_is_ok(backend: Backend) -> None:
    assert backend.transmitter.health().ok


def test_send_reports_expected_duration(backend: Backend) -> None:
    seq = IrSequence.single(PRESS, repeat=2, gap_ms=50)
    result = backend.transmitter.send(seq)
    assert result.expected_s == pytest.approx(seq.expected_duration_us / 1e6)
    assert result.chunks == len(backend.written())
    assert result.elapsed_s >= 0


def test_long_sequence_chunks_respect_caps_and_reassemble(backend: Backend) -> None:
    seq = IrSequence((PRESS, frame(*([300] * 41))), repeat=12, gap_ms=60)
    caps = backend.transmitter.capabilities()
    backend.transmitter.send(seq)
    written = backend.written()
    assert len(written) > 1
    for timings in written:
        assert len(timings) <= caps.max_timings
        assert len(timings) % 2 == 1
        assert caps.max_send_duration_us is None or sum(timings) <= caps.max_send_duration_us
    gap = seq.gap_us
    stream = [t for timings in written for t in (*timings, gap)][:-1]
    expected = [t for f in seq.emitted_frames() for t in (*f.timings, gap)][:-1]
    assert stream == expected


def test_unsendable_sequence_raises_without_emitting(backend: Backend) -> None:
    too_long = frame(*([1] * (backend.transmitter.capabilities().max_timings + 2)))
    with pytest.raises(UnsupportedSequenceError):
        backend.transmitter.send(IrSequence.single(too_long))
    with pytest.raises(UnsupportedSequenceError):
        backend.transmitter.send(IrSequence.single(frame(500, carrier_hz=1)))
    assert backend.written() == []
