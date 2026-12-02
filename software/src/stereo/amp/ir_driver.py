"""`IrAmpDriver`: the AVR-888 over IR, with the believed state updated from confirmed sends."""

import asyncio
import logging
from collections.abc import Callable, Mapping

from stereo.amp.driver import SafetyError, ZoneCaps
from stereo.amp.model import AmpState, Level, LevelRange, ZoneId, ZoneState, db_to_level
from stereo.clock import Clock
from stereo.config import AmpConfig, IrConfig
from stereo.ir.codec import Code, carrier_for, chunk
from stereo.ir.codes import CODES, DENON_TOP_DB, INPUTS, PRESET_CMDS, ZONE_CMDS, Cmd
from stereo.ir.transport import IrSendUnknown, IrTransport

log = logging.getLogger("stereo.amp")

_OUTCOME_UNKNOWN = (IrSendUnknown, asyncio.CancelledError)
"""Sends whose outcome is unknown. A cancelled send (service stop, another task's crash) is
one: the ESP32 may already have the request and plays the whole chunk, so the believed state
must cover it before the state is saved."""


def zone_caps(cfg: AmpConfig) -> dict[ZoneId, ZoneCaps]:
    top = db_to_level(DENON_TOP_DB)
    return {
        zone: ZoneCaps(
            step=z.step,
            floor=z.floor_level,
            top=top,
            cap=z.cap_level,
            presets=z.preset_levels,
            anchor=z.anchor,
            range_presses=z.range_presses,
            inputs=frozenset(INPUTS[zone]),
        )
        for zone, z in cfg.zones.items()
    }


def initial_state(cfg: AmpConfig, saved: Mapping[ZoneId, ZoneState] | None = None) -> AmpState:
    """The believed state to start from: each saved zone that still fits the config (level
    range within [floor, top], an input the zone has), else fully unknown (power, input and
    level), so the first desired state sends the discrete codes. Startup itself sends nothing:
    there is no desired state yet."""
    zones = {}
    for zone, caps in zone_caps(cfg).items():
        z = (saved or {}).get(zone)
        if z is None or not _fits(z, caps):
            z = ZoneState(on=None, input=None, level=caps.unknown_range())
        zones[zone] = z
    return AmpState(zones)


def _fits(z: ZoneState, caps: ZoneCaps) -> bool:
    in_range = caps.floor <= z.level.lo and z.level.hi <= caps.top
    return in_range and (z.input is None or z.input in caps.inputs)


