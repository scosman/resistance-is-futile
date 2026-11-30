"""`make_amp`: the `Amp` implementation `amp.driver` selects (IR only for now)."""

from collections.abc import Mapping

from stereo.amp.amp import Amp, AmpCallbacks
from stereo.amp.button import ButtonAmp
from stereo.amp.ir_driver import initial_state
from stereo.amp.model import ZoneId, ZoneState
from stereo.clock import Clock
from stereo.config import Config, Secrets


def make_amp(
    cfg: Config,
    secrets: Secrets,
    clock: Clock,
    saved_zones: Mapping[ZoneId, ZoneState] | None,
    callbacks: AmpCallbacks,
) -> Amp:
    """`saved_zones`: the believed amp state from `.state/`, if any."""
    initial = initial_state(cfg.amp, saved_zones)
    return ButtonAmp(cfg, clock, initial, callbacks, esphome_psk=secrets.esphome_noise_psk)
