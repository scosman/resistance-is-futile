"""`SerialAmp`: the AVR-888 over its UART, behind the `Amp` interface.

The state is what the amp reports: every line it sends (a reply or its own event) updates it.
Commands are edge-triggered: a field (zone power, input, level, main's surround mode) is sent
only when the Controller's desired value for it changes, plus the deliberate re-asserts (a
power-on re-asserts input, level and mode; Fix re-asserts input and level of the zones that are
on, and sets the per-mode amp settings). A change made at the amp is reported (`on_external`)
and never undone; a mode changed at the amp is only shown (state), not reported.

Main's surround mode: the amp keeps one per input and recalls it with the input, and an input
change brings no mode line if the two inputs' modes match (protocol rules D, E), so after every
input change and every power-on the mode is read (`MS?`) before it is set. Before main goes
off, its park mode is set (the Controller's desired-off `surround`), so the next power-on needs
no mode change.

One command in flight, at least `min_gap_ms` apart, nothing but `PWON`/`PW?` within `settle_s`
of a `PWON`. A set is confirmed by the amp's matching line; without one, a query decides
whether to resend (old Denons ignore bad commands silently).

The amp answers `PW?` in standby (with `PWSTANDBY`), so the driver can poll it in standby
the same way as when on (a keepalive `PW?`). Silence when the amp should answer (in standby,
after a `PWON`, or while it's on) means it isn't there (mains off, cable off the board): the
state is unknown and "Amp connected" goes off until it answers again.
"""

import asyncio
import dataclasses
import logging
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Literal

from stereo.amp.amp import AmpCallbacks, AmpJob, FixJob, JobOutcome, NightlyJob
from stereo.amp.driver import SafetyError
from stereo.amp.model import (
    AmpState,
    Level,
    LevelRange,
    ZoneDesired,
    ZoneId,
    ZoneState,
    db_to_level,
)
from stereo.clock import Clock, TimerHandle
from stereo.config import Config, SurroundModeConfig
from stereo.serial import protocol
from stereo.serial.link import Link, LinkDown
from stereo.serial.protocol import (
    ChannelLevel,
    Input,
    Message,
    Mute,
    Power,
    Query,
    RoomEq,
    SurroundMode,
    Unknown,
    Volume,
    ZonePower,
)

log = logging.getLogger("stereo.serial")

ABSENT_POLL_S = 5.0
"""`PW?` interval while the amp isn't answering."""
FIX_DROP_AFTER_S = 10.0
"""A Fix is dropped once the amp has been out of reach this long."""
_ALWAYS_ALLOWED = ("PWON", "PW?")
"""The only commands sent within the settle after a `PWON`."""

type _ZoneKind = type[ZonePower] | type[Input] | type[Volume]
type _ModeReason = Literal["switch", "input", "power-on", "park", "fix"]


@dataclass
class _Field[T]:
    want: T | None = None
    """Latest desired value."""
    done: T | None = None
    """Last value acted on: sent (confirmed or given up on), adopted, or found already true."""

    @property
    def pending(self) -> bool:
        return self.want is not None and self.want != self.done


@dataclass
class _ZoneWant:
    on: _Field[bool] = field(default_factory=_Field)
    input: _Field[str] = field(default_factory=_Field)
    level: _Field[Level] = field(default_factory=_Field)
    surround: _Field[str] = field(default_factory=_Field)
    """Main only: the surround mode (None: no mode control)."""
    surround_stale: bool = False
    """The reported mode may be old (an input change, a power-on): read `MS?` first."""
    surround_reason: _ModeReason = "switch"
    """Why the mode is pending, for the log."""
    desired: ZoneDesired | None = None
    wake_off: bool = False
    """Was off before a `PWON` we sent and isn't wanted on: switch it off again if the wake
    brought it back (the chassis restores the zones it had on)."""
    off_edge: bool = False
    """Desired went from on to off and the off isn't resolved yet (then standby may follow)."""


@dataclass(eq=False)
class _Wait:
    matches: Callable[[Message], bool]
    collect: bool = False
    """Gather every match until the timeout rather than stop at the first."""
    event: asyncio.Event = field(default_factory=asyncio.Event)
    replies: list[Message] = field(default_factory=list)
    down: bool = False


@dataclass(frozen=True)
class _Rest:
    """Nothing to do now: sleep until woken, or until `until` (monotonic) if set."""

    until: float | None = None


@dataclass(eq=False)
class _FixRun:
    job: FixJob
    read: bool = False
    settings: bool = False
    """The per-mode amp settings were applied (or skipped)."""


