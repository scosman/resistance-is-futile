"""`make_amp`: the `Amp` implementation `amp.driver` selects."""

from collections.abc import Mapping

from stereo.amp.amp import Amp, AmpCallbacks
from stereo.amp.button import ButtonAmp
from stereo.amp.ir_driver import initial_state
from stereo.amp.model import ZoneId, ZoneState
from stereo.clock import Clock
from stereo.config import Config, Secrets
from stereo.serial.amp import SerialAmp
from stereo.serial.fake import FakeDenon, FakeLink
from stereo.serial.link import DenonLink, Link

FAKE_DEVICE = "fake"


def make_amp(
    cfg: Config,
    secrets: Secrets,
    clock: Clock,
    saved_zones: Mapping[ZoneId, ZoneState] | None,
    callbacks: AmpCallbacks,
) -> Amp:
    """`saved_zones`: the believed amp state from `.state/`, if any. Over serial it is ignored:
    the amp is read at startup."""
    if cfg.amp.driver == "serial":
        return SerialAmp(cfg, clock, callbacks, serial_link(cfg, clock))
    initial = initial_state(cfg.amp, saved_zones)
    return ButtonAmp(cfg, clock, initial, callbacks, esphome_psk=secrets.esphome_noise_psk)


def serial_link(cfg: Config, clock: Clock) -> Link:
    """The port `amp.serial.device` names; "fake" is a model amp in-process."""
    s = cfg.amp.serial
    if s.device == FAKE_DEVICE:
        return FakeLink(FakeDenon(clock, settle_s=s.settle_s), clock)
    return DenonLink(s.device, clock, reopen_s=s.reopen_s)
