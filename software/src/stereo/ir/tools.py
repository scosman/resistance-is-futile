"""Bench tools for the live stage (`stereo ir ...`): send any named code, the IR timing test,
the settle test and a decoder for captures. They drive the transport directly, behind the
service's back, so the CLI refuses to run them while `stereo.service` is active.
"""

import dataclasses
import re
from collections.abc import Callable, Collection, Sequence
from datetime import datetime
from pathlib import Path
from typing import Literal

from stereo.amp.ir_driver import initial_state
from stereo.amp.model import Level, ZoneId, level_to_db
from stereo.amp.reconciler import FLOOR_MARGIN_PRESSES
from stereo.clock import Clock
from stereo.config import Config, IrConfig
from stereo.control.store import SavedState, from_json, to_json, write_atomic
from stereo.ir.codec import (
    Code,
    DecodeError,
    carrier_for,
    chunk,
    decode_presses,
    encode_press,
    from_pronto,
)
from stereo.ir.codes import CODES, INPUTS, PRESET_CMDS, ZONE_CMDS, Cmd
from stereo.ir.transport import IrTransport

type Pattern = Literal["up", "down", "reverse"]
type Out = Callable[[str], None]

PRESET_M40: Level = -80
MIN_TEST_GAP_MS = 50
"""Shortest gap the timing test accepts; below this every press would merge into a held key."""
SETTLE_TEST_OFF_S = 10.0
"""Zone off this long before the settle test's zone on, so the amp is fully in standby."""

CODE_NAMES: dict[Code, str] = {code: cmd.value for cmd, code in CODES.items()} | {
    code: f"{zone} input {name}" for zone, inputs in INPUTS.items() for name, code in inputs.items()
}


class ToolError(Exception):
    """The tool can't run as asked; the message says why."""


def resolve(name: str, zone: ZoneId) -> tuple[str, Code]:
    """(label, code) for a command name in any case (e.g. `main_preset_m40`) or an input name
    of `zone` (e.g. `phono`)."""
    if name.upper() in Cmd.__members__:
        return name.upper(), CODES[Cmd(name.upper())]
    if name.lower() in INPUTS[zone]:
        return f"{zone} input {name.lower()}", INPUTS[zone][name.lower()]
    raise ToolError(
        f"unknown command {name!r}: one of {', '.join(Cmd)}, "
        f"or a {zone} input ({', '.join(sorted(INPUTS[zone]))})"
    )


def zones_touched(code: Code) -> tuple[ZoneId, ...]:
    """The zones a code can change; power and mute codes count as every zone."""
    for zone in ZoneId:
        cmds = ZONE_CMDS[zone]
        own = [cmds.on, cmds.off, cmds.vol_up, cmds.vol_down, *PRESET_CMDS[zone].values()]
        if code in {CODES[cmd] for cmd in own} or code in INPUTS[zone].values():
            return (zone,)
    return tuple(ZoneId)


def mark_unknown(state_file: Path, cfg: Config, zones: Collection[ZoneId], now: datetime) -> str:
    """After a tool moved the real amp: the zones become unknown (power, input, level) in the
    saved state, so the service doesn't step from a stale level on its next start. Returns the
    line to print.

    With no `state.json` an all-unknown one is written, because the service would otherwise
    seed from the (equally stale) retained MQTT copy. The retained copy itself is left alone:
    the file wins at load."""
    unknown = initial_state(cfg.amp).zones
    names = ", ".join(zones)
    fix = 'press "Fix stereo volume" once the service runs'
    try:
        saved = from_json(state_file.read_text())
    except FileNotFoundError:
        saved = SavedState(
            zones=dict(unknown),
            last_level={zone: z.min_level for zone, z in cfg.amp.zones.items()},
        )
    except ValueError:
        return f"{state_file} is corrupt: the service starts with every zone unknown"
    except OSError as e:
        return f"can't read {state_file} ({e.strerror}): {fix}"
    else:
        saved = dataclasses.replace(
            saved, zones={**saved.zones, **{zone: unknown[zone] for zone in zones}}
        )
    try:
        write_atomic(state_file, to_json(saved, now))
    except OSError as e:
        return f"can't update {state_file} ({e.strerror}): {fix}"
    return f"{names} marked unknown in {state_file}: stereo re-anchors before stepping volume"


async def send(
    transport: IrTransport, ir: IrConfig, code: Code, times: int, gap_ms: int | None = None
) -> None:
    """`times` presses in chunks of `chunk_presses`, each press followed by `gap_ms` of idle
    (default: the configured press gap)."""
    gap = gap_ms or ir.press_gap_ms
    left = times
    while left > 0:
        n = min(left, ir.chunk_presses)
        await transport.send(chunk(code, n, gap), carrier_for(code))
        left -= n


def _db(level: Level) -> str:
    return f"{level_to_db(level):.1f} dB"


