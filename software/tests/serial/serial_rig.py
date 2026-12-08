"""Test rig: `SerialAmp` on a `FakeDenon` through the in-process `FakeLink`, in virtual time."""

import asyncio
import contextlib
import copy
from collections.abc import Callable, Mapping
from typing import Any

from amp.rig import option1_config_data, shipped_config_data

from stereo.amp.amp import AmpCallbacks, AmpJob, JobOutcome
from stereo.amp.model import AmpState, Level, ZoneDesired, ZoneId, ZoneState, db_to_level
from stereo.clock import FakeClock
from stereo.config import Config, validate_config
from stereo.serial.amp import SerialAmp
from stereo.serial.fake import FakeDenon, FakeLink, FakeZone

MAIN, ZONE2 = ZoneId.MAIN, ZoneId.ZONE2
LEVEL_CMDS = {MAIN: "MV", ZONE2: "Z2"}


def serial_data(base: Mapping[str, Any] | None = None, **serial: Any) -> dict[str, Any]:
    """When no *base* is given, uses the option1 layout (no surround, both zones on one target,
    common.toml zone defaults).  ``surround_config()`` passes the full all_denon layout."""
    data = copy.deepcopy(dict(base) if base is not None else option1_config_data())
    data["amp"]["driver"] = "serial"
    data["amp"]["serial"] = {"device": "fake", **serial}
    return data


def serial_config(**serial: Any) -> Config:
    return validate_config(serial_data(**serial), "test")


def surround_config(**serial: Any) -> Config:
    """The shipped all_denon config (`[amp.surround]`, outdoor on Zone 2) on the fake amp."""
    return validate_config(serial_data(shipped_config_data("all_denon.toml"), **serial), "test")


def dbl(db: float) -> Level:
    return db_to_level(db)


def on(input: str, db: float, surround: str | None = None) -> ZoneDesired:
    return ZoneDesired(True, input, dbl(db), surround)


def off(input: str, db: float, surround: str | None = None) -> ZoneDesired:
    return ZoneDesired(False, input, dbl(db), surround)


def zones(
    main: tuple[bool, str, float] = (True, "DVD", -50.0),
    zone2: tuple[bool, str, float] = (False, "CD", -50.0),
) -> dict[ZoneId, FakeZone]:
    return {
        MAIN: FakeZone(main[0], main[1], dbl(main[2])),
        ZONE2: FakeZone(zone2[0], zone2[1], dbl(zone2[2])),
    }


class SerialRig:
    def __init__(
        self,
        cfg: Config | None = None,
        *,
        power: bool = False,
        zones: Mapping[ZoneId, FakeZone] | None = None,
        **model: Any,
    ) -> None:
        self.cfg = cfg or serial_config()
        self.clock = FakeClock()
        s = self.cfg.amp.serial
        self.model = FakeDenon(self.clock, settle_s=s.settle_s, power=power, zones=zones, **model)
        self.link = FakeLink(self.model, self.clock)
        self.states: list[AmpState] = []
        self.externals: list[tuple[ZoneId, ZoneState]] = []
        self.jobs: list[tuple[AmpJob, JobOutcome]] = []
        self.connections: list[bool] = []
        self.on_external: Callable[[ZoneId, ZoneState], None] = lambda zone, z: None
        self.on_change: Callable[[AmpState], None] = lambda state: None
        self.on_job_done: Callable[[AmpJob, JobOutcome], None] = lambda job, outcome: None
        """Hooks after the recording, e.g. into a Controller."""
        self.amp = SerialAmp(
            self.cfg,
            self.clock,
            AmpCallbacks(
                on_change=self._change,
                on_external=self._external,
                on_job_done=self._job_done,
                on_connection=self.connections.append,
            ),
            self.link,
        )
        self.task: asyncio.Task[None] | None = None

    def _job_done(self, job: AmpJob, outcome: JobOutcome) -> None:
        self.jobs.append((job, outcome))
        self.on_job_done(job, outcome)

    def _change(self, state: AmpState) -> None:
        self.states.append(state)
        self.on_change(state)

    def _external(self, zone: ZoneId, z: ZoneState) -> None:
        self.externals.append((zone, z))
        self.on_external(zone, z)

    async def start(self) -> SerialRig:
        await self.amp.start()
        self.task = asyncio.create_task(self.amp.run())
        await self.clock.settle()
        return self

    async def stop(self) -> None:
        if self.task is not None:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
        await self.amp.stop()

    async def settle(self, limit_s: float = 120) -> None:
        """Until the amp has nothing to do (after the lines on their way have arrived)."""
        await self.clock.advance(0.2)
        self.check()
        await self.clock.run(self.amp.wait_idle(), limit_s)
        self.check()

    async def advance(self, seconds: float) -> None:
        await self.clock.advance(seconds)
        self.check()

    def check(self) -> None:
        if self.task is not None and self.task.done():
            self.task.result()
            raise AssertionError("the amp task exited")

    def sent(self) -> list[str]:
        return [cmd for _, cmd in self.link.sent]

    def mark(self) -> int:
        return len(self.link.sent)

    def sent_since(self, mark: int) -> list[str]:
        return self.sent()[mark:]

    def sets_since(self, mark: int) -> list[str]:
        """Commands other than queries."""
        return [cmd for cmd in self.sent_since(mark) if not cmd.endswith("?")]

    def reported(self, zone: ZoneId) -> tuple[bool | None, str | None, Level | None]:
        z = self.amp.state.zones[zone]
        return z.on, z.input, z.level.lo if z.level.exact else None
