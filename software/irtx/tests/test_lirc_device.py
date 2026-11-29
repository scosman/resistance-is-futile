import errno
import os
import struct
from pathlib import Path

import pytest

from irtx.backends import lirc_device as ld
from irtx.backends.lirc_device import LircDevice, OsSysIO
from irtx.model import TransmitterError
from tests.fakes import FakeLircKernel, FakeLircNode

PATH = "/dev/lirc0"


@pytest.fixture
def kernel() -> FakeLircKernel:
    k = FakeLircKernel()
    k.add(PATH)
    return k


@pytest.fixture
def node(kernel: FakeLircKernel) -> FakeLircNode:
    return kernel.nodes[os.path.realpath(PATH)]


def test_ioctl_numbers_match_linux_lirc_h() -> None:
    # Values of the _IOR/_IOW('i', nr, __u32) macros on Linux (x86, arm, arm64).
    assert ld.LIRC_GET_FEATURES == 0x80046900
    assert ld.LIRC_GET_SEND_MODE == 0x80046901
    assert ld.LIRC_SET_SEND_MODE == 0x40046911
    assert ld.LIRC_SET_SEND_CARRIER == 0x40046913
    assert ld.LIRC_SET_SEND_DUTY_CYCLE == 0x40046915
    assert ld.LIRC_SET_TRANSMITTER_MASK == 0x40046917
    assert (ld.LIRC_MODE_PULSE, ld.LIRC_CAN_SEND_PULSE) == (2, 2)
    assert ld.LIRC_CAN_SET_SEND_CARRIER == 0x100
    assert ld.LIRC_CAN_SET_SEND_DUTY_CYCLE == 0x200
    assert ld.LIRC_CAN_SET_TRANSMITTER_MASK == 0x400


def test_getters_read_the_kernel_buffer(kernel: FakeLircKernel, node: FakeLircNode) -> None:
    node.features = 0x702
    with LircDevice(PATH, kernel) as device:
        assert device.is_open
        assert device.get_features() == 0x702
        assert device.get_send_mode() == ld.LIRC_MODE_PULSE
    assert not device.is_open
    assert kernel.closed == [10]


def test_setters_pass_values_through_the_pointer(
    kernel: FakeLircKernel, node: FakeLircNode
) -> None:
    node.features |= ld.LIRC_CAN_SET_SEND_DUTY_CYCLE
    with LircDevice(PATH, kernel) as device:
        device.set_send_mode(ld.LIRC_MODE_PULSE)
        device.set_send_carrier(38_000)
        device.set_send_duty_cycle(33)
        assert device.set_transmitter_mask(2) == 0
    assert node.calls == [
        ("set_send_mode", 2),
        ("set_send_carrier", 38_000),
        ("set_send_duty_cycle", 33),
        ("set_transmitter_mask", 2),
    ]
    assert (node.carrier_hz, node.duty_cycle, node.mask) == (38_000, 33, 2)


def test_count_emitters_uses_the_kernels_rejection_value(
    kernel: FakeLircKernel, node: FakeLircNode
) -> None:
    node.emitters = 4
    with LircDevice(PATH, kernel) as device:
        assert device.count_emitters() == 4
    assert node.mask is None


def test_write_pulses_packs_native_uint32(kernel: FakeLircKernel, node: FakeLircNode) -> None:
    with LircDevice(PATH, kernel) as device:
        device.write_pulses((9000, 4500, 560))
    assert node.writes[0].timings == (9000, 4500, 560)


def test_short_write_raises(kernel: FakeLircKernel, node: FakeLircNode) -> None:
    node.short_write = True
    with LircDevice(PATH, kernel) as device, pytest.raises(TransmitterError, match="short write"):
        device.write_pulses((1, 2, 3))


def test_os_errors_become_transmitter_errors(kernel: FakeLircKernel, node: FakeLircNode) -> None:
    node.fail["write"] = OSError(errno.EINVAL, "Invalid argument")
    with LircDevice(PATH, kernel) as device:
        with pytest.raises(TransmitterError, match=r"/dev/lirc0: Invalid argument \(EINVAL\)"):
            device.write_pulses((1,))
        with pytest.raises(TransmitterError, match="ENOTTY"):
            device.set_send_duty_cycle(50)


def test_open_missing_device_raises(kernel: FakeLircKernel) -> None:
    with pytest.raises(TransmitterError, match=r"/dev/lirc9: .*ENOENT"):
        LircDevice("/dev/lirc9", kernel).open()


def test_calls_on_closed_device_raise(kernel: FakeLircKernel) -> None:
    device = LircDevice(PATH, kernel)
    with pytest.raises(TransmitterError, match="not open"):
        device.get_features()
    device.close()  # closing a closed device is a no-op


def test_open_is_idempotent(kernel: FakeLircKernel) -> None:
    device = LircDevice(PATH, kernel)
    device.open()
    device.open()
    device.close()
    assert kernel.closed == [10]


def test_os_sysio_round_trip_on_a_regular_file(tmp_path: Path) -> None:
    """The real syscall layer: open/write/close work; ioctl on a non-device fails cleanly."""
    path = tmp_path / "not-a-device"
    path.touch()
    io = OsSysIO()
    fd = io.open(str(path))
    try:
        assert io.write(fd, struct.pack("=I", 7)) == 4
        with pytest.raises(OSError, match="ioctl"):
            io.ioctl(fd, ld.LIRC_GET_FEATURES, bytearray(4))
    finally:
        io.close(fd)
    assert path.read_bytes() == struct.pack("=I", 7)


def test_real_device_layer_reports_non_lirc_file(tmp_path: Path) -> None:
    path = tmp_path / "lirc0"
    path.touch()
    with LircDevice(str(path)) as device, pytest.raises(TransmitterError, match="ENOTTY"):
        device.get_features()