def _of(kind: _ZoneKind, zone: ZoneId) -> Callable[[Message], bool]:
    return lambda m: isinstance(m, kind) and m.zone == zone


def _is_power(m: Message) -> bool:
    return isinstance(m, Power)


def _is_zone2(m: Message) -> bool:
    return getattr(m, "zone", None) == ZoneId.ZONE2


def _is_mode(mode: str) -> Callable[[Message], bool]:
    """The line confirming `mode`: the amp first repeats the old mode (rule G)."""
    return lambda m: isinstance(m, SurroundMode) and protocol.mode_reported(mode, m.name)


def _is_any_mode(m: Message) -> bool:
    return isinstance(m, SurroundMode)


def _is_channel_level(m: Message) -> bool:
    return isinstance(m, ChannelLevel)


def _is_room_eq(m: Message) -> bool:
    return isinstance(m, RoomEq)


_QUERIES: dict[_ZoneKind, Query] = {ZonePower: "ZM", Input: "SI", Volume: "MV"}
_MAIN_READ: tuple[tuple[Query, Callable[[Message], bool]], ...] = (
    ("ZM", _of(ZonePower, ZoneId.MAIN)),
    ("MV", _of(Volume, ZoneId.MAIN)),
    ("SI", _of(Input, ZoneId.MAIN)),
    ("MS", _is_any_mode),
)


