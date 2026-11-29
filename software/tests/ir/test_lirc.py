import asyncio
import errno
import struct
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st
from irtx.backends import lirc_device as ld
from irtx.backends.lirc import LircSettings
from irtx.model import Capabilities

from stereo.ir.codec import DENON_CARRIER_HZ, DENONK_CARRIER_HZ, DenonK, chunk, decode
from stereo.ir.codes import CODES, Cmd
from stereo.ir.lirc import LircTransport, Write, plan_writes
from stereo.ir.transport import IrNotConnected, IrSendUnknown

KERNEL_CAPS = Capabilities(
    max_timings=1023,
    max_send_duration_us=500_000,
    max_space_us=None,
    carrier_range_hz=(20_000, 100_000),
    supports_unmodulated=True,
    supports_duty_cycle=False,
    emitter_count=2,
    emitter_selection=True,
    blocking_send=True,
)
GAP_MS = 300


def caps(**changes: object) -> Capabilities:
    return replace(KERNEL_CAPS, **changes)  # type: ignore[arg-type]


def signed(writes: list[Write]) -> list[int]:
    """The timings the writes play, back in +mark/-space form."""
    out: list[int] = []
    for write in writes:
        out += [t if i % 2 == 0 else -t for i, t in enumerate(write.timings)]
        if write.idle_after_us:
            out.append(-write.idle_after_us)
    return out


# --- plan_writes -------------------------------------------------------------------------------


def test_15_bit_chunk_splits_at_the_press_gaps() -> None:
    timings = chunk(CODES[Cmd.MAIN_VOL_UP], 4, GAP_MS)
    writes = plan_writes(timings, KERNEL_CAPS)
    # A press is ~153 ms on the air; two with the gap between would pass the 500 ms limit.
    assert len(writes) == 4
    assert {w.idle_after_us for w in writes} == {GAP_MS * 1000}
    assert all(decode(signed([w])) == [CODES[Cmd.MAIN_VOL_UP]] for w in writes)
    assert signed(writes) == timings


def test_denon_k_chunk_keeps_two_presses_per_write() -> None:
    code = DenonK(4, 1, 292)
    timings = chunk(code, 4, GAP_MS)
    writes = plan_writes(timings, KERNEL_CAPS)
    assert len(writes) == 2
    assert decode(signed(writes[:1])) == [code, code]
    assert signed(writes) == timings


def test_no_limits_is_one_write_and_the_trailing_idle() -> None:
    timings = chunk(CODES[Cmd.MAIN_ON], 3, GAP_MS)
    writes = plan_writes(timings, caps(max_send_duration_us=None))
    assert len(writes) == 1
    assert writes[0].idle_after_us == GAP_MS * 1000
    assert len(writes[0].timings) == len(timings) - 1


def test_long_spaces_are_cut_out_of_a_write() -> None:
    writes = plan_writes([500, -100, 500, -40_000, 500], caps(max_space_us=30_000))
    assert writes == [Write((500, 100, 500), 40_000), Write((500,), 0)]


def test_zeros_and_same_sign_neighbours_are_merged() -> None:
    assert plan_writes([300, 200, 0, -100, -50, 400], KERNEL_CAPS) == [Write((500, 150, 400))]


def test_unsplittable_timings_rejected() -> None:
    with pytest.raises(ValueError, match="don't fit"):
        plan_writes([600_000], KERNEL_CAPS)
    with pytest.raises(ValueError, match="start with a mark"):
        plan_writes([-100, 500], KERNEL_CAPS)


@given(
    st.lists(st.integers(1, 60_000), min_size=1, max_size=60),
    st.sampled_from([1, 3, 5, 11]),
    st.integers(60_000, 200_000),
    st.sampled_from([None, 60_000]),
)
def test_writes_fit_and_replay_the_timings(
    durations: list[int], max_timings: int, max_duration: int, max_space: int | None
) -> None:
    timings = [d if i % 2 == 0 else -d for i, d in enumerate(durations)]
    limits = caps(
        max_timings=max_timings, max_send_duration_us=max_duration, max_space_us=max_space
    )
    writes = plan_writes(timings, limits)
    assert signed(writes) == timings
    for write in writes:
        assert len(write.timings) % 2 == 1 and len(write.timings) <= max_timings
        assert sum(write.timings) <= max_duration
        assert max_space is None or max(write.timings[1::2], default=0) <= max_space


