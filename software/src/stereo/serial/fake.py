"""`FakeDenon`: a model AVR-888 on the serial protocol, with an in-process link and a pty.

The model answers queries, applies and echoes sets, wakes from standby on `PWON` with a burst
of lines and then answers queries but ignores sets for the settle time, and answers `PW?` in
standby with `PWSTANDBY` (measured live with the R118 strap). Main's surround mode follows the
protocol's rules (v5.4.0 p.4): a mode per input, recalled with the input (D, E); a mode change
sends the old mode, the new one (G), then every channel level (B, C); setting the current mode
again sends only the mode (F). Channel levels and Room EQ are kept per mode. All of this needs
main on: with main off (e.g. the chassis on for Zone 2 alone) mode, level and Room EQ sets are
ignored and an input change sends no mode lines. Not measured on the real amp; `SerialAmp`
doesn't depend on it (it reads `MS?` after every input change and power-on).

`FakeLink` delivers its lines through the clock (virtual time in tests); `serve_pty` puts it on
the far end of a real pty so `DenonLink` can open it.
"""

import asyncio
import errno
import math
import os
import tty
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from stereo.amp.model import Level, ZoneId
from stereo.clock import Clock, TimerHandle
from stereo.serial import protocol
from stereo.serial.link import LineHandler, LinkDown, StateHandler
from stereo.serial.protocol import ChannelLevel, Input, RoomEq, SurroundMode, Volume, ZonePower

MAIN, ZONE2 = ZoneId.MAIN, ZoneId.ZONE2
WAKE_BURST = ("MUOFF", "PSFRONT A")
"""After `PWON` and the zone lines (as a real AVR-2308 did; `PSFRONT A` is undocumented)."""
DEFAULT_MODE = "STEREO"
DEFAULT_ROOM_EQ = "AUDYSSEY"
_FRONT_ONLY = ("FL", "FR", "SW")
_MODE_CHANNELS = {"STEREO": _FRONT_ONLY, "DIRECT": _FRONT_ONLY, "PURE DIRECT": _FRONT_ONLY}
"""Channels a mode plays (the rest report 0 dB, rule C); a mode not listed plays them all."""
_BURST_CHANNELS = ("FL", "FR", "C", "SW", "SL", "SR")
"""Every channel line of a CV burst, plus SBL/SBR when the SB amps aren't on Zone 2."""


@dataclass
class FakeZone:
    on: bool
    """The zone's own switch, kept across standby (`PWON` brings back the zones that were on)."""
    input: str
    """Protocol code, e.g. "CD"."""
    level: Level
    modes: dict[str, str] = field(default_factory=dict)
    """Main only: input code -> the mode last set on it (`DEFAULT_MODE` if none)."""
    sb_zone2: bool = True
    """Main only: the SB amps are on Zone 2 (Amp Assign), so 7CH STEREO reports as 5CH."""
    levels: dict[str, dict[str, Level | None]] = field(default_factory=dict)
    """Main only: reported mode -> channel -> level (0 dB if none)."""
    room_eq: dict[str, str] = field(default_factory=dict)
    """Main only: reported mode -> Room EQ (`DEFAULT_ROOM_EQ` if none)."""


def default_zones() -> dict[ZoneId, FakeZone]:
    return {MAIN: FakeZone(True, "DVD", -100), ZONE2: FakeZone(False, "CD", -100)}


