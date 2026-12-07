"""Bench tools for the serial link (`stereo serial ...`): listen, send a raw command, read the
state, set one level, the volume jump test and the power/settle test. Plus the doctor's port
probe.

Every tool runs on a `Bench`: the port, with every line sent and received printed as it
happens (`+12.345s  rx  MV455  main -34.5 dB`), so the real formats can be compared with the
parser during bring-up. Levels a tool sends are checked against the zone's cap before anything
goes out; the test patterns also stay at or below -30 dB unless asked.
"""

import asyncio
import contextlib
import math
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field

from stereo.amp.amp import AmpCallbacks
from stereo.amp.model import AmpState, Level, ZoneId, ZoneState, db_to_level, level_to_db
from stereo.clock import Clock, TimerHandle
from stereo.config import AmpConfig, Config, SerialConfig
from stereo.serial import protocol
from stereo.serial.amp import SerialAmp
from stereo.serial.fake import FakeDenon
from stereo.serial.link import (
    LineHandler,
    Link,
    LinkDown,
    OpenPort,
    StateHandler,
    open_serialx,
)
from stereo.serial.protocol import (
    ChannelLevel,
    Input,
    Message,
    Mute,
    Power,
    RoomEq,
    SurroundMode,
    Unknown,
    Volume,
    ZonePower,
)

type Out = Callable[[str], None]

MAIN, ZONE2 = ZoneId.MAIN, ZoneId.ZONE2
SAFE_DB = -30.0
"""The test patterns stay at or below this unless `--allow-above`."""
OPEN_TIMEOUT_S = 3.0
"""For the port to open (the link retries every `reopen_s`)."""
QUERY_TIMEOUT_S = 30.0
"""For a full read (a handful of queries, each bounded by `reply_timeout_s`)."""
WAKE_TIMEOUT_S = 10.0
"""For the `PWON` line after a `PWON` (functional spec: no reply within 10 s = not answering)."""
SETTLE_POLL_S = 0.25
"""`MV?` interval while waiting for the amp to accept commands after a wake."""
SETTLE_LIMIT_S = 20.0
"""Give up waiting for an answer to `MV?` this long after `PWON`."""

_LEVEL_QUERY = {MAIN: "MV?", ZONE2: "Z2?"}
_POWER_QUERY = {MAIN: "ZM?", ZONE2: "Z2?"}


class ToolError(Exception):
    """The tool can't run as asked; the message says why."""


@dataclass(frozen=True)
class Reply:
    msg: Message
    after_s: float
    """Since the command went out (or since the wait began, with nothing sent)."""


@dataclass(eq=False)
class _Waiter:
    matches: Callable[[Message], bool]
    first: bool
    since: float
    done: asyncio.Event = field(default_factory=asyncio.Event)
    replies: list[Reply] = field(default_factory=list)


