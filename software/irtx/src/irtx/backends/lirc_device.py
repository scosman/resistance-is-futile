"""Thin wrapper over a LIRC character device: the only module that touches the kernel.

Constants mirror ``include/uapi/linux/lirc.h``. Every ioctl passes a mutable 4-byte buffer:
the kernel reads/writes a ``__u32`` through the pointer, and ``fcntl.ioctl`` then returns the
syscall's own return value (needed for LIRC_SET_TRANSMITTER_MASK, see below).
"""

from __future__ import annotations

import errno
import fcntl
import os
import struct
from collections.abc import Callable
from typing import Protocol, Self

from irtx.model import TransmitterError

_IOC_WRITE = 1
_IOC_READ = 2
_LIRC_IOC_TYPE = ord("i")
_U32 = struct.Struct("=I")


def _ioc(direction: int, number: int) -> int:
    return (direction << 30) | (_U32.size << 16) | (_LIRC_IOC_TYPE << 8) | number


LIRC_GET_FEATURES = _ioc(_IOC_READ, 0x00)
LIRC_GET_SEND_MODE = _ioc(_IOC_READ, 0x01)
LIRC_SET_SEND_MODE = _ioc(_IOC_WRITE, 0x11)
LIRC_SET_SEND_CARRIER = _ioc(_IOC_WRITE, 0x13)
LIRC_SET_SEND_DUTY_CYCLE = _ioc(_IOC_WRITE, 0x15)
LIRC_SET_TRANSMITTER_MASK = _ioc(_IOC_WRITE, 0x17)

LIRC_MODE_PULSE = 0x00000002
LIRC_CAN_SEND_PULSE = LIRC_MODE_PULSE
LIRC_CAN_SET_SEND_CARRIER = 0x00000100
LIRC_CAN_SET_SEND_DUTY_CYCLE = 0x00000200
LIRC_CAN_SET_TRANSMITTER_MASK = 0x00000400

_ALL_TRANSMITTERS = 0xFFFFFFFF


class SysIO(Protocol):
    """The syscalls LircDevice needs; tests substitute a fake kernel."""

    def open(self, path: str) -> int: ...

    def close(self, fd: int) -> None: ...

    def ioctl(self, fd: int, request: int, buffer: bytearray) -> int: ...

    def write(self, fd: int, data: bytes) -> int: ...


class OsSysIO:
    def open(self, path: str) -> int:
        return os.open(path, os.O_RDWR | os.O_CLOEXEC)

    def close(self, fd: int) -> None:
        os.close(fd)

    def ioctl(self, fd: int, request: int, buffer: bytearray) -> int:
        return int(fcntl.ioctl(fd, request, buffer, True))

    def write(self, fd: int, data: bytes) -> int:
        return os.write(fd, data)


def describe_os_error(path: str, error: OSError) -> str:
    name = errno.errorcode.get(error.errno or 0, "error")
    return f"{path}: {error.strerror or error} ({name})"


class LircDevice:
    def __init__(self, path: str, io: SysIO | None = None) -> None:
        self.path = path
        self._io: SysIO = io if io is not None else OsSysIO()
        self._fd: int | None = None

    @property
    def is_open(self) -> bool:
        return self._fd is not None

    def open(self) -> None:
        if self._fd is None:
            self._fd = self._call(self._io.open, self.path)

    def close(self) -> None:
        if self._fd is not None:
            fd, self._fd = self._fd, None
            self._call(self._io.close, fd)

    def __enter__(self) -> Self:
        self.open()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def get_features(self) -> int:
        return self._get(LIRC_GET_FEATURES)

    def get_send_mode(self) -> int:
        return self._get(LIRC_GET_SEND_MODE)

    def set_send_mode(self, mode: int) -> None:
        self._set(LIRC_SET_SEND_MODE, mode)

    def set_send_carrier(self, carrier_hz: int) -> None:
        self._set(LIRC_SET_SEND_CARRIER, carrier_hz)

    def set_send_duty_cycle(self, percent: int) -> None:
        self._set(LIRC_SET_SEND_DUTY_CYCLE, percent)

    def set_transmitter_mask(self, mask: int) -> int:
        """Return 0 on success; drivers return the number of emitters if the mask is too wide."""
        return self._set(LIRC_SET_TRANSMITTER_MASK, mask)

    def count_emitters(self) -> int:
        """Probe the emitter count with an all-bits mask, which drivers reject with the count."""
        return self.set_transmitter_mask(_ALL_TRANSMITTERS)

    def write_pulses(self, timings: tuple[int, ...]) -> None:
        """Blocks until transmitted: the kernel sleeps out the buffer's duration, then returns."""
        data = struct.pack(f"={len(timings)}I", *timings)
        written = self._call(self._io.write, self._require_fd(), data)
        if written != len(data):
            raise TransmitterError(f"{self.path}: short write ({written} of {len(data)} bytes)")

    def _get(self, request: int) -> int:
        buffer = bytearray(_U32.size)
        self._call(self._io.ioctl, self._require_fd(), request, buffer)
        (value,) = _U32.unpack(buffer)
        return int(value)

    def _set(self, request: int, value: int) -> int:
        buffer = bytearray(_U32.pack(value))
        return self._call(self._io.ioctl, self._require_fd(), request, buffer)

    def _require_fd(self) -> int:
        if self._fd is None:
            raise TransmitterError(f"{self.path}: device is not open")
        return self._fd

    def _call[**P, R](self, function: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return function(*args, **kwargs)
        except OSError as error:
            raise TransmitterError(describe_os_error(self.path, error)) from error