class FakeDenon:
    def __init__(
        self,
        clock: Clock,
        *,
        settle_s: float = 4.0,
        echo_sets: bool = True,
        standby_silent: bool = False,
        auto_standby: bool = True,
        ignore: Callable[[str], bool] = lambda cmd: False,
        power: bool = False,
        zones: Mapping[ZoneId, FakeZone] | None = None,
        limit: Mapping[ZoneId, Level] | None = None,
    ) -> None:
        """`ignore(cmd)`: commands dropped without a reply (an old Denon ignores what it doesn't
        take). `limit`: the amp's Volume Limit per zone; sets above it land on it.
        `auto_standby`: the chassis goes to standby by itself when the last zone is switched
        off (the real AVR-888's behaviour); False disables it (for tests that send their own
        `PWSTANDBY`)."""
        self._clock = clock
        self.settle_s = settle_s
        self.echo_sets = echo_sets
        self.standby_silent = standby_silent
        self.auto_standby = auto_standby
        self.ignore = ignore
        self.power = power
        self.mains_on = True
        self.zones = dict(zones) if zones is not None else default_zones()
        self.limit = dict(limit or {})
        self.received: list[str] = []
        """Every command heard, in order (also those ignored)."""
        self._awake_at = -math.inf
        self._listeners: list[Callable[[str], None]] = []

    def listen(self, emit: Callable[[str], None]) -> None:
        """`emit(line)` for each line the amp sends on its own (knob, remote, front panel)."""
        self._listeners.append(emit)

    def on(self, zone: ZoneId) -> bool:
        """The zone is playing: chassis on and the zone switched on."""
        return self.power and self.zones[zone].on

    @property
    def mode(self) -> str:
        """Main's mode as set (e.g. "7CH STEREO"), for its current input."""
        main = self.zones[MAIN]
        return main.modes.get(main.input, DEFAULT_MODE)

    @property
    def reported_mode(self) -> str:
        """Main's mode as the amp reports it (e.g. "5CH STEREO")."""
        if self.mode == "7CH STEREO" and self.zones[MAIN].sb_zone2:
            return "5CH STEREO"
        return self.mode

    def channel_level(self, channel: str) -> Level | None:
        """`channel`'s level as reported in main's current mode (0 dB if the mode doesn't use
        it, rule C)."""
        if channel not in self._channels():
            return 0
        return self.zones[MAIN].levels.get(self.reported_mode, {}).get(channel, 0)

    @property
    def current_room_eq(self) -> str:
        return self.zones[MAIN].room_eq.get(self.reported_mode, DEFAULT_ROOM_EQ)

    # --- the wire ------------------------------------------------------------------------

    def feed(self, cmd: str) -> list[str]:
        """One command in; the lines it sends back, in order."""
        self.received.append(cmd)
        if not self.mains_on or self.ignore(cmd):
            return []
        if not self.power:
            if cmd == "PWON":
                return self._wake()
            if not self.standby_silent and cmd == "PW?":
                return ["PWSTANDBY"]
            return []
        if self._clock.monotonic() < self._awake_at:
            # Settling after PWON: queries are answered but sets are ignored (the
            # real amp answers queries from ~0.2 s after PWON but ignores sets until
            # ~6.1 s).
            if cmd.endswith("?"):
                return self._command(cmd)
            return []
        return self._command(cmd)

    def _command(self, cmd: str) -> list[str]:
        match cmd:
            case "PW?" | "PWON":
                return ["PWON"]
            case "PWSTANDBY":
                self.power = False
                return ["PWSTANDBY"]
            case "ZM?":
                return [self._zone_power_line(MAIN)]
            case "MV?":
                return [self._level_line(MAIN)]
            case "SI?":
                return [f"SI{self.zones[MAIN].input}"]
            case "MU?":
                return ["MUOFF"]
            case "Z2?":
                z = self.zones[ZONE2]
                return [self._zone_power_line(ZONE2), f"Z2{z.input}", self._level_line(ZONE2)]
            case "MS?":
                return [f"MS{self.reported_mode}"]
            case "CV?":
                return self._cv_burst()
            case protocol.ROOM_EQ_QUERY:
                return [f"PSROOM EQ:{self.current_room_eq}"]
        match protocol.parse(cmd):
            case ZonePower(zone, on) if cmd in ("ZMON", "ZMOFF", "Z2ON", "Z2OFF"):
                self.zones[zone].on = on
                lines = self._echo(self._zone_power_line(zone))
                if not on and self.auto_standby and not any(z.on for z in self.zones.values()):
                    self.power = False
                    lines.append("PWSTANDBY")
                return lines
            case Volume(zone, level) if level is not None:
                self.zones[zone].level = min(level, self.limit.get(zone, level))
                return self._echo(self._level_line(zone))
            case Input(zone, name) if name is not None:
                before = self.reported_mode
                self.zones[zone].input = protocol.INPUTS[zone][name]
                return [*self._echo(cmd), *self._recalled_mode(zone, before)]
            case _ if not self.on(MAIN):
                return []  # main's mode, channel levels and Room EQ need main on
            case SurroundMode(name) if name in protocol.SETTABLE_MODES:
                return self._change_mode(name)
            case ChannelLevel(channel, level) if channel in self._channels():
                return self._set_channel_level(channel, level)
            case RoomEq(value) if value in protocol.ROOM_EQ:
                self.zones[MAIN].room_eq[self.reported_mode] = value
                return self._echo(cmd)
        return []

    def _echo(self, line: str) -> list[str]:
        return [line] if self.echo_sets else []

    def _burst_channels(self) -> tuple[str, ...]:
        return (*_BURST_CHANNELS, *(() if self.zones[MAIN].sb_zone2 else ("SBL", "SBR")))

    def _channels(self) -> tuple[str, ...]:
        """The channels the current mode plays."""
        return _MODE_CHANNELS.get(self.mode, self._burst_channels())

    def _cv_burst(self) -> list[str]:
        """Every channel's level in the current mode (rules B, C)."""
        return [_cv_line(ch, self.channel_level(ch)) for ch in self._burst_channels()]

    def _change_mode(self, name: str) -> list[str]:
        """Main's mode set to `name` (on its current input): the lines the amp sends."""
        before = self.reported_mode
        if name == self.mode:
            return [f"MS{before}"]  # rule F
        main = self.zones[MAIN]
        main.modes[main.input] = name
        return [f"MS{before}", f"MS{self.reported_mode}", *self._cv_burst()]  # rules G, B

    def _recalled_mode(self, zone: ZoneId, before: str) -> list[str]:
        """After an input change on main, while it is on: the input's own mode, if it differs
        (rules D, E)."""
        if zone != MAIN or not self.on(MAIN) or self.reported_mode == before:
            return []
        return [f"MS{self.reported_mode}", *self._cv_burst()]

    def _set_channel_level(self, channel: str, level: Level | None) -> list[str]:
        if level == self.channel_level(channel):
            return []  # like MV: a set to the current value isn't echoed
        self.zones[MAIN].levels.setdefault(self.reported_mode, {})[channel] = level
        return self._echo(_cv_line(channel, level))

    def _wake(self) -> list[str]:
        self.power = True
        self._awake_at = self._clock.monotonic() + self.settle_s
        zones = [self._zone_power_line(zone) for zone in ZoneId if self.zones[zone].on]
        return ["PWON", *zones, *WAKE_BURST]

    def _zone_power_line(self, zone: ZoneId) -> str:
        return protocol.encode_zone_power(zone, self.zones[zone].on)

    def _level_line(self, zone: ZoneId) -> str:
        return protocol.encode_level(zone, self.zones[zone].level)

    # --- changes made at the amp ---------------------------------------------------------

    def knob(self, zone: ZoneId, level: Level) -> None:
        """The zone's volume knob or remote keys; nothing happens while the zone is off."""
        if self.on(zone):
            self.zones[zone].level = level
            self._emit(self._level_line(zone))

    def remote_input(self, zone: ZoneId, name: str) -> None:
        before = self.reported_mode
        self.zones[zone].input = protocol.INPUTS[zone][name]
        if self.power:
            self._emit(protocol.encode_input(zone, name))
            for line in self._recalled_mode(zone, before):
                self._emit(line)

    def remote_mode(self, name: str) -> None:
        """Main's mode changed with the remote or the front panel; nothing while main is
        off."""
        if self.on(MAIN):
            for line in self._change_mode(name):
                self._emit(line)

    def remote_power(self, zone: ZoneId | None, on: bool) -> None:
        """`zone` None: the chassis (power button); else that zone's on/off."""
        if not self.mains_on:
            return
        if zone is None:
            if on and not self.power:
                for line in self._wake():
                    self._emit(line)
            elif not on and self.power:
                self.power = False
                self._emit("PWSTANDBY")
            return
        if on and not self.power:  # from standby: the chassis wakes with that zone alone
            for z in self.zones.values():
                z.on = False
            self.power = True
            self._emit("PWON")
        self.zones[zone].on = on
        if self.power:
            self._emit(self._zone_power_line(zone))
            if not on and self.auto_standby and not any(z.on for z in self.zones.values()):
                self.power = False
                self._emit("PWSTANDBY")

    def mains(self, on: bool) -> None:
        """Power at the wall: off is silent; back on, the amp is in standby."""
        if on != self.mains_on:
            self.mains_on = on
            self.power = False

    def _emit(self, line: str) -> None:
        for emit in self._listeners:
            emit(line)


