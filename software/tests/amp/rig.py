"""Test rig: the amp stack in virtual time.

AmpReconciler → IrAmpDriver → FakeIrTransport → FakeDenonAmp, all on one FakeClock. With
`button=True` the same stack is built and driven through `ButtonAmp` (the `Amp` interface).
"""

import asyncio
import copy
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import pytest

from stereo.amp.amp import AmpCallbacks
from stereo.amp.button import ButtonAmp
from stereo.amp.ir_driver import IrAmpDriver
from stereo.amp.model import SAFE_LEVEL, AmpState, LevelRange, ZoneDesired, ZoneId, ZoneState
from stereo.amp.reconciler import AmpReconciler, Job, JobOutcome
from stereo.clock import FakeClock
from stereo.config import SOFTWARE_ROOT, Config, read_config_data, validate_config
from stereo.ir.codec import Code
from stereo.ir.codes import CODES, INPUTS, PRESET_CMDS, ZONE_CMDS
from stereo.ir.fake import FakeAmpConfig, FakeDenonAmp, FakeIrTransport, FakeZoneState

MAIN, ZONE2 = ZoneId.MAIN, ZoneId.ZONE2

CODE_NAMES: dict[Code, str] = {code: cmd.value for cmd, code in CODES.items()} | {
    code: f"{zone.upper()}_INPUT_{name}"
    for zone, inputs in INPUTS.items()
    for name, code in inputs.items()
}


TEST_IR_TIMING = {"press_gap_ms": 300, "chunk_presses": 4}
"""The IR timing the amp and controller tests are written for; the shipped values are live
measurements (TEST_RESULTS.md) and can change without touching the tests."""


def shipped_config_data(name: str) -> dict[str, Any]:
    """Raw merged data of a shipped config, with the test IR timing; safe to mutate."""
    data = copy.deepcopy(read_config_data(SOFTWARE_ROOT / "config" / name))
    data["ir"] |= TEST_IR_TIMING
    return data


def option1_config_data() -> dict[str, Any]:
    """The both-zones-on-one-target layout (IR driver, no surround, common.toml zone defaults).

    Derived from the shipped ``all_denon.toml`` with overrides that give the Option 1 target
    layout (one "stereo" target driving both zones at an offset).  Safe to mutate.
    """
    data = shipped_config_data("all_denon.toml")
    data["amp"]["driver"] = "ir"
    del data["amp"]["surround"]
    data["amp"].pop("serial", None)  # all_denon's serial overrides don't belong in the IR layout
    data["amp"]["zones"]["main"]["airplay_input"] = "cd"
    data["amp"]["zones"]["zone2"]["cap_db"] = -19.0
    data["amp"]["zones"]["zone2"]["min_db"] = -70.0
    data["schedule"]["standby_delay_s"] = 300
    data["record_player"]["zones"] = ["main", "zone2"]
    stereo = data["targets"][0]
    stereo["zones"] = ["main", "zone2"]
    stereo["zone2_offset_db"] = -11.5
    stereo["output"] = "hw:CARD=HD,DEV=0"  # analog out (option1 wiring, not all_denon's optical)
    data["targets"] = [stereo]
    return data


def per_zone_config_data() -> dict[str, Any]:
    """The per-zone target layout ("Stereo" -> main, "Outdoor Speakers" -> Zone 2) of the
    shipped all_denon config, on the IR driver for the IR-based rigs, without
    `[amp.surround]` (the Kitchen switch has no effect). Safe to mutate."""
    data = shipped_config_data("all_denon.toml")
    del data["amp"]["surround"]
    data["amp"]["driver"] = "ir"
    return data


def make_config(base: dict[str, Any], **zones: dict[str, Any]) -> Config:
    """The given raw config with per-zone overrides, e.g. `main={"anchor": "floor"}`."""
    base = copy.deepcopy(base)
    for zone, overrides in zones.items():
        base["amp"]["zones"][zone].update(overrides)
    return validate_config(base, source="test")


