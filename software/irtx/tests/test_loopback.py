"""End-to-end send/receive on the kernel's rc-loopback device (``modprobe rc-loopback``).

Skipped unless a readable/writable rc-loopback LIRC device exists (not in containers/CI).
"""

import os
import select
import struct
import time
from pathlib import Path

import pytest

from irtx.backends.lirc import LircSettings, LircTransmitter
from irtx.backends.lirc_device import OsSysIO
from irtx.model import Emitters, IrSequence
from tests.fakes import frame

LIRC_SET_REC_MODE = 0x40046912
LIRC_MODE_MODE2 = 0x00000004
LIRC_MODE2_MASK = 0xFF000000
LIRC_MODE2_PULSE = 0x01000000
LIRC_MODE2_SPACE = 0x00000000
LIRC_VALUE_MASK = 0x00FFFFFF
TOLERANCE_US = 100


def find_loopback_device(sysfs: Path = Path("/sys")) -> str | None:
    for rc in sorted((sysfs / "class" / "rc").glob("rc*")):
        try:
            if "DRV_NAME=rc-loopback" not in (rc / "uevent").read_text():
                continue
        except OSError:
            continue
        for lirc in rc.glob("lirc*"):
            path = f"/dev/{lirc.name}"
            if os.access(path, os.R_OK | os.W_OK):
                return path
    return None


def receive(fd: int, timeout_s: float) -> list[tuple[bool, int]]:
    samples: list[tuple[bool, int]] = []
    deadline = time.monotonic() + timeout_s
    while (remaining := deadline - time.monotonic()) > 0:
        ready, _, _ = select.select([fd], [], [], remaining)
        if not ready:
            break
        data = os.read(fd, 4 * 64)
        for (raw,) in struct.iter_unpack("=I", data):
            kind = raw & LIRC_MODE2_MASK
            if kind in (LIRC_MODE2_PULSE, LIRC_MODE2_SPACE):
                samples.append((kind == LIRC_MODE2_PULSE, raw & LIRC_VALUE_MASK))
            else:  # timeout / overflow ends the burst
                return samples
    return samples


DEVICE = find_loopback_device()


@pytest.mark.loopback
@pytest.mark.skipif(DEVICE is None, reason="no accessible rc-loopback LIRC device")
def test_loopback_send_receive() -> None:
    assert DEVICE is not None
    sent = frame(2000, 1000, 600, 600, 600, 1600, 600)
    reader = os.open(DEVICE, os.O_RDONLY | os.O_NONBLOCK)
    try:
        OsSysIO().ioctl(reader, LIRC_SET_REC_MODE, bytearray(struct.pack("=I", LIRC_MODE_MODE2)))
        with LircTransmitter(LircSettings(device=DEVICE, emitters=Emitters.ONE)) as tx:
            result = tx.send(IrSequence.single(sent))
        samples = receive(reader, timeout_s=1.0)
    finally:
        os.close(reader)
    while samples and not samples[0][0]:
        samples.pop(0)  # leading space before the first pulse
    received = [value for _, value in samples[: len(sent.timings)]]
    assert [is_pulse for is_pulse, _ in samples[: len(sent.timings)]] == [
        index % 2 == 0 for index in range(len(sent.timings))
    ]
    assert all(abs(r - s) <= TOLERANCE_US for r, s in zip(received, sent.timings, strict=True))
    assert result.elapsed_s >= sent.duration_us / 1e6 * 0.9