class Bench:
    """The tool's port. A `Link` itself, so a `SerialAmp` can run on it (for `query`); the tool
    owns the port, so `start`/`stop` from the amp do nothing."""

    def __init__(
        self, link: Link, clock: Clock, out: Out, *, min_gap_ms: int = 0, raw: bool = False
    ) -> None:
        """`raw`: also print each received line's bytes in hex."""
        self.clock = clock
        self._link = link
        self._out = out
        self._min_gap_s = min_gap_ms / 1000
        self._raw = raw
        self._t0 = clock.monotonic()
        self.last_tx = -math.inf
        self.power: bool | None = None
        """The last `PWON`/`PWSTANDBY` seen."""
        self._waiters: list[_Waiter] = []
        self._up = asyncio.Event()
        self._closing = False
        self._on_line: LineHandler = lambda line: None
        self._on_state: StateHandler = lambda up: None
        link.subscribe(self._line, self._state)

    # --- Link (for a SerialAmp on the bench) ---------------------------------------------

    @property
    def connected(self) -> bool:
        return self._link.connected

    async def start(self) -> None:
        pass

    async def stop(self) -> None:
        pass

    async def send(self, cmd: str) -> None:
        await self._pace()
        await self._write(cmd)

    def subscribe(self, on_line: LineHandler, on_state: StateHandler) -> None:
        """Lines and link changes from now on; `on_state(True)` at once if the port is open."""
        self._on_line, self._on_state = on_line, on_state
        if self.connected:
            on_state(True)

    # --- the tools' side -----------------------------------------------------------------

    async def close(self) -> None:
        """Close the port (without reporting it as a link change)."""
        self._closing = True
        await self._link.stop()

    async def open(self) -> None:
        await self._link.start()
        if not await within(self.clock, self._up.wait(), OPEN_TIMEOUT_S):
            problem = getattr(self._link, "problem", None) or "not available"
            raise ToolError(f"can't open the serial port: {problem}")

    def say(self, text: str) -> None:
        self._out(f"+{self.clock.monotonic() - self._t0:.3f}s  {text}")

    async def ask(
        self, cmd: str | None, matches: Callable[[Message], bool], timeout_s: float
    ) -> Reply | None:
        """Send `cmd` (None: just listen) and wait for the first matching line."""
        replies = await self._wait(cmd, matches, timeout_s, first=True)
        return replies[0] if replies else None

    async def collect(self, cmd: str | None, seconds: float) -> list[Reply]:
        """Send `cmd` and gather every line for `seconds`."""
        return await self._wait(cmd, lambda m: True, seconds, first=False)

    async def _wait(
        self, cmd: str | None, matches: Callable[[Message], bool], timeout_s: float, *, first: bool
    ) -> list[Reply]:
        if cmd is not None:
            await self._pace()
        # Opened only after the pacing: a line that came in meanwhile is not the reply.
        waiter = _Waiter(matches, first, self.clock.monotonic())
        self._waiters.append(waiter)
        timer: TimerHandle | None = None
        try:
            if cmd is not None:
                try:
                    await self._write(cmd)
                except LinkDown:
                    raise ToolError("the serial port closed") from None
            timer = self.clock.call_later(timeout_s, waiter.done.set)
            if self.connected:
                await waiter.done.wait()
        finally:
            if timer is not None:
                timer.cancel()
            self._waiters.remove(waiter)
        return waiter.replies

    async def _pace(self) -> None:
        delay = self.last_tx + self._min_gap_s - self.clock.monotonic()
        if delay > 0:
            await self.clock.sleep(delay)

    async def _write(self, cmd: str) -> None:
        await self._link.send(cmd)
        self.last_tx = self.clock.monotonic()
        self.say(f"tx  {cmd}")

    def _line(self, raw: str) -> None:
        now = self.clock.monotonic()
        msg = protocol.parse(raw)
        if isinstance(msg, Power):
            self.power = msg.on
        hex_bytes = f"  [{raw.encode('latin-1').hex(' ')}]" if self._raw else ""
        self.say(f"rx  {printable(raw)}{hex_bytes}  {describe_message(msg)}")
        for waiter in self._waiters:
            if waiter.matches(msg) and not (waiter.first and waiter.replies):
                waiter.replies.append(Reply(msg, now - waiter.since))
                if waiter.first:
                    waiter.done.set()
        self._on_line(raw)

    def _state(self, up: bool) -> None:
        if not self._closing:
            self.say("link up" if up else "link down")
        if up:
            self._up.set()
        else:
            self._up.clear()
            for waiter in self._waiters:
                waiter.done.set()
        self._on_state(up)


async def within(clock: Clock, aw: Awaitable[object], seconds: float) -> bool:
    """Whether `aw` finished within `seconds` on `clock` (it's cancelled if not)."""
    task = asyncio.ensure_future(aw)
    timer = clock.call_later(seconds, task.cancel)
    try:
        await task
        return True
    except asyncio.CancelledError:
        current = asyncio.current_task()
        if current is not None and current.cancelling():
            raise  # we were cancelled, not timed out
        return False
    finally:
        timer.cancel()


# --- output --------------------------------------------------------------------------------


def printable(line: str) -> str:
    """The line with anything but printable ASCII as `\\xNN` (NULs at a standby transition)."""
    return "".join(c if c.isascii() and c.isprintable() else f"\\x{ord(c):02x}" for c in line)


def describe_message(msg: Message) -> str:
    """How the parser reads a line."""
    match msg:
        case Power(on):
            return f"power {'on' if on else 'standby'}"
        case ZonePower(zone, on):
            return f"{zone} {'on' if on else 'off'}"
        case Volume(zone, None):
            return f"{zone} level --- (bottom)"
        case Volume(zone, level):
            return f"{zone} {level_to_db(level):.1f} dB"
        case Input(zone, name):
            return f"{zone} input {name or '(no config name)'}"
        case Mute(zone, on):
            return f"{zone} mute {'on' if on else 'off'}"
        case SurroundMode(name):
            return f"mode {name}"
        case ChannelLevel(channel, None):
            return f"channel {channel} off"
        case ChannelLevel(channel, level):
            return f"channel {channel} {level_to_db(level):.1f} dB"
        case RoomEq(value):
            return f"room eq {value}"
        case Unknown():
            return "(not parsed)"