def truth(on: bool = False, input: str | None = "cd", level: int = -60) -> FakeZoneState:
    return FakeZoneState(on=on, input=input, level=level)


def believing(**levels: LevelRange) -> Callable[[FakeDenonAmp], AmpState]:
    """A believed state that matches the fake amp except for the given zones' level ranges."""

    def build(amp: FakeDenonAmp) -> AmpState:
        state = believed_from(amp)
        for zone, level in levels.items():
            state = state.with_zone(ZoneId(zone), level=level)
        return state

    return build


def believed_from(amp: FakeDenonAmp) -> AmpState:
    """A believed state that matches the fake amp exactly."""
    return AmpState(
        {
            zone: ZoneState(on=z.on, input=z.input, level=LevelRange.at(z.level))
            for zone, z in amp.zones.items()
        }
    )


class Rig:
    def __init__(
        self,
        cfg: Config,
        *,
        zones: Mapping[ZoneId, FakeZoneState] | None = None,
        believed: Callable[[FakeDenonAmp], AmpState] = believed_from,
        presets_work: bool = True,
        button: bool = False,
    ) -> None:
        self.cfg = cfg
        self.clock = FakeClock()
        self.amp = FakeDenonAmp(
            FakeAmpConfig.from_amp_config(cfg.amp, presets_work=presets_work),
            zones or {MAIN: truth(), ZONE2: truth(level=-90)},
        )
        press = self.amp.press

        vol_up = {CODES[cmds.vol_up] for cmds in ZONE_CMDS.values()}
        presets = {CODES[cmd]: zone for zone, cmds in PRESET_CMDS.items() for cmd in cmds.values()}
        self.playing_presets: list[tuple[ZoneId, int, int, bool]] = []
        """(zone, real level before, after, believed range fully unknown at send start) for every
        preset sent while the zone played."""
        self._playing_at_send: dict[ZoneId, bool] = {}
        self._unknown_at_send: dict[ZoneId, bool] = {}

        def checked_press(code: Code, t: float, duration: float = 0.0) -> None:
            before = {zone: z.level for zone, z in self.amp.zones.items()}
            press(code, t, duration)
            for zone, real in self.amp.zones.items():
                cap = cfg.amp.zones[zone].cap_level
                assert real.level <= cap, (zone, real.level)
                if code not in vol_up and real.level > before[zone]:
                    # An anchor that jumps up lands no higher than -40 dB or the cap.
                    assert real.level <= min(SAFE_LEVEL, cap), (zone, before[zone], real.level)
            zone = presets.get(code)
            # Judged when the send started: a send on the air can't be recalled when playback
            # starts during it.
            if zone is not None and self._playing_at_send.get(zone, False):
                self.playing_presets.append(
                    (zone, before[zone], self.amp.zones[zone].level, self._unknown_at_send[zone])
                )

        self.amp.press = checked_press  # type: ignore[method-assign]
        self.changes: list[AmpState] = []
        self.amp_listener: Callable[[AmpState], None] | None = None
        """Also told of every believed-state change (a Controller on top of the rig)."""
        self.job_listener: Callable[[Any, JobOutcome], None] | None = None

        def changed(state: AmpState) -> None:
            self.changes.append(state)
            if self.amp_listener is not None:
                self.amp_listener(state)

        def job_done(job: Job, outcome: JobOutcome) -> None:
            self.jobs.append((job, outcome))
            if self.job_listener is not None:
                self.job_listener(job, outcome)

        self.jobs: list[tuple[Job, JobOutcome]] = []
        self.connections: list[bool] = []
        """With `button=True`: what reached `on_connection`."""
        self.externals: list[tuple[ZoneId, ZoneState]] = []
        self.button: ButtonAmp | None = None
        self.transport: FakeIrTransport
        self.driver: IrAmpDriver
        self.rec: AmpReconciler
        if button:
            self.button = ButtonAmp(
                cfg,
                self.clock,
                believed(self.amp),
                AmpCallbacks(
                    on_change=changed,
                    on_external=lambda zone, z: self.externals.append((zone, z)),
                    on_job_done=job_done,
                    on_connection=self.connections.append,
                ),
                make_transport=self._make_transport,
            )
            self.driver, self.rec = self.button.driver, self.button.reconciler
        else:
            self._make_transport(lambda c: self.rec.on_connection(c))
            self.driver = IrAmpDriver(
                self.transport, cfg.amp, cfg.ir, self.clock, believed(self.amp), changed
            )
            self.rec = AmpReconciler(
                self.driver,
                self.clock,
                debounce_s=cfg.schedule.debounce_ms / 1000,
                on_job_done=job_done,
            )
        self.task: asyncio.Task[None] | None = None

    def _make_transport(self, on_connection: Callable[[bool], None]) -> FakeIrTransport:
        self.transport = FakeIrTransport(self.amp, self.clock, on_connection=on_connection)
        send = self.transport.send

        async def recorded_send(timings: Sequence[int], carrier_hz: int) -> None:
            self._playing_at_send = {zone: self.rec.playing(zone) for zone in ZoneId}
            self._unknown_at_send = {
                zone: self.driver.state.zones[zone].level == self.driver.caps(zone).unknown_range()
                for zone in ZoneId
            }
            await send(timings, carrier_hz)

        self.transport.send = recorded_send  # type: ignore[method-assign]
        return self.transport

    async def start(self, *, connected: bool = True) -> Rig:
        if self.button is not None:
            if connected:
                await self.button.start()
            self.task = asyncio.create_task(self.button.run())
        else:
            if connected:
                await self.transport.start()
            self.task = asyncio.create_task(self.rec.run())
        await self.clock.settle()
        return self

    async def stop(self) -> None:
        if self.task is not None:
            self.task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await self.task

    async def settle(self, limit_s: float = 3600) -> None:
        """Run in virtual time until the reconciler has nothing left to do."""
        try:
            await self.clock.run(self.rec.wait_idle(), limit_s)
        finally:
            self.check()

    async def advance(self, seconds: float) -> None:
        await self.clock.advance(seconds)
        self.check()

    def check(self) -> None:
        """The reconciler is alive, and the real amp is inside what the software believes."""
        assert self.task is not None
        if self.task.done():
            self.task.result()  # re-raises what crashed it
            raise AssertionError("reconciler exited")
        for zone, real in self.amp.zones.items():
            assert real.level <= self.cfg.amp.zones[zone].cap_level, (zone, real.level)
            if self.sending():
                continue  # the believed state catches up when the send returns
            believed = self.driver.state.zones[zone]
            assert real.level in believed.level, (zone, real.level, believed.level)
            if believed.on is not None:
                assert real.on == believed.on, zone
            if believed.input is not None and real.on:
                assert real.input == believed.input, zone

    def sending(self) -> bool:
        if not self.transport.sends:
            return False
        last = self.transport.sends[-1]
        return self.clock.monotonic() < last.t + sum(abs(t) for t in last.timings) / 1e6

    def want(
        self, zone: ZoneId, *, on: bool = True, input: str = "cd", level: int, playing: bool = True
    ) -> None:
        target = self.button or self.rec
        target.set_desired(zone, ZoneDesired(on, input, level), playing=playing)

    def sent(self) -> list[tuple[str, int]]:
        """(command, presses) per send, in order."""
        return [(CODE_NAMES[r.codes[0]], len(r.codes)) for r in self.transport.sends]

    def presses(self) -> list[str]:
        return [CODE_NAMES[code] for r in self.transport.sends for code in r.codes]

    def believed(self, zone: ZoneId) -> ZoneState:
        return self.driver.state.zones[zone]
