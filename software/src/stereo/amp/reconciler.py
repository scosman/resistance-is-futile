"""`AmpReconciler`: one task that owns the driver and moves the amp toward the desired state.

The Controller says what each zone should be doing (`set_desired`) and asks for maintenance
(`request`). The loop runs one unit of work at a time (one press or one chunk of presses),
re-reading the desired state between units, so a newer target simply replaces the old one.

Desired-state contract for maintenance: while a repair runs, the zone's desired state is what
the repair restores (input and level); the repair powers the zone on if it has to and, when
`then_off`, off at the end unless the zone is then desired on. With `then_off=False` the job
reports done before the off; a zone desired off is then powered off by the normal path. A
repair is dropped as soon as `set_desired(..., playing=True)` arrives for its zone. Recorded in
controller.md (RepairJob).

Anchors and playback (functional spec: "never jump up", anchors "only while silent"): while a
zone is playing, volume changes don't anchor a partly known range: it is stepped from its top,
so the real level never ends above the target, and the standby repair re-anchors later. Two
cases anchor while playing: Fix (the user's explicit request), always as a drop (a preset only
at or below `lo`, else the floor); and a fully unknown range (state lost), which stepping from
the top would leave near-silent for the session, with the normal anchor rule (a preset at or
below max(lo, min(-40 dB, cap)), else the floor).

Fix also resyncs power: IR is never read back, so a press the amp missed (a ZONE ON, say) leaves
the believed state wrong with nothing that would ever send it again. Before anchoring, Fix
re-sends the discrete power code for each zone's desired state and, for a zone desired on, its
input; both are idempotent on the amp. A resent on waits out the settle window, since the amp
may really be in standby.
"""

import asyncio
import logging
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Literal

from stereo.amp.driver import AmpDriver, ZoneCaps
from stereo.amp.model import Level, ZoneDesired, ZoneId
from stereo.clock import Clock, TimerHandle
from stereo.ir.transport import IrNotConnected, IrSendUnknown

log = logging.getLogger("stereo.amp")

FLOOR_MARGIN_PRESSES = 2
"""Extra down-presses past the believed distance to the floor."""


@dataclass(frozen=True)
class FixJob:
    """HA "Fix stereo volume": for each zone with a desired state, re-send its power code (and,
    if desired on, its input) whatever the believed state, then re-anchor each zone that is on
    and step back."""

    zones: tuple[ZoneId, ...]


@dataclass(frozen=True)
class RepairJob:
    """Standby repair: anchor, back to the desired level and input, then off."""

    zone: ZoneId
    then_off: bool = True
    """False: report done once restored, before the off (the normal path still powers off a
    zone that is desired off)."""


@dataclass(frozen=True)
class NightlyJob:
    """Nightly reset: repair every zone (powering it on first), then POWER_OFF."""

    zones: tuple[ZoneId, ...]


type Job = FixJob | RepairJob | NightlyJob
type JobOutcome = Literal["done", "dropped"]
type _Unit = Callable[[], Awaitable[None]]


@dataclass(eq=False)
class _JobRun:
    job: Job
    open: set[ZoneId]
    power_off: bool = False
    """Nightly: POWER_OFF still to send once every zone part is resolved."""
    dropped: bool = False


@dataclass(eq=False)
class _ZoneTask:
    run: _JobRun
    repair: bool
    """Repair (anchor, restore, maybe off) rather than Fix (resync power and input, anchor)."""
    then_off: bool = False
    anchored: bool = False
    power_synced: bool = False
    """Fix: the power code for the desired state has been re-sent."""
    input_synced: bool = False
    """Fix: the desired input has been re-sent (a zone desired on)."""


@dataclass(frozen=True)
class _Plan:
    unit: _Unit | None = None
    power_on: bool = False
    deadline: float | None = None
    """No unit yet: work is waiting for this time (debounce)."""


_NOTHING = _Plan()


@dataclass(eq=False)
class _FloorAnchor:
    left: int
    """Down-presses still to send."""