def describe_zone(zone: ZoneId, z: ZoneState) -> str:
    power = {True: "on", False: "off", None: "unknown"}[z.on]
    level = f"{level_to_db(z.level.lo):.1f} dB" if z.level.exact else "level unknown"
    mode = f", mode {z.surround}" if z.surround is not None else ""
    return f"{zone}: {power}, input {z.input or 'unknown'}, {level}{mode}"


def describe_fake(model: FakeDenon) -> list[str]:
    lines = [f"fake amp: {'on' if model.power else 'standby'}"]
    for zone, z in model.zones.items():
        power = "on" if z.on else "off"
        mode = f", mode {model.reported_mode}" if zone == MAIN else ""
        lines.append(
            f"fake amp {zone}: {power}, input {z.input}, {level_to_db(z.level):.1f} dB{mode}"
        )
    return lines


# --- checks before anything is sent --------------------------------------------------------


def check_command(cmd: str, amp: AmpConfig) -> None:
    """A raw command for `send`: one line of printable ASCII; a level set (`MV`/`Z2` and
    digits, in any case) must be one the amp takes, at or below the zone's cap."""
    if not cmd:
        raise ToolError("empty command")
    if "\r" in cmd or "\n" in cmd:
        raise ToolError("the command must not contain CR or LF (CR is appended)")
    if not (cmd.isascii() and cmd.isprintable()):
        raise ToolError("the command must be printable ASCII")
    upper = cmd.upper().replace(" ", "")
    if upper[:2] in ("MV", "Z2") and upper[2:3].isdigit():
        msg = protocol.parse(upper)
        if not isinstance(msg, Volume) or msg.level is None:
            raise ToolError(f"{cmd!r} is not a level the amp takes")
        _check_cap(amp, msg.zone, msg.level)


def check_level(amp: AmpConfig, zone: ZoneId, db: float, *, allow_above: bool) -> tuple[Level, str]:
    """(level, command) for one exact level: the zone's granularity and range, its cap, and
    at or below `SAFE_DB` unless `allow_above`."""
    try:
        level = db_to_level(db)
        cmd = protocol.encode_level(zone, level)
    except (ValueError, OverflowError) as e:
        raise ToolError(str(e)) from None
    _check_cap(amp, zone, level)
    if not allow_above and db > SAFE_DB:
        raise ToolError(
            f"{zone}: {db:.1f} dB is above {SAFE_DB:.0f} dB; pass --allow-above to go higher "
            "(never above the cap)"
        )
    return level, cmd


def _check_cap(amp: AmpConfig, zone: ZoneId, level: Level) -> None:
    cap = amp.zones[zone].cap_level
    if level > cap:
        raise ToolError(
            f"{zone}: {level_to_db(level):.1f} dB is above the cap ({level_to_db(cap):.1f} dB)"
        )


def parse_pattern(text: str) -> list[float]:
    """`"-50,-40,-60,-45"` → dB values."""
    try:
        levels = [float(part) for part in text.split(",") if part.strip()]
    except ValueError:
        raise ToolError(f"--pattern must be dB values separated by commas, got {text!r}") from None
    if not levels:
        raise ToolError("--pattern needs at least one level")
    return levels


def _is_power(m: Message) -> bool:
    return isinstance(m, Power)


def _of(kind: type[ZonePower] | type[Volume], zone: ZoneId) -> Callable[[Message], bool]:
    return lambda m: isinstance(m, kind) and m.zone == zone


# --- the tools -----------------------------------------------------------------------------


async def listen(bench: Bench, seconds: float | None) -> None:
    """Print every line (with its bytes) and link change; sends nothing. `seconds` None: until
    cancelled (Ctrl-C)."""
    await bench.open()
    bench.say("listening; sends nothing" + ("" if seconds is None else f" ({seconds:g} s)"))
    if seconds is None:
        await asyncio.Event().wait()
    else:
        await bench.clock.sleep(seconds)


async def send(bench: Bench, cfg: Config, cmd: str, wait_ms: int) -> list[Reply]:
    """One raw command (CR appended); every line for `wait_ms` is printed."""
    check_command(cmd, cfg.amp)
    await bench.open()
    replies = await bench.collect(cmd, wait_ms / 1000)
    if not replies:
        bench.say(f"no reply within {wait_ms} ms")
    return replies


