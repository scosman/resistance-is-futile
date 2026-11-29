"""Test doubles: a fake kernel LIRC layer and capability builders."""

from __future__ import annotations

import errno
import os
import struct
from dataclasses import dataclass, field, replace
from pathlib import Path

from irtx.backends import lirc_device as ld
from irtx.backends.fake import DEFAULT_FAKE_CAPABILITIES
from irtx.model import Capabilities, IrFrame

MCEUSB_FEATURES = (
    ld.LIRC_CAN_SEND_PULSE | ld.LIRC_CAN_SET_SEND_CARRIER | ld.LIRC_CAN_SET_TRANSMITTER_MASK
)
_ALL_FEATURES = MCEUSB_FEATURES | ld.LIRC_CAN_SET_SEND_DUTY_CYCLE
_KERNEL_MAX_VALUES = 1024
_KERNEL_MAX_DURATION_US = 500_000


@dataclass(frozen=True)
class Write:
    carrier_hz: int | None
    duty_cycle: int | None
    mask: int | None
    send_mode: int | None
    timings: tuple[int, ...]


@dataclass
class FakeLircNode:
    """Mimics drivers/media/rc/lirc_dev.c plus an mceusb-like driver."""

    features: int = MCEUSB_FEATURES
    emitters: int = 2
    carrier_hz: int | None = None
    duty_cycle: int | None = None
    mask: int | None = None
    send_mode: int | None = None
    writes: list[Write] = field(default_factory=list)
    calls: list[tuple[str, int]] = field(default_factory=list)
    fail: dict[str, OSError] = field(default_factory=dict)
    short_write: bool = False


_SETTERS = {
    ld.LIRC_SET_SEND_MODE: ("set_send_mode", 0),
    ld.LIRC_SET_SEND_CARRIER: ("set_send_carrier", ld.LIRC_CAN_SET_SEND_CARRIER),
    ld.LIRC_SET_SEND_DUTY_CYCLE: ("set_send_duty_cycle", ld.LIRC_CAN_SET_SEND_DUTY_CYCLE),
    ld.LIRC_SET_TRANSMITTER_MASK: ("set_transmitter_mask", ld.LIRC_CAN_SET_TRANSMITTER_MASK),
}


class FakeLircKernel:
    """A SysIO that routes syscalls to FakeLircNodes keyed by real path."""

    def __init__(self) -> None:
        self.nodes: dict[str, FakeLircNode] = {}
        self._open: dict[int, FakeLircNode] = {}
        self._next_fd = 10
        self.closed: list[int] = []

    def add(self, path: str | Path, node: FakeLircNode | None = None) -> FakeLircNode:
        node = node or FakeLircNode()
        self.nodes[os.path.realpath(path)] = node
        return node

    def open(self, path: str) -> int:
        node = self.nodes.get(os.path.realpath(path))
        if node is None:
            raise FileNotFoundError(errno.ENOENT, "No such file or directory", path)
        if "open" in node.fail:
            raise node.fail["open"]
        fd = self._next_fd
        self._next_fd += 1
        self._open[fd] = node
        return fd

    def close(self, fd: int) -> None:
        del self._open[fd]
        self.closed.append(fd)

    def ioctl(self, fd: int, request: int, buffer: bytearray) -> int:
        node = self._open[fd]
        if request in (ld.LIRC_GET_FEATURES, ld.LIRC_GET_SEND_MODE):
            name = "get_features" if request == ld.LIRC_GET_FEATURES else "get_send_mode"
            node.calls.append((name, 0))
            value = node.features if request == ld.LIRC_GET_FEATURES else ld.LIRC_MODE_PULSE
            buffer[:] = struct.pack("=I", value)
            return 0
        name, feature = _SETTERS[request]
        (value,) = struct.unpack("=I", buffer)
        node.calls.append((name, value))
        if name in node.fail:
            raise node.fail[name]
        if feature and not node.features & feature:
            raise OSError(errno.ENOTTY, "Inappropriate ioctl for device")
        match name:
            case "set_send_mode":
                if value != ld.LIRC_MODE_PULSE:
                    raise OSError(errno.EINVAL, "Invalid argument")
                node.send_mode = value
            case "set_send_carrier":
                node.carrier_hz = value
            case "set_send_duty_cycle":
                if not 0 < value < 100:
                    raise OSError(errno.EINVAL, "Invalid argument")
                node.duty_cycle = value
            case "set_transmitter_mask":
                if value >= 1 << node.emitters:
                    return node.emitters
                node.mask = value
        return 0

    def write(self, fd: int, data: bytes) -> int:
        node = self._open[fd]
        if "write" in node.fail:
            raise node.fail["write"]
        count = len(data) // 4
        timings = struct.unpack(f"={count}I", data)
        if (
            len(data) % 4
            or count > _KERNEL_MAX_VALUES
            or count % 2 == 0
            or sum(timings) > _KERNEL_MAX_DURATION_US
            or 0 in timings
        ):
            raise OSError(errno.EINVAL, "Invalid argument")
        node.writes.append(
            Write(node.carrier_hz, node.duty_cycle, node.mask, node.send_mode, timings)
        )
        return len(data) - 4 if node.short_write else len(data)


def make_dev_tree(root: Path, *names: str, stable: str | None = None) -> Path:
    """Create /dev-like files; ``stable`` makes lirc-mce a symlink to that node."""
    root.mkdir(parents=True, exist_ok=True)
    for name in names:
        (root / name).touch(mode=0o666)
    if stable is not None:
        (root / "lirc-mce").symlink_to(root / stable)
    return root


def make_sysfs(root: Path, *, module_loaded: bool, bound: dict[str, str] | None = None) -> Path:
    """Create /sys/module/mceusb and /sys/class/lirc/<name>/device/device/driver links."""
    if module_loaded:
        (root / "module" / "mceusb").mkdir(parents=True)
    for lirc_name, driver in (bound or {}).items():
        driver_dir = root / "bus" / "usb" / "drivers" / driver
        driver_dir.mkdir(parents=True, exist_ok=True)
        interface = root / "class" / "lirc" / lirc_name / "device" / "device"
        interface.mkdir(parents=True)
        (interface / "driver").symlink_to(driver_dir)
    root.mkdir(parents=True, exist_ok=True)
    return root


def caps(**changes: object) -> Capabilities:
    return replace(DEFAULT_FAKE_CAPABILITIES, **changes)  # type: ignore[arg-type]


def frame(*timings: int, carrier_hz: int = 38_000, duty_cycle: int | None = None) -> IrFrame:
    return IrFrame(carrier_hz=carrier_hz, timings=timings, duty_cycle=duty_cycle)
