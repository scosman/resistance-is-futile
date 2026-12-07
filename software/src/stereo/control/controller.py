"""`Controller`: the single owner of policy state.

Consumes one queue of receiver events, HA commands and timer events. Every handler is
synchronous: it updates the state, recomputes what each zone should be doing and tells the
amp (`Amp`), so each event is handled atomically.

Ownership: a zone has at most one owner, an AirPlay target (`"airplay:<key>"`) or the record
player. It is desired on while it has an owner. A zone without one is desired off at the
AirPlay input and its resume level (`last_level`); the amp implementation decides how to get
there (over IR, a standby repair: amp/button.py).

`last_level[zone]` is the zone's level target — there is one volume, not separate modalities.
It follows the owning target's AirPlay volume (through the curve; Option 1 Zone 2 at the
configured offset from main), the HA Volume slider sets main's (whoever owns it, until the
next AirPlay volume event), and AirPlay volume events update it even while the record player
owns main (so the slider tracks the AirPlay level). The HA Outdoor volume slider does the same
for Zone 2 when Zone 2 has a target of its own (`Config.zone2_volume_slider`). A level change
made at the amp on an owned zone is adopted into it (clamped to the curve), without sending
anything.

The record player wins over AirPlay: an AirPlay start while the record player is on keeps both
zones on Phono (Zone 2 subject to the Kitchen Speakers switch). Turning the record player off
returns each zone to its AirPlay target if that target is playing, else releases it (standby).
Sources are always aligned: when both zones are on, they play the same source.

The Kitchen Speakers switch has two mechanisms, by config. With `[amp.surround]` (the kitchen
on main's surround channels) it selects main's surround mode: `kitchen_on` or `kitchen_off`
while main has an owner, and the park mode `kitchen_on` while main is desired off (so the next
power-on needs no mode change); Zone 2 (outdoor) is never touched. Without it (the kitchen on
Zone 2) it gates Zone 2: while it is off, neither AirPlay nor the record player takes Zone 2
(turning it off releases Zone 2 at once). Either way it resets per session of the kitchen
zone's source: the record player switching on or off starts a new session and turns the switch
back on; the AirPlay session end (no playback for `standby_delay_s`) also turns it back on.
Turned off while idle, it holds for an AirPlay start within the standby delay. Not saved: a
restart turns it back on.

Startup sends nothing: every zone is *held* (nothing is pushed for it) until something takes,
releases or resets it. A held zone whose believed state is fully known starts with desired =
believed, so maintenance (Fix) has a level to return to. A zone whose power is unknown at
startup (over serial: the amp hasn't been read yet) gets that treatment, and its standby timer,
once the amp first reports it.
"""

import asyncio
import dataclasses
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from stereo.amp.amp import Amp, AmpJob, FixJob, JobOutcome, NightlyJob
from stereo.amp.model import AmpState, Level, ZoneDesired, ZoneId, ZoneState
from stereo.clock import Clock
from stereo.config import Config
from stereo.control.curve import VolumeCurve, valid_airplay_db
from stereo.control.scheduler import Timers, next_daily
from stereo.control.store import SavedState, StateStore
from stereo.events import Event, HaCommand, ReceiverEvent, TimerEvent
from stereo.outdoor import OutdoorController

log = logging.getLogger("stereo.control")

RECORD = "record"
"""Owner value for the record player (target owners are "airplay:<key>")."""
_AIRPLAY = "airplay:"
_AUTO_OFF = "record_auto_off"
_SESSION_END = "session_end"
_NIGHTLY = "nightly"
_NIGHTLY_REARM_AFTER = timedelta(minutes=1)
"""After a nightly fire, the next is armed from a minute later, so a wall clock that lags the
monotonic one can't make the same 04:00 fire twice."""


@dataclass
class TargetState:
    active: bool = False
    """Between active_start and active_end."""
    paused: bool = False
    airplay_db: float | None = None
    """Latest receiver volume (persisted)."""

    @property
    def playing(self) -> bool:
        return self.active and not self.paused