def _cv_line(channel: str, level: Level | None) -> str:
    return f"CV{channel} 00" if level is None else protocol.encode_channel_level(channel, level)


class FakeLink:
    """`Link` on a `FakeDenon`, in-process: each line the model sends arrives after `latency_s`
    (per line, in order) through the clock."""

    def __init__(self, model: FakeDenon, clock: Clock, *, latency_s: float = 0.02) -> None:
        self.model = model
        self._clock = clock
        self._latency_s = latency_s
        self._on_line: LineHandler = lambda line: None
        self._on_state: StateHandler = lambda up: None
        self._started = False
        self._plugged = True
        self._up = False
        self._queue_until = -math.inf
        """When the last queued line arrives (lines keep their order)."""
        self._pending: list[TimerHandle] = []
        self.sent: list[tuple[float, str]] = []
        """(time, command) for every command written while up."""
        self.lines: list[tuple[float, str]] = []
        """(time, line) for every line delivered."""
        model.listen(self._queue)

    @property
    def connected(self) -> bool:
        return self._up

    def subscribe(self, on_line: LineHandler, on_state: StateHandler) -> None:
        self._on_line, self._on_state = on_line, on_state

    async def start(self) -> None:
        self._started = True
        self._set_up(self._plugged)

    async def stop(self) -> None:
        self._started = False
        self._set_up(False)

    async def send(self, cmd: str) -> None:
        if not self._up:
            raise LinkDown("fake link is down")
        await asyncio.sleep(0)
        self.sent.append((self._clock.monotonic(), cmd))
        for line in self.model.feed(cmd):
            self._queue(line)

    def unplug(self) -> None:
        self._plugged = False
        self._set_up(False)

    def replug(self) -> None:
        self._plugged = True
        self._set_up(self._started)

    def _set_up(self, up: bool) -> None:
        if up == self._up:
            return
        self._up = up
        if not up:
            for timer in self._pending:
                timer.cancel()
            self._pending.clear()
        self._on_state(up)

    def _queue(self, line: str) -> None:
        if not self._up:
            return
        now = self._clock.monotonic()
        self._queue_until = max(self._queue_until, now) + self._latency_s
        timer: TimerHandle

        def deliver() -> None:
            self._pending.remove(timer)
            self.lines.append((self._clock.monotonic(), line))
            self._on_line(line)

        timer = self._clock.call_at(self._queue_until, deliver)
        self._pending.append(timer)


