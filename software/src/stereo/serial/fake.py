"""`FakeDenon`: a model AVR-888 on the serial protocol, with an in-process link and a pty.

The model answers queries, applies and echoes sets, wakes from standby on `PWON` with a burst
of lines and then answers queries but ignores sets for the settle time, and answers `PW?` in
standby with `PWSTANDBY` (measured live with the R118 strap). `FakeLink` delivers its lines
through the clock (virtual time in tests); `serve_pty` puts it on the far end of a real pty so
`DenonLink` can open it.
"""

import asyncio
import errno
import math
import os
import tty
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from stereo.amp.model import Level, ZoneId
from stereo.clock import Clock, TimerHandle
from stereo.serial import protocol
from stereo.serial.link import LineHandler, LinkDown, StateHandler
from stereo.serial.protocol import Input, Volume, ZonePower

MAIN, ZONE2 = ZoneId.MAIN, ZoneId.ZONE2
WAKE_BURST = ("MUOFF", "PSFRONT A")
"""After `PWON` and the zone lines (as a real AVR-2308 did; `PSFRONT A` is undocumented)."""


@dataclass
class FakeZone:
    on: bool
    """The zone's own switch, kept across standby (`PWON` brings back the zones that were on)."""
    input: str
    """Protocol code, e.g. "CD"."""
    level: Level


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
        ignore: Callable[[str], bool] = lambda cmd: False,
        power: bool = False,
        zones: Mapping[ZoneId, FakeZone] | None = None,
        limit: Mapping[ZoneId, Level] | None = None,
    ) -> None:
        """`ignore(cmd)`: commands dropped without a reply (an old Denon ignores what it doesn't
        take). `limit`: the amp's Volume Limit per zone; sets above it land on it."""
        self._clock = clock
        self.settle_s = settle_s
        self.echo_sets = echo_sets
        self.standby_silent = standby_silent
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
        match protocol.parse(cmd):
            case ZonePower(zone, on) if cmd in ("ZMON", "ZMOFF", "Z2ON", "Z2OFF"):
                self.zones[zone].on = on
                return self._echo(self._zone_power_line(zone))
            case Volume(zone, level) if level is not None:
                self.zones[zone].level = min(level, self.limit.get(zone, level))
                return self._echo(self._level_line(zone))
            case Input(zone, name) if name is not None:
                self.zones[zone].input = protocol.INPUTS[zone][name]
                return self._echo(cmd)
        return []

    def _echo(self, line: str) -> list[str]:
        return [line] if self.echo_sets else []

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
        self.zones[zone].input = protocol.INPUTS[zone][name]
        if self.power:
            self._emit(protocol.encode_input(zone, name))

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

    def mains(self, on: bool) -> None:
        """Power at the wall: off is silent; back on, the amp is in standby."""
        if on != self.mains_on:
            self.mains_on = on
            self.power = False

    def _emit(self, line: str) -> None:
        for emit in self._listeners:
            emit(line)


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