# --- LircTransport -----------------------------------------------------------------------------


@dataclass
class FakeKernel:
    """The LIRC syscalls of an mceusb-like device that exists while `path` does."""

    path: Path
    writes: list[tuple[int | None, tuple[int, ...]]] = field(default_factory=list)
    """(carrier at the time, timings) per write."""
    events: list[str] = field(default_factory=list)
    fail: dict[str, OSError] = field(default_factory=dict)
    carrier: int | None = None
    open_fds: set[int] = field(default_factory=set)

    def open(self, path: str) -> int:
        if not Path(path).exists():
            raise FileNotFoundError(errno.ENOENT, "No such file or directory", path)
        fd = 10 + len(self.open_fds)
        self.open_fds.add(fd)
        return fd

    def close(self, fd: int) -> None:
        self.open_fds.discard(fd)

    def ioctl(self, fd: int, request: int, buffer: bytearray) -> int:
        if request == ld.LIRC_GET_FEATURES:
            features = (
                ld.LIRC_CAN_SEND_PULSE
                | ld.LIRC_CAN_SET_SEND_CARRIER
                | ld.LIRC_CAN_SET_TRANSMITTER_MASK
            )
            buffer[:] = struct.pack("=I", features)
            return 0
        (value,) = struct.unpack("=I", buffer)
        if request == ld.LIRC_SET_SEND_MODE and "set_send_mode" in self.fail:
            raise self.fail["set_send_mode"]
        if request == ld.LIRC_SET_TRANSMITTER_MASK and value >= 1 << 2:
            return 2  # mceusb answers a too-wide mask with its emitter count
        if request == ld.LIRC_SET_SEND_CARRIER:
            self.carrier = value
        return 0

    def write(self, fd: int, data: bytes) -> int:
        if "write" in self.fail:
            raise self.fail["write"]
        timings = struct.unpack(f"={len(data) // 4}I", data)
        self.writes.append((self.carrier, timings))
        self.events.append(f"write {len(timings)}")
        return len(data)


@dataclass
class Rig:
    kernel: FakeKernel
    transport: LircTransport
    connection: list[bool]
    sleeps: list[float]
    gate: threading.Event


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    (tmp_path / "lirc-mce").touch()
    kernel = FakeKernel(tmp_path / "lirc-mce")
    connection: list[bool] = []
    sleeps: list[float] = []
    gate = threading.Event()
    gate.set()

    def sleep(seconds: float) -> None:
        kernel.events.append(f"sleep {seconds:g}")
        sleeps.append(seconds)
        assert gate.wait(5)

    transport = LircTransport(
        LircSettings(),
        0.5,
        connection.append,
        io=kernel,
        dev_root=tmp_path,
        sleep=sleep,
        retry_s=0.01,
    )
    return Rig(kernel, transport, connection, sleeps, gate)


