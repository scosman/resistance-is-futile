"""Fakes for hardware-free tests: a transport that decodes what it is sent, and a model amp.

`FakeIrTransport` decodes every send back into Denon codes and plays them into `FakeDenonAmp`
at the virtual time each press would be on the air. `FakeDenonAmp` is the test oracle: the
ground truth that the believed state is checked against.
"""

import asyncio
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from stereo.amp.model import Level, ZoneId, db_to_level
from stereo.clock import Clock
from stereo.config import AmpConfig
from stereo.ir.codec import Code, carrier_for, decode_presses
from stereo.ir.codes import CODES, INPUTS, PRESET_CMDS, ZONE_CMDS, Cmd
from stereo.ir.transport import IrNotConnected, IrSendUnknown

DENON_TOP_DB = 18.0
"""Highest level the AVR-888 displays, for both zones."""

_GAP_EPSILON_S = 1e-6  # press times are floats built from µs offsets

type Outcome = Literal["applied", "ignored_settle", "ignored_off", "ignored_preset", "unknown"]
type FailureKind = Literal["not_connected", "unknown"]


class HeldKeyError(AssertionError):
    """Two presses arrived closer than the amp's minimum gap: it would see a held key."""


def _per_zone[T](main: T, zone2: T) -> Callable[[], dict[ZoneId, T]]:
    return lambda: {ZoneId.MAIN: main, ZoneId.ZONE2: zone2}


@dataclass(frozen=True)
class FakeAmpConfig:
    """Defaults follow config/common.toml. Range ends are per zone (main and Zone 2 differ)."""

    settle_s: float = 7.0
    presets_work: bool = True
    """Bench outcome under test: whether the amp honours the volume preset codes."""
    floor_db: Mapping[ZoneId, float] = field(default_factory=_per_zone(-80.5, -70.0))
    """Level after stepping down past the bottom of the range."""
    top_db: Mapping[ZoneId, float] = field(default_factory=_per_zone(DENON_TOP_DB, DENON_TOP_DB))
    step: Mapping[ZoneId, int] = field(default_factory=_per_zone(1, 2))
    """Half-dB per volume press."""
    min_press_gap_ms: int = 150
    """Idle time between presses below which `press` raises `HeldKeyError`."""

    @classmethod
    def from_amp_config(
        cls,
        amp: AmpConfig,
        *,
        presets_work: bool = True,
        min_press_gap_ms: int = 150,
        top_db: float = DENON_TOP_DB,
    ) -> FakeAmpConfig:
        return cls(
            settle_s=amp.settle_s,
            presets_work=presets_work,
            floor_db={zone: cfg.floor_db for zone, cfg in amp.zones.items()},
            top_db=dict.fromkeys(ZoneId, top_db),
            step={zone: cfg.step for zone, cfg in amp.zones.items()},
            min_press_gap_ms=min_press_gap_ms,
        )


@dataclass
class FakeZoneState:
    """What the amp is really doing in one zone. Not `amp.model.ZoneState`: the believed state
    holds a level range, ground truth is one exact level."""

    on: bool = False
    input: str | None = None
    level: Level = -80
    muted: bool = False


@dataclass(frozen=True)
class Received:
    t: float
    code: Code
    outcome: Outcome


@dataclass(frozen=True)
class _Action:
    kind: Literal[
        "power_on",
        "power_off",
        "zone_on",
        "zone_off",
        "vol_up",
        "vol_down",
        "preset",
        "input",
        "mute",
    ]
    zone: ZoneId = ZoneId.MAIN
    level: Level = 0
    input: str = ""


def _build_actions() -> dict[Code, _Action]:
    actions = {
        CODES[Cmd.POWER_ON]: _Action("power_on"),
        CODES[Cmd.POWER_OFF]: _Action("power_off"),
        CODES[Cmd.MUTE_TOGGLE]: _Action("mute"),
    }
    for zone, cmds in ZONE_CMDS.items():
        actions[CODES[cmds.on]] = _Action("zone_on", zone)
        actions[CODES[cmds.off]] = _Action("zone_off", zone)
        actions[CODES[cmds.vol_up]] = _Action("vol_up", zone)
        actions[CODES[cmds.vol_down]] = _Action("vol_down", zone)
        for level, cmd in PRESET_CMDS[zone].items():
            actions[CODES[cmd]] = _Action("preset", zone, level=level)
        for name, code in INPUTS[zone].items():
            actions[code] = _Action("input", zone, input=name)
    return actions


_ACTIONS = _build_actions()