# --- on a pty ------------------------------------------------------------------------------


class PtyFake:
    """The model on the master side of a pty; `path` is a symlink to the slave, re-pointed by
    `replug` (like the udev symlink across a USB replug)."""

    def __init__(self, model: FakeDenon, path: Path) -> None:
        self.model = model
        self.path = path
        self._loop = asyncio.get_running_loop()
        self._master = -1
        self._slave = -1
        self._buf = b""
        model.listen(self._write_line)
        self.replug()

    def replug(self) -> None:
        self.unplug()
        self._master, self._slave = os.openpty()
        # Raw at once: a cooked slave turns CR into LF and echoes to the master until the
        # client sets it raw. The fixture holds the slave so master reads don't EIO.
        tty.setraw(self._slave)
        os.set_blocking(self._master, False)
        self._loop.add_reader(self._master, self._on_readable)
        tmp = self.path.with_name(self.path.name + ".new")
        tmp.unlink(missing_ok=True)
        tmp.symlink_to(os.ttyname(self._slave))
        tmp.replace(self.path)

    def unplug(self) -> None:
        """Closing the master hangs up the slave, as a USB pull does."""
        if self._master >= 0:
            self._loop.remove_reader(self._master)
            os.close(self._master)
            self._master = -1
        if self._slave >= 0:
            os.close(self._slave)
            self._slave = -1

    def close(self) -> None:
        self.unplug()
        self.path.unlink(missing_ok=True)

    def push(self, data: bytes) -> None:
        """Raw bytes to the client, e.g. a line split across writes."""
        if self._master >= 0:
            os.write(self._master, data)

    def _write_line(self, line: str) -> None:
        self.push(line.encode("latin-1") + b"\r")

    def _on_readable(self) -> None:
        try:
            data = os.read(self._master, 1024)
        except OSError as e:
            if e.errno != errno.EIO:
                raise
            return
        self._buf += data
        while b"\r" in self._buf:
            line, self._buf = self._buf.split(b"\r", 1)
            for reply in self.model.feed(line.decode("latin-1")):
                self._write_line(reply)


async def serve_pty(model: FakeDenon, path: Path) -> PtyFake:
    """Needs the running loop (the master is read with `add_reader`)."""
    await asyncio.sleep(0)
    return PtyFake(model, path)