def pattern_steps(pattern: Pattern, count: int) -> list[int]:
    """Signed press runs: `up` / `down` = one run of `count`; `reverse` = (3 up, 1 down)
    x count/4."""
    if pattern == "reverse":
        if count < 4:
            raise ToolError("reverse needs --count of at least 4")
        return [3, -1] * (count // 4)
    if count < 1:
        raise ToolError("--count must be at least 1")
    return [count if pattern == "up" else -count]


def _walk(start: Level, steps: Sequence[int], step: int, floor: Level) -> tuple[Level, Level]:
    """(end, highest) level after the runs, clamped at the floor as the amp does."""
    level = peak = start
    for run in steps:
        level = max(floor, level + run * step)
        peak = max(peak, level)
    return level, peak


async def test_volume(
    transport: IrTransport,
    clock: Clock,
    cfg: Config,
    *,
    zone: ZoneId,
    gap_ms: int,
    pattern: Pattern,
    count: int,
    out: Out,
) -> Level:
    """IR timing test: zone on, settle, start at the -40 dB preset (preset zones) or the
    floor, then the pattern at `gap_ms`. Returns (and prints) the level the amp should show if
    every press landed as one step."""
    if gap_ms < MIN_TEST_GAP_MS:
        raise ToolError(f"--gap-ms must be at least {MIN_TEST_GAP_MS}")
    ir = cfg.require_ir()
    z = cfg.amp.zones[zone]
    cmds = ZONE_CMDS[zone]
    use_preset = z.anchor == "preset" and PRESET_M40 in z.preset_levels
    start = PRESET_M40 if use_preset else z.floor_level
    steps = pattern_steps(pattern, count)
    end, peak = _walk(start, steps, z.step, z.floor_level)
    # A gap that is too short makes the amp see a held key and step faster, which is what this
    # test looks for; leave room for that to double the climb without passing the cap.
    if start + 2 * (peak - start) > z.cap_level:
        raise ToolError(
            f"{pattern} x {count} from {_db(start)} could pass the {zone} cap ({_db(z.cap_level)}) "
            "if the amp sees a held key; lower --count"
        )
    out(f"{zone} on, waiting {cfg.amp.settle_s:g} s for the amp to settle")
    await send(transport, ir, CODES[cmds.on], 1)
    await clock.sleep(cfg.amp.settle_s)
    if use_preset:
        await send(transport, ir, CODES[PRESET_CMDS[zone][PRESET_M40]], 1)
    else:
        out(f"stepping down to the floor ({z.range_presses + FLOOR_MARGIN_PRESSES} presses)")
        down = CODES[cmds.vol_down]
        await send(transport, ir, down, z.range_presses + FLOOR_MARGIN_PRESSES)
    out(f"start: {_db(start)}; playing {pattern} x {count} at {gap_ms} ms")
    for run in steps:
        code = CODES[cmds.vol_up if run > 0 else cmds.vol_down]
        await send(transport, ir, code, abs(run), gap_ms)
    out(f"expected end level: {_db(end)}. Read the display: higher or lower means presses were")
    out("lost or the amp saw a held key, so this gap is too short.")
    return end


async def test_settle(
    transport: IrTransport,
    clock: Clock,
    cfg: Config,
    *,
    zone: ZoneId,
    presses: int,
    interval_ms: int,
    out: Out,
) -> dict[int, Level]:
    """Settle test: preset -40 dB, zone off, wait, zone on, then `presses` single volume ups
    every `interval_ms` from the zone on. Prints (and returns) the level the display shows for
    each count of presses the amp ignored while settling."""
    ir = cfg.require_ir()
    z = cfg.amp.zones[zone]
    cmds = ZONE_CMDS[zone]
    if PRESET_M40 not in z.preset_levels:
        raise ToolError(f"{zone} has no -40 dB preset in presets_db; the settle test starts there")
    if presses < 1:
        raise ToolError("--presses must be at least 1")
    if PRESET_M40 + presses * z.step > z.cap_level:
        raise ToolError(f"{presses} ups from -40 dB would pass the {zone} cap; lower --presses")
    on_code, up = CODES[cmds.on], CODES[cmds.vol_up]
    press = encode_press(up)
    air_ms = (sum(abs(t) for t in press) + press[-1]) / 1000  # without the trailing lead-out
    gap_ms = round(interval_ms - air_ms)
    if gap_ms < ir.press_gap_ms:
        raise ToolError(
            f"--interval-ms must be at least {air_ms + ir.press_gap_ms:.0f} "
            f"(a press is {air_ms:.0f} ms, plus the {ir.press_gap_ms} ms press gap)"
        )
    out(f"{zone} on, waiting {cfg.amp.settle_s:g} s, preset -40 dB, then {zone} off")
    await send(transport, ir, on_code, 1)
    await clock.sleep(cfg.amp.settle_s)
    await send(transport, ir, CODES[PRESET_CMDS[zone][PRESET_M40]], 1)
    await send(transport, ir, CODES[cmds.off], 1)
    await clock.sleep(SETTLE_TEST_OFF_S)
    out(f"{zone} on, then {presses} volume ups every {interval_ms} ms")
    await send(transport, ir, on_code, 1, gap_ms)
    await send(transport, ir, up, presses, gap_ms)
    table = {ignored: PRESET_M40 + (presses - ignored) * z.step for ignored in range(presses + 1)}
    out("Read the display:")
    for ignored, level in table.items():
        settle_s = ignored * interval_ms / 1000
        out(f"  {_db(level)} = first {ignored} ignored = ~{settle_s:.1f} s settle")
    return table


def decode_text(text: str) -> list[str]:
    """One line per press for a learned Pronto code or a list of signed µs timings."""
    text = text.strip()
    try:
        if re.fullmatch(r"0000(\s+[0-9A-Fa-f]{4})+", text):
            timings = from_pronto(text)
        else:
            timings = [int(n) for n in re.findall(r"-?\d+", text)]
        presses = decode_presses(timings, strict=False)
    except DecodeError as e:
        raise ToolError(f"can't decode: {e}") from None
    if not presses:
        raise ToolError("no Denon presses found")
    unknown = "(not in the code table)"
    return [
        f"{p.code}  {CODE_NAMES.get(p.code, unknown)}  at {p.start_us / 1000:.1f} ms"
        for p in presses
    ]
