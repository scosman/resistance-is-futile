"""Random sequences through `SerialAmp` and the model amp never break the serial invariants."""

import asyncio
import dataclasses
import itertools
from typing import Any

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from serial_rig import LEVEL_CMDS, MAIN, ZONE2, SerialRig, serial_config, surround_config

from stereo.amp.amp import FixJob
from stereo.amp.model import Level, ZoneDesired, ZoneId
from stereo.config import Config
from stereo.serial import protocol
from stereo.serial.fake import FakeZone
from stereo.serial.protocol import Volume

CFG = serial_config()
"""Option 1; its levels (Zone 2 cap -19 dB) are also within all_denon's (cap -12 dB)."""
SURROUND_CFG = surround_config()
S = CFG.amp.serial
assert SURROUND_CFG.amp.serial == S
INPUT_NAMES = ["cd", "phono", "tv"]
FIELDS = ("on", "input", "level", "surround")


def zone_level(zone: ZoneId) -> st.SearchStrategy[Level]:
    z = CFG.amp.zones[zone]
    return st.integers(z.min_level // z.step, z.cap_level // z.step).map(lambda n: n * z.step)


def any_level(zone: ZoneId) -> st.SearchStrategy[Level]:
    """What a knob can do: anywhere in the protocol's range, above the cap too."""
    lo, hi = protocol.LEVEL_RANGE[zone]
    step = CFG.amp.zones[zone].step
    return st.integers(lo // step, hi // step).map(lambda n: n * step)


zones_st = st.sampled_from([MAIN, ZONE2])


@st.composite
def want(draw: st.DrawFn) -> tuple[Any, ...]:
    zone = draw(zones_st)
    return (
        "want",
        zone,
        draw(st.booleans()),
        draw(st.sampled_from(INPUT_NAMES)),
        draw(zone_level(zone)),
        draw(st.booleans()),  # the Kitchen switch (main's mode, with [amp.surround])
    )


@st.composite
def knob(draw: st.DrawFn) -> tuple[Any, ...]:
    zone = draw(zones_st)
    return ("knob", zone, draw(any_level(zone)), draw(st.booleans()))


ops = st.one_of(
    want(),
    want(),  # twice as likely: more fields end up current, so more are checked
    knob(),
    st.tuples(st.just("remote_power"), st.one_of(st.none(), zones_st), st.booleans()),
    st.tuples(st.just("remote_input"), zones_st, st.sampled_from(INPUT_NAMES)),
    st.tuples(st.just("remote_mode"), st.sampled_from(["STEREO", "7CH STEREO", "DIRECT"])),
    st.tuples(st.just("mains"), st.booleans()),
    st.tuples(st.just("link"), st.booleans()),
    st.tuples(st.just("fix")),
    st.tuples(st.just("wait"), st.floats(0, 40)),
)


@st.composite
def start(draw: st.DrawFn) -> tuple[bool, dict[ZoneId, FakeZone], bool]:
    zones = {
        zone: FakeZone(
            draw(st.booleans()),
            protocol.INPUTS[zone][draw(st.sampled_from(INPUT_NAMES))],
            draw(zone_level(zone)),
        )
        for zone in ZoneId
    }
    # Main's mode per input (rules D, E); DIRECT is neither Kitchen mode, so it needs a set.
    modes = st.sampled_from(["STEREO", "7CH STEREO", "DIRECT"])
    zones[MAIN].modes = {code: draw(modes) for code in ("CD", "PHONO", "TV/CBL")}
    return draw(st.booleans()), zones, draw(st.booleans())


class Scenario:
    def __init__(
        self, power: bool, zones: dict[ZoneId, FakeZone], silent: bool, cfg: Config = CFG
    ) -> None:
        self.cfg = cfg
        self.rig = SerialRig(cfg, power=power, zones=zones, standby_silent=silent)
        self.step = 0
        self.changed: dict[tuple[ZoneId, str], int] = {}
        """(zone, field) -> step of the last desired change the amp must act on."""
        self.external: dict[tuple[ZoneId, str], int] = {}
        """(zone, field) -> step of the last change made at the amp."""
        self.desired: dict[ZoneId, ZoneDesired] = {}
        self.fixes: list[tuple[int, FixJob]] = []
        self.fixed: dict[int, list[ZoneId]] = {}
        """Per Fix: the zones it re-asserted (on, and desired on, after its read)."""
        reassert = self.rig.amp._reassert_fixes

        def spy() -> None:
            amp = self.rig.amp
            for run in amp._fixes:
                if not run.read:
                    self.fixed[id(run.job)] = [
                        zone
                        for zone in ZoneId
                        if amp.state.zones[zone].on is True and self.desired[zone].on
                    ]
            reassert()

        self.rig.amp._reassert_fixes = spy  # type: ignore[method-assign]

    async def run(self, steps: list[tuple[Any, ...]]) -> None:
        rig = self.rig
        await rig.start()
        try:
            surround = self.cfg.amp.surround
            for zone in ZoneId:
                park = surround.kitchen_on if surround is not None and zone == MAIN else None
                self.set_desired(
                    zone, ZoneDesired(False, "cd", CFG.amp.zones[zone].min_level, park)
                )
            for op in steps:
                self.step += 1
                await self.apply(op)
                await rig.advance(0.3)
            rig.model.mains(True)
            rig.link.replug()
            rig.model.standby_silent = False  # ensure recovery from standby
            await rig.settle(limit_s=3600)
            done = [job for job, outcome in rig.jobs if outcome == "done"]
            for step, job in self.fixes:
                if not any(job is j for j in done):
                    continue
                for zone in self.fixed.get(id(job), ()):
                    # It re-asserted input and level, and set main's mode (its settings).
                    for name in ("input", "level", "surround"):
                        self.changed[(zone, name)] = max(self.changed[(zone, name)], step)
            self.check_quiescent()
            self.check_wire()
        finally:
            await rig.stop()

    def set_desired(self, zone: ZoneId, d: ZoneDesired) -> None:
        before = self.desired.get(zone)
        powering_on = d.on and (before is None or not before.on)
        for name in FIELDS:
            if powering_on or before is None or getattr(before, name) != getattr(d, name):
                self.changed[(zone, name)] = self.step
        self.desired[zone] = d
        self.rig.amp.set_desired(zone, d, playing=d.on)

    def touched(self, zones: list[ZoneId], *fields: str) -> None:
        for zone in zones:
            for name in fields:
                self.external[(zone, name)] = self.step

    async def apply(self, op: tuple[Any, ...]) -> None:
        rig = self.rig
        match op:
            case ("want", zone, on, input, level, kitchen):
                surround = self.cfg.amp.surround
                mode = None
                if surround is not None and zone == MAIN:
                    # As the Controller: by the switch while on, the park mode while off.
                    mode = surround.kitchen_on if kitchen or not on else surround.kitchen_off
                self.set_desired(zone, ZoneDesired(on, input, level, mode))
            case ("knob", zone, level, adopt):
                seen = len(rig.externals)
                await self.external_alone(lambda: rig.model.knob(zone, level))
                self.touched([zone], "level")
                d = self.desired[zone]
                reported = [z for zn, z in rig.externals[seen:] if zn == zone and z.level.exact]
                if adopt and d.on and reported:  # what the Controller does with the report
                    curve = CFG.amp.zones[zone]
                    adopted = max(curve.min_level, min(reported[-1].level.lo, curve.cap_level))
                    self.desired[zone] = dataclasses.replace(d, level=adopted)
                    rig.amp.adopt(zone, self.desired[zone], playing=True)
            case ("remote_power", zone, on):
                await self.external_alone(lambda: rig.model.remote_power(zone, on))
                self.touched(list(ZoneId) if zone is None else [zone], *FIELDS)
            case ("remote_input", zone, name):
                await self.external_alone(lambda: rig.model.remote_input(zone, name))
                self.touched([zone], "input", "surround")  # main's input recalls its mode
            case ("remote_mode", name):
                await self.external_alone(lambda: rig.model.remote_mode(name))
                self.touched([MAIN], "surround")
            case ("mains", on):
                rig.model.mains(on)
                self.touched(list(ZoneId), *FIELDS)
                # The driver only learns of a cut from a silence (the keepalive at the latest).
                await rig.advance(S.keepalive_s + S.reply_timeout_s + 1)
            case ("link", up):
                if up:
                    rig.link.replug()
                else:
                    rig.link.unplug()
            case ("fix",):
                job = FixJob(tuple(ZoneId))
                self.fixes.append((self.step, job))
                rig.amp.request(job)
            case ("wait", seconds):
                await rig.advance(seconds)

    async def external_alone(self, change: Any) -> None:
        """A change at the amp while the driver is quiet sends nothing but queries."""
        rig = self.rig
        if not (rig.amp.connected and rig.link.connected and rig.model.mains_on):
            change()
            return
        try:
            await rig.settle(limit_s=120)
        except TimeoutError:  # not answering (e.g. silent in standby after a mains cut)
            change()
            return
        mark = rig.mark()
        change()
        await rig.advance(S.settle_s + 2)
        assert all(cmd.endswith("?") for cmd in rig.sent_since(mark)), rig.sent_since(mark)

    def check_quiescent(self) -> None:
        """After quiescence, each field the amp was last asked about is what the amp does."""
        model = self.rig.model
        for zone, d in self.desired.items():

            def current(name: str, zone: ZoneId = zone) -> bool:
                return self.changed.get((zone, name), -1) > self.external.get((zone, name), -1)

            if current("on"):
                assert model.on(zone) is d.on, (zone, d)
            if not (d.on and model.on(zone)):
                continue
            if current("input"):
                assert model.zones[zone].input == protocol.INPUTS[zone][d.input], (zone, d)
            if current("level"):
                assert model.zones[zone].level == d.level, (zone, d)
            if current("surround") and d.surround is not None:
                assert protocol.mode_reported(d.surround, model.reported_mode), (zone, d)

    def check_wire(self) -> None:
        sent, lines = self.rig.link.sent, self.rig.link.lines
        for _, cmd in sent:
            msg = protocol.parse(cmd)
            if isinstance(msg, Volume) and cmd.startswith(LEVEL_CMDS[msg.zone]):
                assert msg.level is not None
                assert msg.level <= CFG.amp.zones[msg.zone].cap_level, cmd
        for t, cmd in sent:
            if cmd == "PWON":
                early = [c for u, c in sent if t <= u < t + S.settle_s]
                assert set(early) <= {"PWON", "PW?"}, early
        gap = S.min_gap_ms / 1000
        wait = min(S.reply_timeout_s, S.z2_collect_ms / 1000)
        for (t1, _), (t2, cmd) in itertools.pairwise(sent):
            assert t2 - t1 >= gap - 1e-9, cmd
            answered = any(t1 < u <= t2 for u, _ in lines)
            assert answered or t2 - t1 >= wait - 1e-9, (t1, t2, cmd)


SETTINGS = settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])


@SETTINGS
@given(start(), st.booleans(), st.lists(ops, max_size=20))
def test_stateful(
    begin: tuple[bool, dict[ZoneId, FakeZone], bool], surround: bool, steps: list
) -> None:
    """On Option 1 or on all_denon (main's surround mode too), in one test: the same example
    budget, so a known rare failure (a stale `wake_off`) isn't hit twice as often."""
    asyncio.run(Scenario(*begin, cfg=SURROUND_CFG if surround else CFG).run(steps))