class IrAmpDriver:
    """`IrSendUnknown` (or cancellation mid-send) updates the state to cover every possible
    outcome, then re-raises.
    `IrNotConnected` means nothing was sent: the state is unchanged and the error re-raised, so
    the caller waits for the connection and tries the same unit again."""

    def __init__(
        self,
        transport: IrTransport,
        cfg: AmpConfig,
        ir: IrConfig,
        clock: Clock,
        initial: AmpState,
        on_change: Callable[[AmpState], None],
    ) -> None:
        self._transport = transport
        self._settle_s = cfg.settle_s
        self._gap_ms = ir.press_gap_ms
        self._chunk = ir.chunk_presses
        self._clock = clock
        self._caps = zone_caps(cfg)
        self._state = initial
        self._on_change = on_change

    @property
    def state(self) -> AmpState:
        return self._state

    @property
    def connected(self) -> bool:
        return self._transport.connected

    @property
    def chunk_presses(self) -> int:
        return self._chunk

    def caps(self, zone: ZoneId) -> ZoneCaps:
        return self._caps[zone]

    async def wait_ready(self) -> None:
        delay = self._state.ready_at - self._clock.monotonic()
        if delay > 0:
            await self._clock.sleep(delay)

    async def zone_power(self, zone: ZoneId, on: bool, *, resync: bool = False) -> None:
        cmds = ZONE_CMDS[zone]
        # A resync (Fix) may be repairing a missed on: the amp may really be in standby even
        # with a zone believed on, so it waits out the settle window to be safe.
        waking = on and (self._state.standby or resync)
        try:
            await self._send_cmd(zone, cmds.on if on else cmds.off)
        except _OUTCOME_UNKNOWN:
            self._update(self._woken(waking).with_zone(zone, on=None))
            raise
        self._update(self._woken(waking).with_zone(zone, on=on))

    async def power_off(self) -> None:
        try:
            await self._send_cmd(None, Cmd.POWER_OFF)
        except _OUTCOME_UNKNOWN:
            state = self._state
            for zone, z in state.zones.items():
                if z.on is not False:
                    state = state.with_zone(zone, on=None)
            self._update(state)
            raise
        state = self._state
        for zone in state.zones:
            state = state.with_zone(zone, on=False)
        self._update(state)

    async def select_input(self, zone: ZoneId, name: str) -> None:
        if name not in INPUTS[zone]:
            raise ValueError(f"{zone} has no input {name!r}")
        self._require_on(zone)
        try:
            await self._send(zone, name, INPUTS[zone][name])
        except _OUTCOME_UNKNOWN:
            self._update(self._state.with_zone(zone, input=None))
            raise
        self._update(self._state.with_zone(zone, input=name))

    async def step(self, zone: ZoneId, presses: int) -> None:
        if not 1 <= abs(presses) <= self._chunk:
            raise ValueError(f"presses must be within ±1..{self._chunk}, got {presses}")
        self._require_on(zone)
        caps = self._caps[zone]
        level = self._state.zones[zone].level
        delta = presses * caps.step
        if presses > 0 and level.hi + delta > caps.cap:
            raise SafetyError(
                f"{zone}: {presses} up could reach {level.hi + delta} (cap {caps.cap})"
            )
        cmds = ZONE_CMDS[zone]
        try:
            await self._send_cmd(zone, cmds.vol_up if presses > 0 else cmds.vol_down, abs(presses))
        except _OUTCOME_UNKNOWN:
            self._update_level(zone, level.spread(delta, caps.floor, caps.top))
            raise
        self._update_level(zone, level.shifted(delta, caps.floor, caps.top))

    async def preset(self, zone: ZoneId, level: Level) -> None:
        caps = self._caps[zone]
        if level not in caps.presets:
            raise ValueError(f"{zone}: {level} is not a configured preset {caps.presets}")
        self._require_on(zone)
        believed = self._state.zones[zone].level
        if level > caps.anchor_ceiling(believed.lo):
            raise SafetyError(
                f"{zone}: preset {level} could jump up from {believed.lo} "
                f"(ceiling {caps.anchor_ceiling(believed.lo)})"
            )
        try:
            await self._send_cmd(zone, PRESET_CMDS[zone][level])
        except _OUTCOME_UNKNOWN:
            self._update_level(zone, believed.including(level))
            raise
        self._update_level(zone, LevelRange.at(level))

    async def _send_cmd(self, zone: ZoneId | None, cmd: Cmd, count: int = 1) -> None:
        await self._send(zone, cmd, CODES[cmd], count)

    async def _send(self, zone: ZoneId | None, label: str, code: Code, count: int = 1) -> None:
        await self.wait_ready()
        log.info("IR send", extra={"zone": zone or "all", "cmd": label, "count": count})
        await self._transport.send(chunk(code, count, self._gap_ms), carrier_for(code))

    def _woken(self, waking: bool) -> AmpState:
        """State with the settle window opened, if this send may have woken the amp. Measured
        from when the send returned, which is after the press: the wait errs long."""
        if not waking:
            return self._state
        ready_at = self._clock.monotonic() + self._settle_s
        return AmpState(self._state.zones, ready_at)

    def _require_on(self, zone: ZoneId) -> None:
        # Presses to a zone that is off are ignored by the amp but would move the believed
        # state, so they are a bug in the caller.
        if self._state.zones[zone].on is not True:
            raise RuntimeError(f"{zone} is not known to be on")

    def _update_level(self, zone: ZoneId, level: LevelRange) -> None:
        self._update(self._state.with_zone(zone, level=level))

    def _update(self, state: AmpState) -> None:
        self._state = state
        self._on_change(state)