@dataclass(frozen=True)
class ControllerStatus:
    """What Home Assistant shows."""

    amp: AmpState
    record_on: bool
    kitchen_on: bool
    """The Kitchen Speakers switch."""
    volume_pct: float
    """Main's level target on the Volume slider's scale (0..100, same curve as AirPlay)."""
    zone2_volume_pct: float
    """Zone 2's level target on the Outdoor volume slider's scale (Zone 2's curve)."""
    playing: Mapping[str, bool]
    """Per target key."""


def _standby(zone: ZoneId) -> tuple[str, ZoneId]:
    return ("standby", zone)


class Controller:
    def __init__(
        self,
        cfg: Config,
        amp: Amp,
        clock: Clock,
        *,
        amp_state: AmpState,
        saved: SavedState | None,
        store: StateStore | None = None,
        outdoor: OutdoorController | None = None,
        on_status: Callable[[ControllerStatus], None] | None = None,
    ) -> None:
        self._cfg = cfg
        self._amp_ctl = amp
        self._clock = clock
        self._amp = amp_state
        self._store = store
        self._outdoor = outdoor
        self._on_status = on_status or (lambda status: None)
        self._queue: asyncio.Queue[Event] = asyncio.Queue()
        self._timers = Timers(clock)
        self._curves = {zone: VolumeCurve.for_zone(z) for zone, z in cfg.amp.zones.items()}
        saved_db = saved.airplay_db if saved else {}
        self._targets = {t.key: TargetState(airplay_db=saved_db.get(t.key)) for t in cfg.targets}
        self._owner: dict[ZoneId, str | None] = dict.fromkeys(ZoneId)
        self._last_level = {zone: self._startup_level(zone, saved) for zone in ZoneId}
        self._level_guessed = {
            zone
            for zone in ZoneId
            if not (saved is not None and zone in saved.last_level)
            and not self._amp.zones[zone].level.exact
        }
        """Zones whose level target is the curve's bottom only for want of anything better."""
        self._record_on = saved.record_on if saved else False
        self._record_since = saved.record_since if saved and saved.record_on else None
        self._last_nightly = saved.last_nightly if saved else None
        self._kitchen_on = True
        self._surround = cfg.amp.surround
        """Set: the Kitchen switch selects main's surround mode; None: it gates Zone 2."""
        self._kitchen_zone = ZoneId.MAIN if self._surround else ZoneId.ZONE2
        """The zone whose session resets the Kitchen switch."""
        self._held = set(ZoneId)
        self._unread: set[ZoneId] = set()
        """Zones whose power was unknown at `start()`: started once the amp reports them."""
        self._pushed: dict[ZoneId, tuple[ZoneDesired, bool]] = {}
        self._jobs: list[AmpJob] = []
        self._status: ControllerStatus | None = None
        self._started = False

    def _startup_level(self, zone: ZoneId, saved: SavedState | None) -> Level:
        curve = self._curves[zone]
        if saved is not None and zone in saved.last_level:
            return curve.clamp(saved.last_level[zone])
        believed = self._amp.zones[zone].level
        return curve.clamp(believed.lo) if believed.exact else curve.min_level

    # --- public --------------------------------------------------------------------------

    def post(self, event: Event) -> None:
        self._queue.put_nowait(event)

    async def run(self) -> None:
        self.start()
        while True:
            event = await self._queue.get()
            try:
                self.handle(event)
            except Exception:
                log.exception("controller stopped", extra={"event": event})
                raise

    def start(self) -> None:
        """Startup (controller.md): targets inactive, zones believed on get standby timers,
        the record player continues with its original `since`, nothing is sent."""
        if self._started:
            return
        self._started = True
        if self._record_on:
            self._record_since = self._record_since or self._clock.now()
            for zone in self._cfg.record_player.zones:
                self._owner[zone] = RECORD
            self._arm_auto_off()
        for zone, z in self._amp.zones.items():
            if z.on is None:
                self._unread.add(zone)
            else:
                self._start_zone(zone, z)
        self._arm_nightly(self._clock.now())
        if self._outdoor is not None:
            self._outdoor.start()
        log.info("controller started", extra={"held": ",".join(sorted(self._held))})
        self._changed()

    def _start_zone(self, zone: ZoneId, z: ZoneState) -> None:
        """A held zone, as the amp is first known: desired = believed if fully known, and a
        standby timer if it is on (unless it plays the record player). A level target that
        was only a guess becomes the reported level."""
        if zone in self._level_guessed and z.level.exact:
            self._last_level[zone] = self._curves[zone].clamp(z.level.lo)
        self._level_guessed.discard(zone)
        if z.on is not None and z.input is not None and z.level.exact:
            desired = ZoneDesired(z.on, z.input, z.level.lo)
            self._push(zone, desired, playing=self._owner[zone] == RECORD)
        if z.on is True and self._owner[zone] != RECORD:
            self._arm_standby(zone)

    def handle(self, event: Event) -> None:
        if not self._started:
            raise RuntimeError("Controller.start() first")
        match event:
            case ReceiverEvent():
                self._on_receiver(event)
            case HaCommand():
                self._on_command(event)
            case TimerEvent():
                self._on_timer(event)
        self._sync()
        self._changed()

    def on_amp_state(self, state: AmpState) -> None:
        """The amp's `on_change`."""
        self._amp = state
        if self._started:
            for zone in [zone for zone in self._unread if state.zones[zone].on is not None]:
                self._unread.discard(zone)
                if zone in self._held and zone not in self._pushed:
                    self._start_zone(zone, state.zones[zone])
        self._changed()

    def on_amp_external(self, zone: ZoneId, z: ZoneState) -> None:
        """The amp's `on_external`: a change made at the amp. An exact level on an owned zone
        becomes its level target, clamped to the curve (so the Volume slider follows the knob
        and it is saved); nothing is sent, so a level above the cap stays where the knob put it.
        Power and input changes are not adopted (the amp handles them).

        A held zone (e.g. the record player's after a restart) has had nothing pushed but the
        amp's own state, if anything: only its level changes there, never to the policy's power
        and input, which the amp hasn't been asked for."""
        if not z.level.exact or self._owner[zone] is None:
            return
        level = self._curves[zone].clamp(z.level.lo)
        self._last_level[zone] = level
        if zone in self._held:
            pushed = self._pushed.get(zone)
            if pushed is None:
                self._changed()
                return
            desired, playing = dataclasses.replace(pushed[0], level=level), pushed[1]
        else:
            desired, playing = self._desired(zone)
        self._pushed[zone] = (desired, playing)
        self._amp_ctl.adopt(zone, desired, playing=playing)
        self._changed()

    def on_job_done(self, job: AmpJob, outcome: JobOutcome) -> None:
        """The amp's `on_job_done`."""
        for i, pending in enumerate(self._jobs):
            if pending is job:
                del self._jobs[i]
                break
        if isinstance(job, NightlyJob) and outcome == "done":
            self._last_nightly = self._clock.now().date()
            log.info("nightly reset done")
        self._changed()

    def airplay_db(self, target: str) -> float | None:
        """A target's last receiver volume (its `default_airplay_volume` at the next spawn)."""
        return self._targets[target].airplay_db

    @property
    def status(self) -> ControllerStatus:
        return ControllerStatus(
            amp=self._amp,
            record_on=self._record_on,
            kitchen_on=self._kitchen_on,
            volume_pct=self._curves[ZoneId.MAIN].to_pct(self._last_level[ZoneId.MAIN]),
            zone2_volume_pct=self._curves[ZoneId.ZONE2].to_pct(self._last_level[ZoneId.ZONE2]),
            playing={key: t.playing for key, t in self._targets.items()},
        )

    # --- receiver events ---------------------------------------------------------------

    def _on_receiver(self, e: ReceiverEvent) -> None:
        t = self._targets.get(e.target)
        if t is None:
            log.warning("event for an unknown target", extra={"target": e.target})
            return
        log.debug("receiver event", extra={"target": e.target, "kind": e.kind})
        was_playing = t.playing
        match e.kind:
            case "volume":
                if not valid_airplay_db(e.airplay_db):
                    log.warning("bad volume dropped", extra={"target": e.target})
                    return
                t.airplay_db = e.airplay_db
            case "active_start" | "resume":
                # A resume implies a session even if its active_start was missed (controller.md:
                # either one takes the zones); otherwise the zones would be owned, not playing,
                # and have no standby timer.
                t.active, t.paused = True, False
            case "pause":
                t.paused = True
            case "active_end" | "process_exited":
                t.active, t.paused = False, False
            case "process_started":
                pass
        if self._cfg.target(e.target).kind == "outdoor":
            if self._outdoor is not None:
                self._outdoor.handle(e)
            return
        self._track_session(e, was_playing=was_playing)
        owned = [zone for zone in ZoneId if self._owner[zone] == _AIRPLAY + e.target]
        match e.kind:
            case "active_start" | "resume":
                self._start_playing(e.target)
            case "pause" | "active_end" | "process_exited":
                for zone in owned:
                    self._arm_standby(zone)
            case "volume":
                for zone in owned:
                    self._follow_volume(e.target, zone)
                # One volume: AirPlay level also updates record-player zones that the
                # target normally drives, so the HA slider tracks the AirPlay level.
                if self._record_on:
                    target_zones = set(self._cfg.target(e.target).zones)
                    record_zones = set(self._cfg.record_player.zones)
                    for zone in (target_zones & record_zones) - set(owned):
                        self._follow_volume(e.target, zone)

    def _track_session(self, e: ReceiverEvent, *, was_playing: bool) -> None:
        """The session of the kitchen zone's AirPlay target: a start after the `session_end`
        timer (or with none armed) is a new session, which turns the Kitchen Speakers back on."""
        driver = self._cfg.zone_owner(self._kitchen_zone)
        if driver is None or e.target != driver.key:
            return
        match e.kind:
            case "active_start" | "resume":
                if not was_playing and not self._timers.armed(_SESSION_END):
                    self._kitchen_reset()
                self._timers.cancel(_SESSION_END)
            case "pause" | "active_end" | "process_exited":
                self._arm_session_end()

    def _start_playing(self, key: str) -> None:
        """The record player wins over AirPlay: zones owned by RECORD stay on Phono.
        Zone 2 only while the Kitchen Speakers switch gates it and is on."""
        for zone in self._cfg.target(key).zones:
            if self._owner[zone] == RECORD or self._kitchen_gates(zone):
                continue
            self._take(zone, _AIRPLAY + key)

    def _kitchen_gates(self, zone: ZoneId) -> bool:
        """The Kitchen switch (Zone 2 mechanism) keeps `zone` off."""
        return self._surround is None and zone == ZoneId.ZONE2 and not self._kitchen_on

    def _follow_volume(self, key: str, zone: ZoneId) -> None:
        level = self._airplay_level(key, zone)
        if level is not None:
            self._last_level[zone] = level

    def _record_level(self, zone: ZoneId) -> Level:
        """The desired level for a record-player zone: main uses last_level directly;
        other zones follow main at their target's zone2_offset_db (Option 1 layout),
        or fall back to their own last_level (one target per zone / no offset)."""
        if zone == ZoneId.MAIN:
            return self._last_level[zone]
        driver = self._cfg.zone_owner(zone)
        if driver is not None and driver.zone2_offset_db is not None:
            return self._curves[zone].offset(self._last_level[ZoneId.MAIN], driver.zone2_offset_db)
        return self._last_level[zone]

    def _airplay_level(self, key: str, zone: ZoneId) -> Level | None:
        db = self._targets[key].airplay_db
        if db is None:
            return None
        offset_db = self._cfg.target(key).zone2_offset_db
        if zone == ZoneId.ZONE2 and offset_db is not None:
            main = self._curves[ZoneId.MAIN].from_airplay(db)
            return self._curves[ZoneId.ZONE2].offset(main, offset_db)
        return self._curves[zone].from_airplay(db)

    # --- HA commands ---------------------------------------------------------------------

    def _on_command(self, cmd: HaCommand) -> None:
        log.info("HA command", extra={"kind": cmd.kind, "on": cmd.on, "pct": cmd.pct})
        match cmd.kind:
            case "fix_volume":
                # Every zone with a desired state, on or off: Fix first re-sends its power code
                # (a missed on or off is otherwise never corrected), then anchors the zones that
                # are on and steps back to the desired level.
                zones = tuple(zone for zone in ZoneId if self._amp_ctl.desired(zone) is not None)
                if zones:
                    self._request(FixJob(zones))
            case "record_player":
                if cmd.on:
                    self._record_start()
                else:
                    self._record_off()
            case "volume":
                assert cmd.pct is not None  # checked by HaCommand
                self._last_level[ZoneId.MAIN] = self._curves[ZoneId.MAIN].from_pct(cmd.pct)
                if self._owner[ZoneId.MAIN] is not None:
                    self._held.discard(ZoneId.MAIN)
                # Record-player zones that follow main need unholding too.
                for zone in self._cfg.record_player.zones:
                    if zone != ZoneId.MAIN and self._owner[zone] == RECORD:
                        self._held.discard(zone)
            case "kitchen_speakers":
                assert cmd.on is not None  # checked by HaCommand
                if cmd.on:
                    self._kitchen_start()
                else:
                    self._kitchen_off()
            case "zone2_volume":
                assert cmd.pct is not None  # checked by HaCommand
                if not self._cfg.zone2_volume_slider:
                    log.info("Zone 2 volume slider needs Zone 2's own target; ignored")
                    return
                self._last_level[ZoneId.ZONE2] = self._curves[ZoneId.ZONE2].from_pct(cmd.pct)
                if self._owner[ZoneId.ZONE2] is not None:
                    self._held.discard(ZoneId.ZONE2)

    def _record_start(self) -> None:
        if self._record_on:
            return
        self._record_on, self._record_since = True, self._clock.now()
        self._kitchen_reset()  # new session: kitchen back on
        for zone in self._cfg.record_player.zones:
            if self._kitchen_gates(zone):
                continue
            self._take(zone, RECORD)
        self._arm_auto_off()

    def _record_off(self) -> None:
        """Switch off or auto-off: each record zone goes back to its
        AirPlay target if that is playing, else it is released (standby)."""
        if not self._record_on:
            return
        self._record_on, self._record_since = False, None
        self._timers.cancel(_AUTO_OFF)
        for zone in self._cfg.record_player.zones:
            if self._owner[zone] != RECORD:
                continue
            driver = self._cfg.zone_owner(zone)
            if driver is not None and self._targets[driver.key].playing:
                self._take(zone, _AIRPLAY + driver.key)
            else:
                self._release(zone)
        self._kitchen_reset()  # session ends: kitchen back on (may re-take zone 2)

    def _kitchen_start(self) -> None:
        """Surround mechanism: main's mode changes with its next sync (unheld, so it is pushed
        even after a restart). Zone 2 mechanism: Zone 2 joins the record player if it is on,
        else its AirPlay target's session (paused: with a standby timer, like the zones it
        already has)."""
        self._kitchen_on = True
        if self._surround is not None:
            self._unhold_kitchen_zone()
            return
        zone2 = ZoneId.ZONE2
        if self._owner[zone2] is not None:
            return
        if self._record_on and zone2 in self._cfg.record_player.zones:
            self._take(zone2, RECORD)
            return
        driver = self._cfg.zone_owner(zone2)
        if driver is None:
            return
        t = self._targets[driver.key]
        if t.active:
            self._take(zone2, _AIRPLAY + driver.key)
            if not t.playing:
                self._arm_standby(zone2)

    def _kitchen_off(self) -> None:
        """Surround mechanism: main's mode changes with its next sync. Zone 2 mechanism: Zone 2
        off at once if AirPlay or the record player has it. Idle, it holds for the next start
        within the standby delay."""
        self._kitchen_on = False
        if self._surround is not None:
            self._unhold_kitchen_zone()
        else:
            owner = self._owner[ZoneId.ZONE2]
            if owner is not None and (owner.startswith(_AIRPLAY) or owner == RECORD):
                self._release(ZoneId.ZONE2)
        driver = self._cfg.zone_owner(self._kitchen_zone)
        if driver is not None and not self._targets[driver.key].playing:
            self._arm_session_end()

    def _unhold_kitchen_zone(self) -> None:
        """A held main with an owner (e.g. the record player across a restart) gets the new
        mode pushed; an unowned held main stays held (desired off is decided elsewhere)."""
        if self._owner[ZoneId.MAIN] is not None:
            self._held.discard(ZoneId.MAIN)

    def _kitchen_reset(self) -> None:
        if not self._kitchen_on:
            log.info("new session: kitchen speakers back on")
        self._kitchen_start()

    # --- timers --------------------------------------------------------------------------

    def _on_timer(self, e: TimerEvent) -> None:
        match e.kind:
            case "standby":
                assert e.zone is not None  # checked by TimerEvent
                if self._timers.take(_standby(e.zone)):
                    self._standby_expired(e.zone)
            case "record_auto_off":
                if self._timers.take(_AUTO_OFF):
                    log.info("record player auto-off")
                    self._record_off()
            case "session_end":
                if self._timers.take(_SESSION_END):
                    self._kitchen_reset()
            case "nightly":
                if self._timers.take(_NIGHTLY):
                    self._nightly()
                    self._arm_nightly(self._clock.now() + _NIGHTLY_REARM_AFTER)

    def _arm_standby(self, zone: ZoneId) -> None:
        self._timers.start(
            _standby(zone),
            self._cfg.schedule.standby_delay_s,
            lambda: self.post(TimerEvent("standby", zone)),
            restart=False,  # a second pause doesn't push the deadline out
        )

    def _arm_session_end(self) -> None:
        self._timers.start(
            _SESSION_END,
            self._cfg.schedule.standby_delay_s,
            lambda: self.post(TimerEvent("session_end")),
            restart=False,  # like standby: a second pause doesn't push it out
        )

    def _arm_auto_off(self) -> None:
        assert self._record_since is not None
        deadline = self._record_since + timedelta(hours=self._cfg.record_player.auto_off_h)
        delay = (deadline - self._clock.now()).total_seconds()
        self._timers.start(_AUTO_OFF, delay, lambda: self.post(TimerEvent("record_auto_off")))

    def _arm_nightly(self, after: datetime) -> None:
        at = self._cfg.schedule.nightly_reset
        if at is None:
            return
        now = self._clock.now()
        delay = (next_daily(after, at) - now).total_seconds()
        self._timers.start(_NIGHTLY, delay, lambda: self.post(TimerEvent("nightly")))

    def _standby_expired(self, zone: ZoneId) -> None:
        owner = self._owner[zone]
        if owner == RECORD:
            return
        if owner is not None and self._targets[owner.removeprefix(_AIRPLAY)].playing:
            return
        log.info("standby", extra={"zone": zone})
        self._release(zone)

    def _nightly(self) -> None:
        blocker = self._nightly_blocker()
        if blocker is not None:
            log.info("nightly reset skipped", extra={"reason": blocker})
            return
        log.info("nightly reset")
        self._held.clear()
        self._sync()
        self._request(NightlyJob(tuple(ZoneId)))

    def _nightly_blocker(self) -> str | None:
        if self._last_nightly == self._clock.now().date():
            return "already ran today"
        if self._record_on:
            return "record player on"
        if any(o is not None for o in self._owner.values()) or not self._amp.standby:
            return "a zone is on"
        denon = [t.key for t in self._cfg.targets if t.kind == "denon"]
        if any(self._targets[key].active for key in denon):
            return "a target is active"
        if self._amp_ctl.maintaining:
            return "a repair is running"
        return None

    # --- ownership and desired state ---------------------------------------------------

    def _take(self, zone: ZoneId, owner: str) -> None:
        self._timers.cancel(_standby(zone))
        self._held.discard(zone)
        if self._owner[zone] == owner:
            return
        log.info("zone owner", extra={"zone": zone, "owner": owner})
        self._owner[zone] = owner
        if owner.startswith(_AIRPLAY):
            self._follow_volume(owner.removeprefix(_AIRPLAY), zone)

    def _release(self, zone: ZoneId) -> None:
        """No owner: desired off at its resume level (over IR the amp runs the standby repair
        to it now, unless the zone is known to be off already).

        The resume level is the driving target's AirPlay level when known: with Power On
        Level = Last the next AirPlay start comes on at it, and only steps after the settle
        delay, so a level set by the slider while idle would play at that level for that long
        if AirPlay resumed at a different level."""
        self._timers.cancel(_standby(zone))
        self._owner[zone] = None
        self._held.discard(zone)
        driver = self._cfg.zone_owner(zone)
        if driver is not None:
            self._follow_volume(driver.key, zone)
        self._sync()

    def _desired(self, zone: ZoneId) -> tuple[ZoneDesired, bool]:
        """(desired state, playing)."""
        z = self._cfg.amp.zones[zone]
        owner, level = self._owner[zone], self._last_level[zone]
        surround = self._surround_mode(zone)
        if owner == RECORD:
            level = self._record_level(zone)
            return ZoneDesired(True, self._cfg.record_player.input, level, surround), True
        if owner is not None:
            playing = self._targets[owner.removeprefix(_AIRPLAY)].playing
            return ZoneDesired(True, z.airplay_input, level, surround), playing
        # The resume level: the AirPlay level of the zone's target when known, so the amp is at
        # the AirPlay level when it next wakes (Power On Level = Last). See `_release`.
        driver = self._cfg.zone_owner(zone)
        restore = self._airplay_level(driver.key, zone) if driver is not None else None
        level = level if restore is None else restore
        return ZoneDesired(False, z.airplay_input, level, surround), False

    def _surround_mode(self, zone: ZoneId) -> str | None:
        """Main's mode with `[amp.surround]`: by the Kitchen switch while owned; the park mode
        (`kitchen_on`, D9) while desired off. None: no mode control."""
        if self._surround is None or zone != ZoneId.MAIN:
            return None
        if self._owner[zone] is not None and not self._kitchen_on:
            return self._surround.kitchen_off
        return self._surround.kitchen_on

    def _sync(self) -> None:
        for zone in ZoneId:
            if zone not in self._held:
                desired, playing = self._desired(zone)
                self._push(zone, desired, playing=playing)

    def _push(self, zone: ZoneId, desired: ZoneDesired, *, playing: bool) -> None:
        if self._pushed.get(zone) == (desired, playing):
            return
        self._pushed[zone] = (desired, playing)
        self._amp_ctl.set_desired(zone, desired, playing=playing)

    def _request(self, job: AmpJob) -> None:
        self._jobs.append(job)
        self._amp_ctl.request(job)

    # --- persistence and status --------------------------------------------------------

    def _snapshot(self) -> SavedState:
        volumes = {k: t.airplay_db for k, t in self._targets.items()}
        return SavedState(
            zones=dict(self._amp.zones),
            last_level=dict(self._last_level),
            airplay_db={k: db for k, db in volumes.items() if db is not None},
            record_on=self._record_on,
            record_since=self._record_since,
            last_nightly=self._last_nightly,
        )

    def _changed(self) -> None:
        if self._store is not None:
            self._store.save(self._snapshot())
        status = self.status
        if status != self._status:
            self._status = status
            self._on_status(status)
