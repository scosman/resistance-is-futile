"""Random event sequences through the whole policy stack never break the volume invariants.

A hypothesis state machine drives receiver events (including malformed volumes), HA commands,
time steps (seconds to a day, so standby, auto-off and the nightly reset all fire), transmit
failures and disconnects through Controller → reconciler → IrAmpDriver → FakeIrTransport →
FakeDenonAmp, starting from a random saved state consistent with the amp. The amp rig checks
every press: never above a cap, and no anchor jumps above min(-40 dB, cap).
"""

import asyncio
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path
from typing import Any, ClassVar

from amp.rig import per_zone_config_data
from amp.test_reconciler_properties import (
    CONFIG,
    LOW_CAP_CONFIG,
    check_quiescent,
    zone_level,
    zone_start,
)
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from stereo.amp.model import ZoneId
from stereo.clock import FakeClock
from stereo.config import Config, validate_config
from stereo.control.store import SavedState
from stereo.events import HaCommand

from .rig import ControllerRig

PER_ZONE: Config = validate_config(per_zone_config_data(), source="per zone")

RECEIVER_KINDS = ["active_start", "active_end", "pause", "resume", "process_exited"]
VOLUMES = st.one_of(
    st.floats(-30, 0),
    st.sampled_from([-144.0, -30.0, 0.0, float("nan"), 5.0, -50.0, float("inf")]),
)
WAITS = st.sampled_from([0.05, 0.3, 2.0, 8.0, 60.0, 299.0, 300.0, 3600.0, 4 * 3600.0, 86_400.0])


class ControllerMachine(RuleBasedStateMachine):
    cfg: ClassVar[Config] = CONFIG

    def __init__(self) -> None:
        super().__init__()
        self.loop = asyncio.new_event_loop()
        self.dir = Path(tempfile.mkdtemp())
        self.rig: ControllerRig | None = None
        self.started_pushes = 0
        self.fixed = False

    def run(self, aw: Any) -> Any:
        return self.loop.run_until_complete(aw)

    @property
    def r(self) -> ControllerRig:
        assert self.rig is not None
        return self.rig

    @initialize(data=st.data())
    def start(self, data: st.DataObject) -> None:
        cfg = self.cfg
        starts = {zone: data.draw(zone_start(cfg, zone), label=zone) for zone in ZoneId}
        denon = [t.key for t in cfg.targets if t.kind == "denon"]
        record_on = data.draw(st.booleans(), label="record_on")
        hours_ago = data.draw(st.floats(0, 6), label="record started hours ago")
        saved = SavedState(
            zones={zone: believed for zone, (_, believed) in starts.items()},
            last_level={zone: data.draw(zone_level(cfg, zone)) for zone in ZoneId},
            airplay_db={key: data.draw(st.floats(-30, 0)) for key in denon},
            record_on=record_on,
            record_since=FakeClock().now() - timedelta(hours=hours_ago) if record_on else None,
        )
        real = {zone: r for zone, (r, _) in starts.items()}
        self.rig = ControllerRig(cfg, self.dir, zones=real, saved=saved)
        self.run(self.r.start())
        self.started_pushes = len(self.r.pushed)

    @rule(data=st.data())
    def receiver(self, data: st.DataObject) -> None:
        target = data.draw(st.sampled_from([t.key for t in self.cfg.targets]))
        kind = data.draw(st.sampled_from([*RECEIVER_KINDS, "volume"]))
        db = data.draw(VOLUMES) if kind == "volume" else None
        self.run(self.r.receiver(target, kind, db))
        self.run(self.r.advance(0.3))

    @rule(
        cmd=st.one_of(
            st.sampled_from(
                [
                    HaCommand("fix_volume"),
                    HaCommand("record_player", on=True),
                    HaCommand("record_player", on=False),
                ]
            ),
            st.floats(0, 100).map(lambda pct: HaCommand("volume", pct=pct)),
            st.floats(0, 100).map(lambda pct: HaCommand("zone2_volume", pct=pct)),
        )
    )
    def command(self, cmd: HaCommand) -> None:
        self.fixed |= cmd.kind == "fix_volume"
        self.run(self.r.command(cmd))
        self.run(self.r.advance(0.3))

    @rule(seconds=WAITS)
    def wait(self, seconds: float) -> None:
        self.run(self.r.advance(seconds))

    @rule(kind=st.sampled_from(["unknown", "not_connected"]), after=st.integers(0, 4))
    def transmit_failure(self, kind: Any, after: int) -> None:
        self.r.amp_rig.transport.fail_next(kind, after)

    @rule(up=st.booleans())
    def link(self, up: bool) -> None:
        self.r.amp_rig.transport.set_connected(up)
        self.run(self.r.advance(0.3))

    @invariant()
    def desired_levels_are_within_the_curve(self) -> None:
        if self.rig is None:
            return
        for zone, d, _ in self.r.pushed[self.started_pushes :]:
            z = self.cfg.amp.zones[zone]
            assert z.min_level <= d.level <= z.cap_level, (zone, d)

    @invariant()
    def no_preset_on_a_playing_zone_unless_fixed_or_lost(self) -> None:
        if self.rig is None:
            return
        known = [(b, a) for _, b, a, unknown in self.r.amp_rig.playing_presets if not unknown]
        assert self.fixed or known == []
        assert all(after <= before for before, after in known)

    async def ends_in_standby(self) -> None:
        """Once everything stops, standby (or the nightly reset, for zones whose power was
        unknown at startup) leaves every zone off."""
        for t in self.cfg.targets:
            await self.r.receiver(t.key, "active_end")
        await self.r.command(HaCommand("record_player", on=False))
        await self.r.advance(2 * 86_400)
        await self.r.settle(limit_s=86_400)
        for zone in ZoneId:
            assert self.r.truth(zone).on is False, zone
            assert self.r.believed(zone).on is False, zone

    def teardown(self) -> None:
        try:
            if self.rig is not None:
                self.r.amp_rig.transport.set_connected(True)
                self.run(self.r.settle(limit_s=86_400))
                for zone in ZoneId:
                    if self.r.amp_rig.rec.desired(zone) is not None:
                        check_quiescent(self.r.amp_rig, zone, self.r.amp_rig.rec.playing(zone))
                self.run(self.ends_in_standby())
                self.run(self.r.stop())
        finally:
            self.loop.close()
            shutil.rmtree(self.dir, ignore_errors=True)


SETTINGS = settings(
    max_examples=60,
    stateful_step_count=25,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)


class Option1Machine(ControllerMachine):
    cfg = CONFIG


class LowCapMachine(ControllerMachine):
    """Zone 2 capped below -40 dB: an anchor may jump up to the cap at most."""

    cfg = LOW_CAP_CONFIG


class PerZoneMachine(ControllerMachine):
    cfg = PER_ZONE


TestOption1 = Option1Machine.TestCase
TestOption1.settings = SETTINGS
TestLowCap = LowCapMachine.TestCase
TestLowCap.settings = SETTINGS
TestPerZone = PerZoneMachine.TestCase
TestPerZone.settings = SETTINGS