async def query(bench: Bench, cfg: Config) -> AmpState:
    """The full state, read the way the service reads it at startup (a `SerialAmp` that is
    never asked for anything, so it sends only queries)."""
    await bench.open()
    bench.power = None  # as this read finds it
    read_done = asyncio.Event()

    def on_connection(up: bool) -> None:
        if not up:
            read_done.set()  # absent after the initial read: stop waiting

    callbacks = AmpCallbacks(
        on_change=lambda state: None,
        on_external=lambda zone, z: None,
        on_job_done=lambda job, outcome: None,
        on_connection=on_connection,
    )
    amp = SerialAmp(cfg, bench.clock, callbacks, bench)
    task = asyncio.create_task(amp.run())
    idle = asyncio.ensure_future(amp.wait_idle())
    absent = asyncio.ensure_future(read_done.wait())
    try:
        targets = asyncio.wait([task, idle, absent], return_when=asyncio.FIRST_COMPLETED)
        read = await within(bench.clock, targets, QUERY_TIMEOUT_S)
        if task.done():
            task.result()  # a bug in the amp: raise it
        if not read:
            raise ToolError(f"the read didn't finish within {QUERY_TIMEOUT_S:g} s")
    finally:
        idle.cancel()
        absent.cancel()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        bench.subscribe(lambda line: None, lambda up: None)
    power = {
        True: "on",
        False: "standby",
        None: "no reply to PW? (no power, or a link problem)",
    }[bench.power]
    bench.say(f"amp: {power}")
    for zone, z in amp.state.zones.items():
        bench.say(describe_zone(zone, z))
    return amp.state


async def set_level(bench: Bench, cfg: Config, zone: ZoneId, db: float) -> float | None:
    """One exact level (cap checked); seconds to the amp's confirming line, or None."""
    level, cmd = check_level(cfg.amp, zone, db, allow_above=True)
    await bench.open()
    return await _jump(bench, cfg.amp.serial, zone, level, cmd)


async def _jump(
    bench: Bench, s: SerialConfig, zone: ZoneId, level: Level, cmd: str
) -> float | None:
    label = f"{zone} {level_to_db(level):.1f} dB ({cmd})"
    reply = await bench.ask(cmd, _of(Volume, zone), s.reply_timeout_s)
    if reply is None:
        answers = await _ask_zone(bench, s, _LEVEL_QUERY[zone], _of(Volume, zone))
        queried = describe_message(answers.msg) if answers else "no reply"
        bench.say(f"{label}: not confirmed (queried: {queried})")
        return None
    text = f"{label}: confirmed in {reply.after_s * 1000:.0f} ms"
    if isinstance(reply.msg, Volume) and reply.msg.level != level:
        text += f", but the amp reports {describe_message(reply.msg)} (its Volume Limit?)"
    bench.say(text)
    return reply.after_s


async def _ask_zone(
    bench: Bench, s: SerialConfig, cmd: str, matches: Callable[[Message], bool]
) -> Reply | None:
    """A zone query. `Z2?` answers with several lines: all of them are let in before the next
    command, so none is taken for the next command's reply."""
    if cmd == "Z2?":
        replies = await bench.collect(cmd, s.z2_collect_ms / 1000)
        return next((r for r in replies if matches(r.msg)), None)
    return await bench.ask(cmd, matches, s.reply_timeout_s)


async def test_volume(
    bench: Bench,
    cfg: Config,
    zones: Sequence[ZoneId],
    pattern: Sequence[float],
    *,
    allow_above: bool,
    hold_s: float,
) -> dict[ZoneId, list[float | None]]:
    """Each zone in turn jumps through `pattern` (exact sets), holding `hold_s` after each so
    the display can be read; then the full state. Seconds to each confirmation (None: not
    confirmed). Every level is checked before anything is sent."""
    if not pattern:
        raise ToolError("--pattern needs at least one level")
    jumps = {
        zone: [check_level(cfg.amp, zone, db, allow_above=allow_above) for db in pattern]
        for zone in zones
    }
    s = cfg.amp.serial
    await bench.open()
    await _require_on(bench, s, zones)
    results: dict[ZoneId, list[float | None]] = {}
    for zone, levels in jumps.items():
        results[zone] = []
        for level, cmd in levels:
            results[zone].append(await _jump(bench, s, zone, level, cmd))
            await bench.clock.sleep(hold_s)
    await query(bench, cfg)
    return results