async def wait_for(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(2):
        while not condition():
            await asyncio.sleep(0.005)


async def test_send_plays_every_press_and_waits_out_the_gaps(rig: Rig) -> None:
    await rig.transport.start()
    assert rig.transport.connected and rig.connection == [True]
    timings = chunk(CODES[Cmd.MAIN_VOL_UP], 2, GAP_MS)
    await rig.transport.send(timings, DENON_CARRIER_HZ)
    assert [carrier for carrier, _ in rig.kernel.writes] == [DENON_CARRIER_HZ] * 2
    assert rig.sleeps == [GAP_MS / 1000] * 2  # the trailing gap too, before send returns
    presses = [decode(signed([Write(timings)])) for _, timings in rig.kernel.writes]
    assert presses == [[CODES[Cmd.MAIN_VOL_UP]]] * 2
    await rig.transport.send(chunk(DenonK(4, 1, 292), 1, GAP_MS), DENONK_CARRIER_HZ)
    assert rig.kernel.writes[-1][0] == DENONK_CARRIER_HZ
    await rig.transport.stop()
    assert not rig.kernel.open_fds
    assert rig.connection == [True, False]


async def test_missing_device_is_not_connected_until_it_appears(rig: Rig) -> None:
    rig.kernel.path.unlink()
    await rig.transport.start()
    assert not rig.transport.connected and rig.connection == []
    assert rig.transport.problem is not None and "lirc-mce" in rig.transport.problem
    with pytest.raises(IrNotConnected, match="not ready"):
        await rig.transport.send(chunk(CODES[Cmd.MAIN_ON], 1, GAP_MS), DENON_CARRIER_HZ)
    assert rig.kernel.writes == []
    rig.kernel.path.touch()
    await wait_for(lambda: rig.transport.connected)
    assert rig.connection == [True] and rig.transport.problem is None
    await rig.transport.stop()


async def test_write_failure_is_unknown_and_reconnects(rig: Rig) -> None:
    await rig.transport.start()
    rig.kernel.fail["write"] = OSError(errno.ENODEV, "No such device")
    with pytest.raises(IrSendUnknown, match="No such device"):
        await rig.transport.send(chunk(CODES[Cmd.MAIN_ON], 1, GAP_MS), DENON_CARRIER_HZ)
    assert not rig.transport.connected and rig.connection == [True, False]
    del rig.kernel.fail["write"]
    await wait_for(lambda: rig.transport.connected)
    await rig.transport.send(chunk(CODES[Cmd.MAIN_ON], 1, GAP_MS), DENON_CARRIER_HZ)
    assert len(rig.kernel.writes) == 1
    await rig.transport.stop()


async def test_failure_before_the_first_write_sent_nothing(rig: Rig) -> None:
    await rig.transport.start()
    rig.kernel.fail["set_send_mode"] = OSError(errno.EIO, "Input/output error")
    with pytest.raises(IrNotConnected, match="Input/output error"):
        await rig.transport.send(chunk(CODES[Cmd.MAIN_ON], 1, GAP_MS), DENON_CARRIER_HZ)
    assert rig.kernel.writes == [] and not rig.transport.connected
    await rig.transport.stop()


async def test_failure_after_a_write_is_unknown(rig: Rig) -> None:
    await rig.transport.start()
    original = rig.kernel.write

    def write_once(fd: int, data: bytes) -> int:
        written = original(fd, data)
        rig.kernel.fail["write"] = OSError(errno.EPIPE, "Broken pipe")
        return written

    rig.kernel.write = write_once  # type: ignore[method-assign]
    with pytest.raises(IrSendUnknown, match="Broken pipe"):
        await rig.transport.send(chunk(CODES[Cmd.MAIN_VOL_UP], 2, GAP_MS), DENON_CARRIER_HZ)
    assert len(rig.kernel.writes) == 1
    await rig.transport.stop()


async def test_send_that_does_not_finish_is_unknown(rig: Rig) -> None:
    await rig.transport.start()
    rig.gate.clear()
    with pytest.raises(IrSendUnknown, match="not finished"):
        await rig.transport.send(chunk(CODES[Cmd.MAIN_ON], 1, GAP_MS), DENON_CARRIER_HZ)
    assert not rig.transport.connected
    rig.gate.set()  # the device check queued behind the stuck send now runs
    await wait_for(lambda: rig.transport.connected)
    await rig.transport.stop()


async def test_cancelled_send_finishes_before_the_next_starts(rig: Rig) -> None:
    await rig.transport.start()
    rig.gate.clear()
    first = asyncio.create_task(
        rig.transport.send(chunk(CODES[Cmd.MAIN_ON], 1, GAP_MS), DENON_CARRIER_HZ)
    )
    await wait_for(lambda: bool(rig.sleeps))
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    second = asyncio.create_task(
        rig.transport.send(chunk(CODES[Cmd.MAIN_OFF], 1, GAP_MS), DENON_CARRIER_HZ)
    )
    await asyncio.sleep(0.05)
    assert rig.kernel.events == ["write 95", f"sleep {GAP_MS / 1000:g}"]  # still in the gap
    rig.gate.set()
    await second
    assert rig.kernel.events[2:] == ["write 95", f"sleep {GAP_MS / 1000:g}"]
    await rig.transport.stop()
