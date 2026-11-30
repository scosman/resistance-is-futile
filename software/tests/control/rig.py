"""Controller test rig: the whole policy stack in virtual time.

Controller → ButtonAmp (AmpReconciler → IrAmpDriver → FakeIrTransport → FakeDenonAmp), plus
the state store (real files, fake MQTT mirror) and the outdoor controller (fake plug), all on
one FakeClock. Built on the Phase 3 amp rig, whose checks (real level inside the believed range,
never above the cap, anchors never jump loud) run on every press.
"""

import asyncio
import contextlib
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

from amp.rig import Rig

from stereo.amp.ir_driver import initial_state
from stereo.amp.model import Level, LevelRange, ZoneDesired, ZoneId, ZoneState
from stereo.config import Config
from stereo.control.controller import Controller, ControllerStatus
from stereo.control.store import SavedState, StateStore
from stereo.events import HaCommand, ReceiverEvent, ReceiverEventKind
from stereo.ir.fake import FakeZoneState
from stereo.outdoor import OutdoorController, PlugError


class FakeMirror:
    def __init__(self, retained: str | None = None) -> None:
        self.published: list[str] = []
        self.payload = retained
        self.asked: list[float] = []

    def publish(self, payload: str) -> None:
        self.published.append(payload)

    async def retained(self, timeout_s: float) -> str | None:
        self.asked.append(timeout_s)
        return self.payload


class FakePlug:
    def __init__(self) -> None:
        self.calls: list[tuple[str, bool, float]] = []
        """(entity, on, virtual time) per attempt."""
        self.failures = 0
        """The next this many calls raise PlugError."""
        self.clock_now = lambda: 0.0

    async def switch(self, entity_id: str, on: bool) -> None:
        self.calls.append((entity_id, on, self.clock_now()))
        if self.failures:
            self.failures -= 1
            raise PlugError("injected")

    def states(self) -> list[bool]:
        return [on for _, on, _ in self.calls]


def saved_exact(
    zones: Mapping[ZoneId, FakeZoneState],
    *,
    airplay_db: Mapping[str, float] | None = None,
    record_on: bool = False,
    record_since: datetime | None = None,
    last_level: Mapping[ZoneId, Level] | None = None,
) -> SavedState:
    """Saved state that matches the fake amp exactly."""
    return SavedState(
        zones={zone: ZoneState(z.on, z.input, LevelRange.at(z.level)) for zone, z in zones.items()},
        last_level=last_level or {zone: z.level for zone, z in zones.items()},
        airplay_db=dict(airplay_db or {}),
        record_on=record_on,
        record_since=record_since,
    )


class ControllerRig:
    def __init__(
        self,
        cfg: Config,
        state_dir: Path,
        *,
        zones: Mapping[ZoneId, FakeZoneState],
        saved: SavedState | None,
        presets_work: bool = True,
        mirror: FakeMirror | None = None,
    ) -> None:
        self.cfg = cfg
        self.saved = saved
        self.amp_rig = Rig(
            cfg,
            zones=zones,
            believed=lambda amp: initial_state(cfg.amp, saved.zones if saved else None),
            presets_work=presets_work,
            button=True,
        )
        assert self.amp_rig.button is not None
        self.amp = self.amp_rig.button
        self.clock = self.amp_rig.clock
        self.mirror = mirror or FakeMirror()
        self.store = StateStore(state_dir / "state.json", self.clock, self.mirror)
        self.plug = FakePlug()
        self.plug.clock_now = self.clock.monotonic
        self.outdoor = OutdoorController(
            cfg.targets, self.plug, self.clock, standby_delay_s=cfg.schedule.standby_delay_s
        )
        self.statuses: list[ControllerStatus] = []
        self.controller = Controller(
            cfg,
            self.amp,
            self.clock,
            amp_state=self.amp.state,
            saved=saved,
            store=self.store,
            outdoor=self.outdoor,
            on_status=self.statuses.append,
        )
        self.amp_rig.amp_listener = self.controller.on_amp_state
        self.amp_rig.job_listener = self.controller.on_job_done
        self.pushed: list[tuple[ZoneId, ZoneDesired, bool]] = []
        set_desired = self.amp.set_desired

        def recorded(zone: ZoneId, d: ZoneDesired, *, playing: bool) -> None:
            self.pushed.append((zone, d, playing))
            set_desired(zone, d, playing=playing)

        self.amp.set_desired = recorded  # type: ignore[method-assign]
        self.tasks: list[asyncio.Task[None]] = []

    async def start(self) -> ControllerRig:
        await self.amp_rig.start()
        self.tasks = [
            asyncio.create_task(self.controller.run()),
            asyncio.create_task(self.outdoor.run()),
        ]
        await self.clock.settle()
        return self

    async def stop(self) -> None:
        for task in self.tasks:
            task.cancel()
        for task in self.tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await self.amp_rig.stop()

    # --- driving -------------------------------------------------------------------------

    async def receiver(
        self, target: str, kind: ReceiverEventKind, airplay_db: float | None = None
    ) -> None:
        self.controller.post(ReceiverEvent(target, kind, airplay_db))
        await self.clock.settle()
        self.check()

    async def command(self, cmd: HaCommand) -> None:
        self.controller.post(cmd)
        await self.clock.settle()
        self.check()

    async def settle(self, limit_s: float = 3600) -> None:
        await self.clock.settle()
        await self.amp_rig.settle(limit_s)
        self.check()

    async def advance(self, seconds: float) -> None:
        await self.amp_rig.advance(seconds)
        self.check()

    def check(self) -> None:
        self.amp_rig.check()
        for task in self.tasks:
            if task.done():
                task.result()
                raise AssertionError("a task exited")

    # --- observing -----------------------------------------------------------------------

    def sent(self) -> list[tuple[str, int]]:
        return self.amp_rig.sent()

    def mark(self) -> int:
        """Index into `sent()`: what was sent from now on is `sent_since(mark)`."""
        return len(self.amp_rig.transport.sends)

    def sent_since(self, mark: int, zone: str | None = None) -> list[tuple[str, int]]:
        sent = self.amp_rig.sent()[mark:]
        return [s for s in sent if zone is None or s[0].startswith(zone)]

    def truth(self, zone: ZoneId) -> FakeZoneState:
        return self.amp_rig.amp.zones[zone]

    def believed(self, zone: ZoneId) -> ZoneState:
        return self.amp_rig.believed(zone)

    @property
    def status(self) -> ControllerStatus:
        return self.controller.status