class SerialAmp:
    def __init__(self, cfg: Config, clock: Clock, callbacks: AmpCallbacks, link: Link) -> None:
        self._amp_cfg = cfg.amp
        self._s = cfg.amp.serial
        self._clock = clock
        self._callbacks = callbacks
        self._link = link
        top = db_to_level(protocol.TOP_DB)
        self._unknown = {zone: LevelRange(z.floor_level, top) for zone, z in cfg.amp.zones.items()}
        self._state = AmpState({zone: self._unknown_zone(zone) for zone in ZoneId})
        self._amp_power: bool | None = None
        self._want = {zone: _ZoneWant() for zone in ZoneId}
        self._read_pending = False
        self._standby_due = False
        self._fixes: list[_FixRun] = []
        self._nightly: list[NightlyJob] = []
        self._wait: _Wait | None = None
        self._collecting = 0
        """> 0: every line is the amp answering us (a power-on or a full read), not external;
        state changes are reported once, at the end (so a read is seen whole)."""
        self._unreported = False
        self._last_on: dict[ZoneId, bool | None] = dict.fromkeys(ZoneId)
        """Each zone's last reported power, kept while the state is unknown (link down, amp
        not answering)."""
        self._link_up = False
        self._link_fresh = False
        """True after a link up, cleared in `_read_all`: the first command after a link
        up can be lost (a partial line from the plug), so `PW?` is retried once."""
        self._absent = False
        self._unreachable_since: float | None = None
        self._reported_connected = False
        self._ready_at = -math.inf
        self._last_tx = -math.inf
        self._last_rx = -math.inf
        self._last_poll = -math.inf
        self._wake = asyncio.Event()
        self._idle = asyncio.Event()
        self._failure: Exception | None = None
        link.subscribe(self._on_line, self._on_link_state)

    # --- Amp -----------------------------------------------------------------------------

    @property
    def state(self) -> AmpState:
        return self._state

    @property
    def connected(self) -> bool:
        return self._link_up and not self._absent

    @property
    def link(self) -> Link:
        return self._link

    def inputs(self, zone: ZoneId) -> frozenset[str]:
        return frozenset(protocol.INPUTS[zone])

    def desired(self, zone: ZoneId) -> ZoneDesired | None:
        return self._want[zone].desired

    def set_desired(self, zone: ZoneId, d: ZoneDesired, *, playing: bool) -> None:
        self._record(zone, d)
        self._poke()

    def adopt(self, zone: ZoneId, d: ZoneDesired, *, playing: bool) -> None:
        # Deviation from components/serial.md (which marks all three fields done): only the
        # level is the amp's; `d`'s power and input are the Controller's unchanged policy, and
        # marking them done would drop an input still to send after a power-on.
        self._record(zone, d)
        self._want[zone].level.done = d.level
        self._poke()

    def request(self, job: AmpJob) -> None:
        match job:
            case FixJob():
                self._fixes.append(_FixRun(job))
            case NightlyJob():
                self._nightly.append(job)  # nothing to maintain over serial: done next pass
        log.info("job requested", extra={"job": job})
        self._poke()

    @property
    def maintaining(self) -> bool:
        return False

    @property
    def idle(self) -> bool:
        return self._idle.is_set()

    async def wait_idle(self) -> None:
        await self._idle.wait()

    async def start(self) -> None:
        await self._link.start()

    async def stop(self) -> None:
        try:
            await self._link.stop()
        except Exception:
            log.exception("serial link stop failed")

    async def run(self) -> None:
        while True:
            self._raise_failure()
            self._wake.clear()
            try:
                rest = await self._pass()
            except LinkDown:
                continue
            if rest is not None:
                await self._sleep_until_woken(rest.until)

    # --- desired state -------------------------------------------------------------------

    def _record(self, zone: ZoneId, d: ZoneDesired) -> None:
        """`playing` changes nothing over serial (no anchors, no repair)."""
        if d.input not in protocol.INPUTS[zone]:
            raise ValueError(f"{zone} has no input {d.input!r}")
        w = self._want[zone]
        if d.on and w.on.want is not True:
            # A power-on re-asserts power, input, level and mode (each is sent only where the
            # amp differs), so an off and on again that coalesced still wakes the amp. Main can
            # come on with the chassis already on (ZMON alone, no full read): read its mode.
            w.on.done = w.input.done = w.level.done = w.surround.done = None
            w.surround_stale, w.surround_reason = True, "power-on"
        elif d.surround != w.surround.want:
            w.surround_reason = "switch"
        if w.on.want is True and not d.on:
            w.off_edge = True
        elif d.on:
            w.off_edge = w.wake_off = False
        w.on.want, w.input.want, w.level.want = d.on, d.input, d.level
        w.surround.want = d.surround
        w.desired = d

    def _poke(self) -> None:
        self._idle.clear()
        self._wake.set()

    # --- the loop ------------------------------------------------------------------------

    async def _pass(self) -> _Rest | None:
        """One step of work, then None (plan again at once); or `_Rest` if there was nothing
        to do."""
        self._finish_jobs()
        if not self._link_up:
            return _Rest(self._drop_deadline())
        if self._absent:
            await self._absent_poll()
            return None
        if self._read_pending or any(not run.read for run in self._fixes):
            await self._read_all()
            if not self._absent:
                self._reassert_fixes()
            return None
        if self._amp_power is not True and any(
            w.on.want is True and w.on.pending for w in self._want.values()
        ):
            await self._power_on()
            return None
        for zone in self._zone_order():
            if await self._zone_step(zone):
                return None
        for run in self._fixes:
            if run.read and not run.settings:
                await self._apply_settings(run)
                return None
        if self._standby_due:
            self._standby_due = False
            if await self._maybe_standby():
                return None
        keepalive_at = None
        if self._amp_power is not None:  # on or standby
            keepalive_at = self._last_rx + self._s.keepalive_s
            if self._clock.monotonic() >= keepalive_at:
                await self._keepalive()
                return None
        self._finish_jobs()  # the steps above may have finished a Fix
        if not self._fixes:
            self._idle.set()
        return _Rest(keepalive_at)

    async def _sleep_until_woken(self, deadline: float | None) -> None:
        timer: TimerHandle | None = None
        if deadline is not None:
            timer = self._clock.call_at(deadline, self._wake.set)
        try:
            await self._wake.wait()
        finally:
            if timer is not None:
                timer.cancel()

    def _drop_deadline(self) -> float | None:
        """While unreachable: when open Fixes are to be dropped."""
        if not self._fixes or self._unreachable_since is None:
            return None
        return self._unreachable_since + FIX_DROP_AFTER_S

    def _finish_jobs(self) -> None:
        """Job outcomes, only ever from the loop."""
        for job in self._nightly:
            log.info("job finished", extra={"job": job, "outcome": "done"})
            self._callbacks.on_job_done(job, "done")
        self._nightly.clear()
        now = self._clock.monotonic()
        give_up = (
            self._unreachable_since is not None
            and now >= self._unreachable_since + FIX_DROP_AFTER_S
        )
        for run in list(self._fixes):
            outcome: JobOutcome
            if give_up:
                outcome = "dropped"
            elif run.read and run.settings and not any(self._fix_open(z) for z in run.job.zones):
                outcome = "done"
            else:
                continue
            self._fixes.remove(run)
            log.info("job finished", extra={"job": run.job, "outcome": outcome})
            self._callbacks.on_job_done(run.job, outcome)

    def _fix_open(self, zone: ZoneId) -> bool:
        w = self._want[zone]
        return w.on.want is True and (w.input.pending or w.level.pending or w.surround.pending)

    def _reassert_fixes(self) -> None:
        """After a Fix's read: every listed zone that is on and desired on gets its input and
        level set again (where the amp now differs; the one deliberate override)."""
        for run in self._fixes:
            if run.read:
                continue
            run.read = True
            for zone in run.job.zones:
                w = self._want[zone]
                if self._state.zones[zone].on is True and w.on.want is True:
                    w.input.done = w.level.done = None

    def _zone_order(self) -> list[ZoneId]:
        """Zones wanted on before zones going off: a zone-off that leaves no zone on puts the
        chassis in standby (the amp does it by itself), so a zone going on must be first."""
        on_first: list[ZoneId] = []
        rest: list[ZoneId] = []
        for zone in ZoneId:
            if self._want[zone].on.want is True:
                on_first.append(zone)
            else:
                rest.append(zone)
        return on_first + rest

    # --- per zone ------------------------------------------------------------------------

    async def _zone_step(self, zone: ZoneId) -> bool:
        """The zone's next command, if any: on, input, level, mode; for a zone desired off, its
        level (the resume level, only while it's on), its park mode and then off. True if
        something was sent."""
        w = self._want[zone]
        z = self._state.zones[zone]
        if w.wake_off:
            w.wake_off = False
            if z.on is True and w.on.want is None:
                # Held: the Controller has asked nothing, so the field is a scratch one.
                cmd = protocol.encode_zone_power(zone, False)
                await self._set_zone(zone, _Field[bool](), False, cmd, ZonePower)
                self._standby_due = True
                return True
            if z.on is True:
                # Off again the usual way: resume level, park mode, then off.
                w.on.done = w.level.done = w.surround.done = None
        if w.on.want is None:
            return False  # held: the Controller has asked nothing yet
        if w.on.want:
            if w.on.pending:
                if z.on is not True:
                    return await self._set_zone_power(zone, True)
                w.on.done = True
            if z.on is False:
                # Switched off at the amp: it stays off until its next power-on, which sets
                # input, level and mode again; nothing is sent to a zone that is off.
                w.input.done, w.level.done = w.input.want, w.level.want
                w.surround.done = w.surround.want
                return False
            if w.input.pending:
                if z.input != w.input.want:
                    return await self._set_input(zone, w.input.want)
                w.input.done = w.input.want
            if w.level.pending:
                if not self._reports_level(zone, w.level.want):
                    return await self._set_level(zone, w.level.want)
                w.level.done = w.level.want
            return w.surround.pending and await self._surround_step(zone, w.surround_reason)
        w.input.done = w.input.want  # an input for a zone going off is set at its next power-on
        if w.level.pending:
            if z.on is True and not self._reports_level(zone, w.level.want):
                return await self._set_level(zone, w.level.want)
            w.level.done = w.level.want
        if w.surround.pending:
            # The park mode, before the zone goes off (D9); only on the way off: a zone that is
            # off, or was switched on at the amp, gets nothing.
            if z.on is True and w.on.pending:
                if await self._surround_step(zone, "park"):
                    return True
            else:
                w.surround.done = w.surround.want
        if w.on.pending:
            if z.on is not False:
                sent = await self._set_zone_power(zone, False)
                self._standby_due = True
                return sent
            w.on.done = False
            if w.off_edge:
                self._standby_due = True
        w.off_edge = False
        return False

    def _reports_level(self, zone: ZoneId, level: Level | None) -> bool:
        reported = self._state.zones[zone].level
        return reported.exact and reported.lo == level

    async def _surround_step(self, zone: ZoneId, reason: _ModeReason) -> bool:
        """Main's pending mode: read it if stale, set it if the amp reports another, else it is
        done. True if something was sent."""
        assert zone == ZoneId.MAIN, "surround mode is main only"
        w = self._want[zone]
        assert w.surround.want is not None
        if w.surround_stale:
            w.surround_stale = False
            if not await self._query_surround():
                log.info("no reply to a query", extra={"query": "MS"})
            return True
        if not protocol.mode_reported(w.surround.want, self._state.zones[zone].surround):
            await self._set_surround(w.surround, w.surround.want, reason)
            return True
        w.surround.done = w.surround.want
        return False

    async def _set_zone_power(self, zone: ZoneId, on: bool) -> bool:
        cmd = protocol.encode_zone_power(zone, on)
        await self._set_zone(zone, self._want[zone].on, on, cmd, ZonePower)
        return True

    async def _set_input(self, zone: ZoneId, name: str | None) -> bool:
        assert name is not None
        cmd = protocol.encode_input(zone, name)
        w = self._want[zone]
        await self._set_zone(zone, w.input, name, cmd, Input)
        if zone == ZoneId.MAIN and w.surround.want is not None:
            # The input recalls its own mode (rule D); with the same mode there is no line
            # (rule E), so read it.
            w.surround.done = None
            w.surround_stale, w.surround_reason = True, "input"
        return True

    async def _set_level(self, zone: ZoneId, level: Level | None) -> bool:
        assert level is not None
        cap = self._amp_cfg.zones[zone].cap_level
        if level > cap:
            raise SafetyError(f"{zone}: {level / 2} dB is above the cap ({cap / 2} dB)")
        cmd = protocol.encode_level(zone, level)
        await self._set_zone(zone, self._want[zone].level, level, cmd, Volume)
        return True

    async def _set_surround(self, f: _Field[str], mode: str, reason: _ModeReason) -> None:
        log.info("surround mode", extra={"zone": ZoneId.MAIN, "mode": mode, "reason": reason})
        await self._set(
            ZoneId.MAIN,
            f,
            mode,
            protocol.encode_mode(mode),
            _is_mode(mode),
            lambda: protocol.mode_reported(mode, self._state.zones[ZoneId.MAIN].surround),
            self._query_surround,
            timeout_s=self._s.mode_timeout_s,
        )

    async def _query_surround(self) -> bool:
        return bool(await self._command(protocol.encode_query("MS"), _is_any_mode))

    async def _set_zone[T](
        self, zone: ZoneId, f: _Field[T], value: T, cmd: str, kind: _ZoneKind
    ) -> None:
        """`_set` for a zone's power, input or level."""
        await self._set(
            zone,
            f,
            value,
            cmd,
            _of(kind, zone),
            lambda: self._reports(zone, kind, value),
            lambda: self._query(zone, kind),
        )

    async def _set[T](
        self,
        zone: ZoneId,
        f: _Field[T],
        value: T,
        cmd: str,
        matches: Callable[[Message], bool],
        reports: Callable[[], bool],
        query: Callable[[], Awaitable[bool]],
        *,
        timeout_s: float | None = None,
    ) -> None:
        """Send and confirm (`matches`: the confirming line; `query`: ask the amp, True if it
        answered; `reports`: the amp's state now shows `value`). The amp's line is the truth
        even if it differs from what was sent (the knob or the amp's Volume Limit won); the
        field is done with the value sent, so a newer desired value is sent next."""
        for _ in range(1 + self._s.retries):
            if await self._command(cmd, matches, timeout_s=timeout_s):
                f.done = value
                return
            if not await query():
                self._amp_absent(f"no reply to a query after {cmd}")
                return
            if reports():
                f.done = value
                return
        log.warning("set not confirmed", extra={"zone": zone, "cmd": cmd})
        f.done = value

    def _reports(self, zone: ZoneId, kind: _ZoneKind, value: object) -> bool:
        z = self._state.zones[zone]
        if kind is ZonePower:
            return z.on == value
        if kind is Input:
            return z.input == value
        return z.level.exact and z.level.lo == value

    async def _query(self, zone: ZoneId, kind: _ZoneKind) -> bool:
        """The query for `kind` on `zone`; True if the amp answered it."""
        if zone == ZoneId.ZONE2:
            return bool(await self._collect_z2())
        return bool(await self._command(protocol.encode_query(_QUERIES[kind]), _of(kind, zone)))

    async def _collect_z2(self) -> list[Message]:
        """`Z2?` answers with several lines (power, source, level; order undocumented)."""
        return await self._command(
            protocol.encode_query("Z2"),
            _is_zone2,
            timeout_s=self._s.z2_collect_ms / 1000,
            collect=True,
        )

    # --- Fix: the per-mode amp settings ----------------------------------------------------

    async def _apply_settings(self, run: _FixRun) -> None:
        """The channel levels and Room EQ the amp keeps per surround mode (`[amp.surround]`):
        the other mode's, then the desired mode's, so it ends in the desired mode. Main must be
        on (the amp ignores them otherwise) and desired on."""
        try:
            surround = self._amp_cfg.surround
            w = self._want[ZoneId.MAIN]
            want = w.surround.want
            if ZoneId.MAIN not in run.job.zones or surround is None or want is None:
                return
            if self._state.zones[ZoneId.MAIN].on is not True:
                log.info("amp settings need main on")
                return
            if w.on.want is not True:
                return
            other = surround.kitchen_off if want == surround.kitchen_on else surround.kitchen_on
            for mode in (other, want):
                if not await self._apply_mode_settings(mode, surround.modes.get(mode)):
                    return  # the amp stopped answering
            reported = self._state.zones[ZoneId.MAIN].surround
            w.surround.done = want if protocol.mode_reported(want, reported) else None
        finally:
            run.settings = True

    async def _apply_mode_settings(self, mode: str, cfg: SurroundModeConfig | None) -> bool:
        """`mode`, then its configured settings where the amp differs. False if the amp
        stopped answering."""
        if not protocol.mode_reported(mode, self._state.zones[ZoneId.MAIN].surround):
            await self._set_surround(_Field[str](), mode, "fix")
            if self._absent:
                return False
            if not protocol.mode_reported(mode, self._state.zones[ZoneId.MAIN].surround):
                # Not in that mode ("set not confirmed"): its settings would land on another.
                return True
        sent: list[str] = []
        if cfg is not None and cfg.levels:
            reported = await self._read_channel_levels()
            for channel, level in cfg.levels.items():
                if channel in reported and reported[channel] == level:
                    continue
                cmd = protocol.encode_channel_level(channel, level)
                sent.append(cmd)
                echo = await self._command(
                    cmd, lambda m, ch=channel: isinstance(m, ChannelLevel) and m.channel == ch
                )
                if not echo and (await self._read_channel_levels()).get(channel) != level:
                    log.warning("channel level not confirmed", extra={"mode": mode, "cmd": cmd})
        if cfg is not None and cfg.room_eq is not None:
            replies = await self._command(protocol.ROOM_EQ_QUERY, _is_room_eq)
            if not (replies and isinstance(replies[0], RoomEq) and replies[0].value == cfg.room_eq):
                cmd = protocol.encode_room_eq(cfg.room_eq)
                sent.append(cmd)
                if not await self._command(cmd, _is_room_eq):
                    log.warning("room eq not confirmed", extra={"mode": mode, "cmd": cmd})
        log.info("amp settings", extra={"mode": mode, "sent": sent})
        return True

    async def _read_channel_levels(self) -> dict[str, Level | None]:
        """`CV?`: every channel's level in the current mode (several lines)."""
        replies = await self._command(
            protocol.encode_query("CV"),
            _is_channel_level,
            timeout_s=self._s.cv_collect_ms / 1000,
            collect=True,
        )
        return {m.channel: m.level for m in replies if isinstance(m, ChannelLevel)}

    # --- standby and power ---------------------------------------------------------------

    async def _maybe_standby(self) -> bool:
        """After a zone went off for the Controller: the chassis to standby once no zone is on
        or wanted on (a zone off alone leaves the chassis on)."""
        if self._amp_power is not True:
            return False
        if any(w.on.want is True for w in self._want.values()):
            return False
        if any(z.on is not False for z in self._state.zones.values()):
            return False  # a zone switched on at the amp (or held) is left alone
        log.info("sending PWSTANDBY")
        if not await self._command(protocol.encode_power(False), _is_power):
            # The echo may be lost as the amp enters standby; treat it as done.
            self._apply_power(False)
        return True

    async def _power_on(self) -> None:
        """`PWON`, hold for the settle, then read everything. The chassis brings back the
        zones it had on: a zone last known off that nothing wants on (desired off, or held) is
        switched off again, so the wake restores only what it was asked for. A zone last known
        on (e.g. switched on at the amp) is left alone."""
        for zone, w in self._want.items():
            w.wake_off = w.on.want is not True and self._last_on[zone] is False
        self._begin_collect()
        try:
            log.info("sending PWON")
            await self._command(protocol.encode_power(True), _is_power)
            sent_at = self._last_tx
            self._ready_at = sent_at + self._s.settle_s
            self._set_state(dataclasses.replace(self._state, ready_at=self._ready_at))
            log.info("settle", extra={"seconds": self._s.settle_s})
            await self._sleep_until(self._ready_at)
            if self._last_rx < sent_at and not await self._command(None, lambda m: True):
                self._amp_absent("no reply to PWON")
                return
        finally:
            self._end_collect()
        await self._read_all()

    async def _read_all(self) -> None:
        """The full state: `PW?`, then (if on) `ZM?`, `MV?`, `SI?`, `MS?` and `Z2?`."""
        self._read_pending = False
        await self._sleep_until(self._ready_at)
        fresh = self._link_fresh
        self._link_fresh = False
        self._begin_collect()
        try:
            got_pw = bool(await self._command(protocol.encode_query("PW"), _is_power))
            if not got_pw and fresh:
                # After a link up the first command can be lost (a partial line
                # the plug may leave in the amp's buffer); retry once.
                got_pw = bool(await self._command(protocol.encode_query("PW"), _is_power))
            if not got_pw:
                # The amp answers PW? in standby (PWSTANDBY), so no reply means
                # it isn't there (mains off, cable issue).
                self._amp_absent("no reply to PW?")
                return
            if not self._amp_power:
                self._standby_unknown()
                return
            for what, matches in _MAIN_READ:
                if not await self._command(protocol.encode_query(what), matches):
                    log.info("no reply to a query", extra={"query": what})
            if not await self._collect_z2():
                log.info("no reply to a query", extra={"query": "Z2"})
        finally:
            self._end_collect()
        log.info("amp state read", extra={"state": describe(self._state)})

    def _standby_unknown(self) -> None:
        """Standby, as a full read found it: zones off, inputs and levels not reported."""
        self._amp_power = False
        self._set_state(
            AmpState(
                {zone: ZoneState(False, None, self._unknown[zone]) for zone in ZoneId},
                ready_at=self._state.ready_at,
            )
        )

    async def _keepalive(self) -> None:
        if not await self._command(protocol.encode_query("PW"), _is_power):
            self._amp_absent("no reply to the keepalive")

    # --- the amp not answering -----------------------------------------------------------

    def _amp_absent(self, reason: str) -> None:
        if not self._link_up:
            return  # the port is gone: that's the link's state, not the amp's
        if not self._absent:
            log.warning("amp not answering", extra={"reason": reason})
        self._absent = True
        self._idle.clear()
        if self._unreachable_since is None:
            self._unreachable_since = self._clock.monotonic()
        for zone, w in self._want.items():
            if w.on.want is True and self._last_on[zone] is True:
                # After a mains cut the amp comes back in standby: the zone's power is
                # asked again, so the absent poll is a wake (`PWON`, which the amp only
                # echoes if it never went away). Its input and level aren't: the amp keeps
                # them, and re-sending them would undo a change made at the amp.
                w.on.done = None
        self._amp_power = None
        self._set_state(self._unknown_state())
        self._update_connection()

    async def _absent_poll(self) -> None:
        """Every 5 s: a wake if a zone wants on (the amp may be in standby after a mains
        cut), else `PW?`. Any line ends this (`_on_line`)."""
        await self._sleep_until(self._last_poll + ABSENT_POLL_S)
        self._last_poll = self._clock.monotonic()
        if any(w.on.want is True and w.on.pending for w in self._want.values()):
            await self._power_on()
        else:
            await self._command(protocol.encode_query("PW"), _is_power)

    # --- sending -------------------------------------------------------------------------

    async def _command(
        self,
        cmd: str | None,
        matches: Callable[[Message], bool],
        *,
        timeout_s: float | None = None,
        collect: bool = False,
    ) -> list[Message]:
        """Send `cmd` (None: just listen) and wait for the matching line(s): the first one, or
        with `collect` all within the timeout. LinkDown if the port goes."""
        if cmd is not None:
            await self._pace(cmd)
        if not self._link_up:
            raise LinkDown("port closed")
        # The wait opens only now: a line that came in during the pacing is not the reply.
        wait = _Wait(matches, collect)
        self._wait = wait
        timer: TimerHandle | None = None
        try:
            if cmd is not None:
                await self._write(cmd)
            timeout = self._s.reply_timeout_s if timeout_s is None else timeout_s
            timer = self._clock.call_later(timeout, wait.event.set)
            await wait.event.wait()
        finally:
            if timer is not None:
                timer.cancel()
            self._wait = None
        if wait.down:
            raise LinkDown("port closed while waiting for the amp")
        return wait.replies

    async def _pace(self, cmd: str) -> None:
        """The settle after a `PWON` (for all but `PWON`/`PW?`), then the gap between sends."""
        if cmd not in _ALWAYS_ALLOWED:
            await self._sleep_until(self._ready_at)
        await self._sleep_until(self._last_tx + self._s.min_gap_ms / 1000)

    async def _write(self, cmd: str) -> None:
        await self._link.send(cmd)
        self._last_tx = self._clock.monotonic()
        log.debug("tx", extra={"line": cmd})

    async def _sleep_until(self, when: float) -> None:
        delay = when - self._clock.monotonic()
        if delay > 0:
            await self._clock.sleep(delay)

    # --- receiving -----------------------------------------------------------------------

    def _on_line(self, raw: str) -> None:
        try:
            self._handle_line(raw)
        except Exception as e:  # a bug: fail-stop from the loop, not inside the link
            self._failure = e
            self._wake.set()

    def _raise_failure(self) -> None:
        if self._failure is not None:
            raise self._failure

    def _handle_line(self, raw: str) -> None:
        now = self._clock.monotonic()
        self._last_rx = now
        msg = protocol.parse(raw)
        log.debug("rx", extra={"line": raw})
        if self._absent:
            log.info("amp answering again")
            self._absent = False
            self._unreachable_since = None
            self._read_pending = True
            self._update_connection()
            self._poke()
        wait = self._wait
        answer = wait is not None and wait.matches(msg)
        ours = answer or self._collecting > 0
        if isinstance(msg, Power) and msg.on and not ours and self._amp_power is not True:
            # Switched on at the amp: it settles, then gets a full read.
            log.info("amp switched on at the amp")
            self._ready_at = now + self._s.settle_s
            self._set_state(dataclasses.replace(self._state, ready_at=self._ready_at))
            self._read_pending = True
            self._poke()
        changed = self._apply(msg)
        if wait is not None and answer:
            wait.replies.append(msg)
            if not wait.collect:
                wait.event.set()
        if changed is not None and not ours:
            log.info("changed at the amp", extra={"zone": changed, "line": raw})
            self._callbacks.on_external(changed, self._state.zones[changed])

    def _apply(self, msg: Message) -> ZoneId | None:
        """Update the state; the zone whose power, input or level changed, if any."""
        match msg:
            case Power(on):
                self._apply_power(on)
                return None
            case ZonePower(zone, on):
                if on:
                    self._amp_power = True
                return self._update_zone(zone, on=on)
            case Volume(zone, level):
                at = self._unknown[zone].lo if level is None else level  # "---": the floor
                return self._update_zone(zone, level=LevelRange.at(at))
            case Input(zone, name):
                return self._update_zone(zone, input=name)
            case Mute(zone, on):
                log.debug("mute", extra={"zone": zone, "on": on})
            case SurroundMode(name):
                # Shown, never reported as a change at the amp: a mode changed there is not
                # adopted (D8), and the service sets its own at its next edge.
                self._update_zone(ZoneId.MAIN, surround=name)
            case ChannelLevel(channel, level):
                # After every mode change (rules B, C); only Fix reads them (its own wait).
                log.debug("channel level", extra={"channel": channel, "level": level})
            case RoomEq(value):
                log.debug("room eq", extra={"value": value})
            case Unknown(raw):
                log.debug("ignored line", extra={"line": raw})
        return None

    def _apply_power(self, on: bool) -> None:
        self._amp_power = on
        if not on:
            zones = {
                zone: dataclasses.replace(z, on=False) for zone, z in self._state.zones.items()
            }
            self._set_state(dataclasses.replace(self._state, zones=zones))

    def _update_zone(self, zone: ZoneId, **changes: object) -> ZoneId | None:
        before = self._state.zones[zone]
        self._set_state(self._state.with_zone(zone, **changes))
        return zone if self._state.zones[zone] != before else None

    # --- state and connection ------------------------------------------------------------

    def _unknown_zone(self, zone: ZoneId) -> ZoneState:
        return ZoneState(None, None, self._unknown[zone])

    def _unknown_state(self) -> AmpState:
        zones = {zone: self._unknown_zone(zone) for zone in ZoneId}
        return AmpState(zones, ready_at=self._state.ready_at)

    def _set_state(self, state: AmpState) -> None:
        if state != self._state:
            self._state = state
            for zone, z in state.zones.items():
                if z.on is not None:
                    self._last_on[zone] = z.on
            if self._collecting:
                self._unreported = True
            else:
                self._callbacks.on_change(state)

    def _begin_collect(self) -> None:
        self._collecting += 1

    def _end_collect(self) -> None:
        self._collecting -= 1
        if not self._collecting and self._unreported:
            self._unreported = False
            self._callbacks.on_change(self._state)

    def _on_link_state(self, up: bool) -> None:
        self._link_up = up
        self._absent = False
        if up:
            log.info("serial link up")
            self._unreachable_since = None
            self._link_fresh = True
            self._read_pending = True
        else:
            log.info("serial link down")
            self._unreachable_since = self._clock.monotonic()
            self._amp_power = None
            self._set_state(self._unknown_state())
            if self._wait is not None:
                self._wait.down = True
                self._wait.event.set()
        self._update_connection()
        self._poke()

    def _update_connection(self) -> None:
        if self.connected != self._reported_connected:
            self._reported_connected = self.connected
            log.info("amp connection", extra={"connected": self.connected})
            self._callbacks.on_connection(self.connected)


def describe(state: AmpState) -> str:
    """One line, e.g. `main=on,dvd,-40.0dB,5CH STEREO zone2=off,?,?` (the mode when known)."""

    def zone(z: ZoneState) -> str:
        power = {True: "on", False: "off", None: "?"}[z.on]
        level = f"{z.level.lo / 2:.1f}dB" if z.level.exact else "?"
        mode = "" if z.surround is None else f",{z.surround}"
        return f"{power},{z.input or '?'},{level}{mode}"

    return " ".join(f"{name}={zone(z)}" for name, z in state.zones.items())