@dataclass
class _Zone:
    desired: ZoneDesired | None = None
    playing: bool = False
    level_changed_at: float = -math.inf
    task: _ZoneTask | None = None
    floor_anchor: _FloorAnchor | None = None
    """A floor anchor in progress."""
    caps: ZoneCaps = field(kw_only=True)


class AmpReconciler:
    def __init__(
        self,
        driver: AmpDriver,
        clock: Clock,
        *,
        debounce_s: float,
        on_job_done: Callable[[Job, JobOutcome], None] | None = None,
        retry_s: float = 1.0,
    ) -> None:
        self._driver = driver
        self._clock = clock
        self._chunk = driver.chunk_presses
        self._debounce_s = debounce_s
        self._on_job_done = on_job_done or (lambda job, outcome: None)
        self._retry_s = retry_s
        # No desired state until the Controller sets one: startup sends nothing.
        self._zones = {zone: _Zone(caps=driver.caps(zone)) for zone in ZoneId}
        self._runs: list[_JobRun] = []
        self._resolved: list[tuple[_JobRun, ZoneId, JobOutcome]] = []
        self._last_zone: ZoneId | None = None
        self._wake = asyncio.Event()
        self._idle = asyncio.Event()

    # --- inputs (synchronous; they only record and wake the loop) ----------------------------

    def set_desired(self, zone: ZoneId, d: ZoneDesired, *, playing: bool) -> None:
        z = self._zones[zone]
        if d.input not in z.caps.inputs:
            raise ValueError(f"{zone} has no input {d.input!r}")
        if z.desired is None or z.desired.level != d.level:
            z.level_changed_at = self._clock.monotonic()
        started_playing = playing and not z.playing
        z.desired, z.playing = d, playing
        if playing and z.task is not None and z.task.repair:
            log.info("repair preempted", extra={"zone": zone})
            self._resolved.append((z.task.run, zone, "dropped"))
            z.task = None
        if started_playing and z.task is None:
            # A silent anchor stops when playback starts (only a Fix, or the state-loss anchor
            # started while playing, carries on).
            z.floor_anchor = None
        self._poke()

    def desired(self, zone: ZoneId) -> ZoneDesired | None:
        return self._zones[zone].desired

    def playing(self, zone: ZoneId) -> bool:
        return self._zones[zone].playing

    def request(self, job: Job) -> None:
        match job:
            case FixJob(zones):
                tasks = {zone: (False, False) for zone in zones}
            case RepairJob(zone, then_off):
                tasks = {zone: (True, then_off)}
            case NightlyJob(zones):
                tasks = dict.fromkeys(zones, (True, True))
        for zone, (repair, _) in tasks.items():
            if repair and self._zones[zone].desired is None:
                raise ValueError(f"{zone}: a repair needs a desired state to restore")
        run = _JobRun(job, set(tasks), power_off=isinstance(job, NightlyJob))
        self._runs.append(run)
        for zone, (repair, then_off) in tasks.items():
            if repair and self._zones[zone].playing:
                self._resolved.append((run, zone, "dropped"))  # preempted before it starts
            else:
                self._assign(zone, _ZoneTask(run, repair, then_off))
        log.info("job requested", extra={"job": job})
        self._poke()

    def on_connection(self, connected: bool) -> None:
        self._poke()

    @property
    def idle(self) -> bool:
        """Nothing to do and nothing waiting for a deadline."""
        return self._idle.is_set()

    async def wait_idle(self) -> None:
        await self._idle.wait()

    def _assign(self, zone: ZoneId, task: _ZoneTask) -> None:
        z = self._zones[zone]
        old = z.task
        if old is not None and old.repair and not task.repair:
            # A Fix for a zone under repair: the repair anchors anyway.
            self._resolved.append((task.run, zone, "done"))
            return
        if old is not None:
            self._resolved.append((old.run, zone, "dropped"))
        z.task = task

    def _poke(self) -> None:
        self._idle.clear()
        self._wake.set()

    # --- loop ----------------------------------------------------------------------------

    async def run(self) -> None:
        while True:
            # Plan only once the amp accepts commands: a unit planned before the power-on
            # settle would otherwise run on the desired state from before it.
            await self._driver.wait_ready()
            self._wake.clear()
            self._resolve_jobs()
            zone, plan = self._next_action()
            if plan.unit is None or not self._driver.connected:
                if plan.unit is None and plan.deadline is None and not self._wake.is_set():
                    self._idle.set()
                await self._sleep_until_woken(plan.deadline if self._driver.connected else None)
                continue
            self._last_zone = zone
            try:
                await plan.unit()
            except IrSendUnknown as err:
                log.warning("IR send outcome unknown", extra={"zone": zone, "error": str(err)})
            except IrNotConnected as err:
                log.info("IR transmitter not connected", extra={"error": str(err)})
                await self._sleep_until_woken(self._clock.monotonic() + self._retry_s)
            except Exception:
                # A bug (e.g. SafetyError): fail-stop, but never silently.
                log.exception("reconciler stopped", extra={"zone": zone})
                raise

    async def _sleep_until_woken(self, deadline: float | None) -> None:
        timer: TimerHandle | None = None
        if deadline is not None:
            timer = self._clock.call_at(deadline, self._wake.set)
        try:
            await self._wake.wait()
        finally:
            if timer is not None:
                timer.cancel()

    def _next_action(self) -> tuple[ZoneId | None, _Plan]:
        """One unit of work: a power-on anywhere first (the settle clock starts early), then
        zones in turn, so one zone's long sequence delays the other by at most one unit."""
        plans = {zone: self._zone_plan(zone) for zone in ZoneId}
        for zone, plan in plans.items():
            if plan.power_on:
                return zone, plan
        order = list(ZoneId)
        if self._last_zone is not None:
            i = order.index(self._last_zone) + 1
            order = order[i:] + order[:i]
        for zone in order:
            if plans[zone].unit is not None:
                return zone, plans[zone]
        for run in self._runs:
            if not run.open and run.power_off:
                return None, _Plan(self._power_off_unit(run))
        deadlines = [p.deadline for p in plans.values() if p.deadline is not None]
        return None, _Plan(deadline=min(deadlines, default=None))

    # --- per-zone planning -----------------------------------------------------------------

    def _zone_plan(self, zone: ZoneId) -> _Plan:
        z = self._zones[zone]
        if z.task is not None:
            return self._task_plan(zone, z.task)
        d, state = z.desired, self._driver.state.zones[zone]
        if d is None:
            return _NOTHING
        if not d.on:
            return _Plan(self._power_unit(zone, False)) if state.on is not False else _NOTHING
        if state.on is not True:
            return _Plan(self._power_unit(zone, True), power_on=True)
        if state.input != d.input:
            return _Plan(self._input_unit(zone, d.input))
        unit = self._volume_unit(zone, d.level, playing=z.playing)
        if unit is None:
            return _NOTHING
        deadline = z.level_changed_at + self._debounce_s
        if self._clock.monotonic() < deadline:
            return _Plan(deadline=deadline)
        return _Plan(unit)

    def _task_plan(self, zone: ZoneId, task: _ZoneTask) -> _Plan:
        z = self._zones[zone]
        state = self._driver.state.zones[zone]
        if not task.repair:
            match self._fix_resync(zone, task):
                case "power":
                    assert z.desired is not None
                    on = z.desired.on
                    return _Plan(self._power_unit(zone, on, resync=task), power_on=on)
                case "input":
                    assert z.desired is not None
                    return _Plan(self._resync_input_unit(zone, task, z.desired.input))
            return _Plan(self._anchor_unit(zone, task, playing=z.playing))
        d = z.desired
        assert d is not None  # checked in request(), and desired never goes back to None
        if self._restored(zone, task):
            if task.then_off and not d.on and state.on is not False:
                return _Plan(self._power_unit(zone, False))
            return _NOTHING
        if state.on is not True:
            return _Plan(self._power_unit(zone, True), power_on=True)
        if self._needs_anchor(zone, task):
            return _Plan(self._anchor_unit(zone, task))
        if (unit := self._exact_step_unit(zone, d.level)) is not None:
            return _Plan(unit)
        return _Plan(self._input_unit(zone, d.input))

    def _fix_resync(self, zone: ZoneId, task: _ZoneTask) -> Literal["power", "input"] | None:
        """What Fix still has to re-send before it anchors. A zone without a desired state
        has nothing to resync to."""
        d = self._zones[zone].desired
        if d is None:
            return None
        if not task.power_synced:
            return "power"
        on = self._driver.state.zones[zone].on is True
        if d.on and on and not task.input_synced:
            return "input"
        return None

    def _restored(self, zone: ZoneId, task: _ZoneTask) -> bool:
        """The repair has anchored and the zone is back at its desired level and input."""
        d = self._zones[zone].desired
        assert d is not None
        state = self._driver.state.zones[zone]
        return (
            not self._needs_anchor(zone, task)
            and self._exact_step_unit(zone, d.level) is None
            and state.input == d.input
        )

    def _volume_unit(self, zone: ZoneId, target: Level, *, playing: bool) -> _Unit | None:
        z = self._zones[zone]
        level = self._driver.state.zones[zone].level
        if not playing and (z.floor_anchor is not None or not level.exact):
            return self._anchor_unit(zone)
        if playing and (z.floor_anchor is not None or level == z.caps.unknown_range()):
            # State lost (or the amp power-cycled): stepping down from the top would leave the
            # session near-silent at the floor. The normal anchor (the -40 dB preset, or the floor
            # if none qualifies) is the quickest safe recovery and never lands above
            # max(lo, min(-40 dB, cap)).
            return self._anchor_unit(zone)
        # Exact, or a partly known range while playing: from the top of the range, never
        # louder than the target; the standby repair re-anchors.
        return self._step_unit(zone, self._presses_toward(zone, level.hi, target))

    def _exact_step_unit(self, zone: ZoneId, target: Level) -> _Unit | None:
        level = self._driver.state.zones[zone].level
        return self._step_unit(zone, self._presses_toward(zone, level.lo, target))

    def _presses_toward(self, zone: ZoneId, from_level: Level, target: Level) -> int:
        """Signed presses for the next chunk. Rounded toward quieter, clipped to a chunk and so
        that no up-press could take the top of the believed range above the cap."""
        caps = self._zones[zone].caps
        target = max(caps.floor, min(target, caps.cap))
        presses = max(-self._chunk, min((target - from_level) // caps.step, self._chunk))
        if presses > 0:
            hi = self._driver.state.zones[zone].level.hi
            presses = max(0, min(presses, (caps.cap - hi) // caps.step))
        return presses

    def _needs_anchor(self, zone: ZoneId, task: _ZoneTask) -> bool:
        z = self._zones[zone]
        exact = self._driver.state.zones[zone].level.exact
        return not task.anchored or not exact or z.floor_anchor is not None

    # --- units -----------------------------------------------------------------------------

    def _power_unit(self, zone: ZoneId, on: bool, *, resync: _ZoneTask | None = None) -> _Unit:
        """`resync`: the Fix task re-sending the power code."""

        async def unit() -> None:
            try:
                await self._driver.zone_power(zone, on, resync=resync is not None)
            finally:
                if not on:
                    self._zones[zone].floor_anchor = None
            if resync is not None:
                resync.power_synced = True

        return unit

    def _input_unit(self, zone: ZoneId, name: str) -> _Unit:
        return lambda: self._driver.select_input(zone, name)

    def _resync_input_unit(self, zone: ZoneId, task: _ZoneTask, name: str) -> _Unit:
        async def unit() -> None:
            await self._driver.select_input(zone, name)
            task.input_synced = True

        return unit

    def _step_unit(self, zone: ZoneId, presses: int) -> _Unit | None:
        if presses == 0:
            return None
        return lambda: self._driver.step(zone, presses)

    def _anchor_choice(self, zone: ZoneId, *, playing: bool) -> Level | Literal["floor"]:
        """Silent, preset: the highest preset at or below max(lo, min(-40 dB, cap)), so every
        possible real level either drops to it or is below a quiet level never above the cap.
        Playing (Fix only): a preset only as a drop. No such preset, or the floor method: step
        down past the bottom (always a drop)."""
        z = self._zones[zone]
        caps = z.caps
        if z.floor_anchor is not None:
            return "floor"
        lo = self._driver.state.zones[zone].level.lo
        ceiling = lo if playing else caps.anchor_ceiling(lo)
        candidates = [p for p in caps.presets if p <= ceiling]
        if caps.anchor == "preset" and candidates:
            return max(candidates)
        return "floor"

    def _anchor_unit(
        self, zone: ZoneId, task: _ZoneTask | None = None, *, playing: bool = False
    ) -> _Unit:
        z = self._zones[zone]
        caps = z.caps
        level = self._driver.state.zones[zone].level
        choice = self._anchor_choice(zone, playing=playing)
        if choice != "floor":
            preset = choice

            async def preset_unit() -> None:
                await self._driver.preset(zone, preset)
                self._mark_anchored(zone, task)

            return preset_unit

        anchor = z.floor_anchor or _FloorAnchor(
            math.ceil((level.hi - caps.floor) / caps.step) + FLOOR_MARGIN_PRESSES
        )
        presses = min(self._chunk, anchor.left)

        async def floor_unit() -> None:
            z.floor_anchor = anchor
            try:
                await self._driver.step(zone, -presses)
            except IrSendUnknown:
                if z.floor_anchor is anchor:
                    z.floor_anchor = None  # restart from the widened range
                raise
            anchor.left -= presses
            # Only if still current: a preemption during the send abandons the anchor.
            if z.floor_anchor is anchor and anchor.left == 0:
                z.floor_anchor = None
            self._mark_anchored(zone, task)

        return floor_unit

    def _mark_anchored(self, zone: ZoneId, task: _ZoneTask | None) -> None:
        z = self._zones[zone]
        exact = self._driver.state.zones[zone].level.exact
        if task is not None and exact and z.floor_anchor is None:
            task.anchored = True

    def _power_off_unit(self, run: _JobRun) -> _Unit:
        async def unit() -> None:
            try:
                await self._driver.power_off()
            except IrSendUnknown:
                run.power_off = False  # POWER_OFF only ever turns things off: don't retry
                raise
            run.power_off = False

        return unit

    # --- job bookkeeping (callbacks only from the loop, never from inside an input) --------

    def _resolve_jobs(self) -> None:
        for zone, z in self._zones.items():
            if z.task is not None and self._task_finished(zone, z.task):
                self._resolved.append((z.task.run, zone, "done"))
                z.task = None
        for run, zone, outcome in self._resolved:
            run.open.discard(zone)
            run.dropped |= outcome == "dropped"
        self._resolved.clear()
        anyone_on = any(z.desired is not None and z.desired.on for z in self._zones.values())
        for run in list(self._runs):
            if run.open:
                continue
            if run.power_off and not run.dropped and not anyone_on:
                continue  # POWER_OFF unit still to run
            self._runs.remove(run)
            outcome: JobOutcome = "dropped" if run.dropped else "done"
            log.info("job finished", extra={"job": run.job, "outcome": outcome})
            self._on_job_done(run.job, outcome)

    def _task_finished(self, zone: ZoneId, task: _ZoneTask) -> bool:
        z = self._zones[zone]
        state = self._driver.state.zones[zone]
        if not task.repair:
            if self._fix_resync(zone, task) is not None:
                return False
            # Once resynced, a zone that is off has nothing to anchor.
            return state.on is not True or (task.anchored and z.floor_anchor is None)
        d = z.desired
        assert d is not None
        if not self._restored(zone, task):
            return False
        return state.on is False if task.then_off and not d.on else True