async def _require_on(bench: Bench, s: SerialConfig, zones: Sequence[ZoneId]) -> None:
    reply = await bench.ask("PW?", _is_power, s.reply_timeout_s)
    if reply is None or not bench.power:
        raise ToolError("the amp is in standby (or not answering): switch it on first")
    for zone in zones:
        answer = await _ask_zone(bench, s, _POWER_QUERY[zone], _of(ZonePower, zone))
        if answer is None:
            raise ToolError(f"no reply to {_POWER_QUERY[zone]}")
        if isinstance(answer.msg, ZonePower) and not answer.msg.on:
            on = protocol.encode_zone_power(zone, True)
            raise ToolError(f"{zone} is off: switch it on first (stereo serial send {on})")


@dataclass(frozen=True)
class PowerTest:
    pwon_s: float | None
    """`PWON` sent → the amp's `PWON` line."""
    settle_s: float | None
    """`PWON` sent → the first accepted set (the real settle)."""


async def test_power(bench: Bench, cfg: Config) -> PowerTest:
    """From standby: `PWON`, the time to its line, then a level set every 250 ms until the
    amp accepts it (the real settle: on the bench, queries are answered from ~0.2 s but sets
    are ignored until ~6.1 s), and `PWSTANDBY`."""
    s = cfg.amp.serial
    await bench.open()
    await bench.ask("PW?", _is_power, s.reply_timeout_s)
    if bench.power:
        raise ToolError(
            "the amp is on: test-power starts from standby "
            "(stereo serial send PWSTANDBY, wait a few seconds, run again)"
        )
    bench.say("in standby; waking it")
    pwon = await bench.ask("PWON", lambda m: m == Power(True), WAKE_TIMEOUT_S)
    pwon_at = bench.last_tx
    if pwon is None:
        bench.say(f"no PWON line within {WAKE_TIMEOUT_S:g} s")
        await bench.ask("PWSTANDBY", lambda m: m == Power(False), s.reply_timeout_s)
        bench.say("back to standby")
        return PowerTest(None, None)
    bench.say(f"PWON answered in {pwon.after_s * 1000:.0f} ms")
    # Read the current level (queries are answered quickly during the settle).
    answer = await bench.ask("MV?", _of(Volume, MAIN), s.reply_timeout_s)
    probe = _settle_probe(cfg.amp, answer)
    settle_s: float | None = None
    if probe is None:
        bench.say("no suitable probe level for the settle test")
    else:
        probe_level, probe_cmd = probe
        bench.say(f"settle probe: {level_to_db(probe_level):.1f} dB ({probe_cmd})")
        reply: Reply | None = None
        while reply is None and bench.clock.monotonic() - pwon_at < SETTLE_LIMIT_S:
            reply = await bench.ask(probe_cmd, _of(Volume, MAIN), SETTLE_POLL_S)
        if reply is None:
            bench.say(f"set not accepted within {SETTLE_LIMIT_S:g} s of PWON")
        else:
            settle_s = bench.last_tx + reply.after_s - pwon_at
            bench.say(
                f"settle: first set accepted {settle_s:.2f} s after PWON "
                f"(amp.serial.settle_s is {s.settle_s:.1f})"
            )
    await bench.ask("PWSTANDBY", lambda m: m == Power(False), s.reply_timeout_s)
    bench.say("back to standby")
    return PowerTest(None if pwon is None else pwon.after_s, settle_s)


def _settle_probe(amp: AmpConfig, current: Reply | None) -> tuple[Level, str] | None:
    """A main level 1 dB from the current one, within the cap and SAFE_DB, for the settle
    probe. None if the current level is unknown or no safe probe exists."""
    if current is None or not isinstance(current.msg, Volume) or current.msg.level is None:
        return None
    zone = amp.zones[MAIN]
    safe = min(zone.cap_level, db_to_level(SAFE_DB))
    for offset in (-2, 2):  # 1 dB below, then above
        level = current.msg.level + offset
        if zone.min_level <= level <= safe:
            return level, protocol.encode_level(MAIN, level)


# --- doctor --------------------------------------------------------------------------------


async def probe_power(s: SerialConfig, open_port: OpenPort = open_serialx) -> str | None:
    """For `stereo doctor`: open `s.device` (raises if it can't), ask `PW?`, and return the
    `PWON`/`PWSTANDBY` line it gets within `reply_timeout_s`, or None."""
    reader, writer = await open_port(s.device)
    try:
        writer.write(b"PW?\r")
        await writer.drain()
        buf = b""
        async with asyncio.timeout(s.reply_timeout_s):
            while chunk := await reader.read(256):
                *lines, buf = (buf + chunk).split(b"\r")
                for line in lines:
                    msg = protocol.parse(line.decode("latin-1"))
                    if isinstance(msg, Power):
                        return protocol.encode_power(msg.on)
    except TimeoutError:
        pass
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()
    return None
