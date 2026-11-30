"""Backend selection by config (``ir.transmitter``) or CLI flag."""

from __future__ import annotations

from typing import Literal

from irtx.backends.fake import FakeTransmitter
from irtx.backends.lirc import LircSettings, LircTransmitter
from irtx.backends.lirc_device import SysIO
from irtx.model import TransmitterError
from irtx.transmitter import Transmitter

type BackendName = Literal["lirc", "esphome", "fake"]
BACKENDS: tuple[BackendName, ...] = ("lirc", "esphome", "fake")


def make_transmitter(
    backend: BackendName, lirc: LircSettings, io: SysIO | None = None
) -> Transmitter:
    match backend:
        case "lirc":
            return LircTransmitter(lirc, io)
        case "fake":
            return FakeTransmitter()
        case "esphome":
            raise TransmitterError(
                "the esphome backend is provided by the main stereo plan, not by irtx"
            )
