"""The backend-neutral transmitter contract (lirc, fake here; esphome in the main plan)."""

from typing import Protocol

from irtx.model import Capabilities, Health, IrSequence, SendResult


class Transmitter(Protocol):
    def capabilities(self) -> Capabilities:
        """Limits the shaping layer must respect for this backend."""
        ...

    def health(self) -> Health:
        """Device presence, permissions and driver features, for ``doctor``."""
        ...

    def send(self, sequence: IrSequence) -> SendResult:
        """Emit the sequence, blocking until the IR has been sent; raise TransmitterError."""
        ...