class FakeDenonAmp:
    """Behavioural model of the AVR-888, as far as ir_poc relies on it.

    - Zone ON from standby wakes the amp with only that zone on and starts the settle window;
      every code during the window is ignored. Zone ON while the amp is up has no settle.
    - Turning the last zone off is standby. POWER_ON from standby wakes the main zone (with
      settle); POWER_OFF turns every zone off.
    - Volume steps clamp to [floor, top]; stepping down past the bottom lands on the floor.
    - Presets set the level only if `presets_work`. Inputs set the zone's input. MUTE_TOGGLE
      toggles main zone mute.
    - Codes for a zone that is off are ignored. Unknown codes are recorded and ignored.
    - Two presses closer than `min_press_gap_ms` raise `HeldKeyError`.
    """

    def __init__(self, cfg: FakeAmpConfig, zones: Mapping[ZoneId, FakeZoneState] | None = None):
        self.cfg = cfg
        self.zones: dict[ZoneId, FakeZoneState] = (
            dict(zones) if zones is not None else {zone: FakeZoneState() for zone in ZoneId}
        )
        self.ready_at = float("-inf")
        self.received: list[Received] = []
        self._last_press_end: float | None = None

    @property
    def standby(self) -> bool:
        return not any(zone.on for zone in self.zones.values())

    def press(self, code: Code, t: float, duration: float = 0.0) -> None:
        """A press that starts at `t` and is on the air for `duration` seconds."""
        self._check_gap(t)
        self._last_press_end = t + duration
        self.received.append(Received(t, code, self._apply(code, t)))

    def _check_gap(self, t: float) -> None:
        if self._last_press_end is None:
            return
        gap = t - self._last_press_end
        if gap + _GAP_EPSILON_S < self.cfg.min_press_gap_ms / 1000:
            raise HeldKeyError(
                f"press at {t:.4f} s only {gap * 1000:.1f} ms after the previous one "
                f"(minimum {self.cfg.min_press_gap_ms} ms)"
            )

    def _apply(self, code: Code, t: float) -> Outcome:
        action = _ACTIONS.get(code)
        if action is None:
            return "unknown"
        if t < self.ready_at:
            return "ignored_settle"
        zone = self.zones[action.zone]
        match action.kind:
            case "power_on":
                if self.standby:
                    self._wake(t)
                    zone.on = True
                return "applied"
            case "power_off":
                for each in self.zones.values():
                    each.on = False
                return "applied"
            case "zone_on":
                if self.standby:
                    self._wake(t)
                zone.on = True
                return "applied"
            case "zone_off":
                zone.on = False
                return "applied"
        if not zone.on:
            return "ignored_off"
        match action.kind:
            case "vol_up":
                zone.level = min(zone.level + self.cfg.step[action.zone], self._top(action.zone))
            case "vol_down":
                zone.level = max(zone.level - self.cfg.step[action.zone], self._floor(action.zone))
            case "preset":
                if not self.cfg.presets_work:
                    return "ignored_preset"
                zone.level = action.level
            case "input":
                zone.input = action.input
            case "mute":
                zone.muted = not zone.muted
        return "applied"

    def _wake(self, t: float) -> None:
        self.ready_at = t + self.cfg.settle_s

    def _floor(self, zone: ZoneId) -> Level:
        return db_to_level(self.cfg.floor_db[zone])

    def _top(self, zone: ZoneId) -> Level:
        return db_to_level(self.cfg.top_db[zone])


@dataclass
class SendRecord:
    t: float
    """Virtual time the send started."""
    timings: tuple[int, ...]
    carrier_hz: int
    codes: tuple[Code, ...]
    delivered: int = 0
    """Presses that reached the amp."""
    error: str | None = None


@dataclass(frozen=True)
class _Failure:
    kind: FailureKind
    after_presses: int


class FakeIrTransport:
    """Decodes every send and plays the presses into a `FakeDenonAmp`, taking the air time in
    virtual time (as `non_blocking: false` does on the ESP32). Disconnected until `start()`.

    `fail_next` queues failures for the next sends: `not_connected` sends nothing and raises
    `IrNotConnected`; `unknown` delivers `after_presses` presses, waits out the air time and
    raises `IrSendUnknown`.
    """

    def __init__(
        self,
        amp: FakeDenonAmp,
        clock: Clock,
        *,
        on_connection: Callable[[bool], None] | None = None,
    ) -> None:
        self.amp = amp
        self.sends: list[SendRecord] = []
        self._clock = clock
        self._on_connection = on_connection
        self._connected = False
        self._failures: deque[_Failure] = deque()
        self._lock = asyncio.Lock()

    @property
    def connected(self) -> bool:
        return self._connected

    async def start(self) -> None:
        self.set_connected(True)

    async def stop(self) -> None:
        self.set_connected(False)

    def set_connected(self, connected: bool) -> None:
        if connected == self._connected:
            return
        self._connected = connected
        if self._on_connection is not None:
            self._on_connection(connected)

    def fail_next(self, kind: FailureKind, after_presses: int = 0) -> None:
        self._failures.append(_Failure(kind, after_presses))

    async def send(self, timings: Sequence[int], carrier_hz: int) -> None:
        async with self._lock:
            if not self._connected:
                raise IrNotConnected("fake transport is not connected")
            presses = decode_presses(timings)
            if not presses:
                raise ValueError("send contains no complete press")
            for press in presses:
                if carrier_for(press.code) != carrier_hz:
                    raise ValueError(f"{press.code} sent at {carrier_hz} Hz")
            failure = self._failures.popleft() if self._failures else None
            if failure is not None and failure.kind == "not_connected":
                raise IrNotConnected("injected failure: not connected")

            start = self._clock.monotonic()
            record = SendRecord(start, tuple(timings), carrier_hz, tuple(p.code for p in presses))
            self.sends.append(record)
            delivered = presses if failure is None else presses[: failure.after_presses]
            for press in delivered:
                await self._sleep_until(start + press.end_us / 1e6)
                self.amp.press(
                    press.code, start + press.start_us / 1e6, (press.end_us - press.start_us) / 1e6
                )
                record.delivered += 1
            await self._sleep_until(start + sum(abs(t) for t in timings) / 1e6)
            if failure is not None:
                record.error = "unknown"
                raise IrSendUnknown(f"injected failure after {record.delivered} presses")

    async def _sleep_until(self, when: float) -> None:
        delay = when - self._clock.monotonic()
        if delay > 0:
            await self._clock.sleep(delay)
