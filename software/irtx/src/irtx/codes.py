"""Code files: TOML tables of named raw IR frames (name -> carrier_hz, timings, duty_cycle)."""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Mapping
from importlib import resources
from pathlib import Path

from irtx.model import IrFrame

BUNDLED_CODES = "denon_avr888.toml"
_TIMINGS_PER_LINE = 12
_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")
_ALLOWED_KEYS = {"carrier_hz", "timings", "duty_cycle"}

# Pronto "learned raw" format: one frequency word is this many microseconds of carrier period.
_PRONTO_CLOCK_US = 0.241246


class CodeFileError(ValueError):
    pass


def bundled_codes_path() -> Path:
    return Path(str(resources.files("irtx") / "codes" / BUNDLED_CODES))


def load_codes(path: Path) -> dict[str, IrFrame]:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise CodeFileError(f"{path}: {error}") from error
    return {name: _parse_code(path, name, entry) for name, entry in data.items()}


def _parse_code(path: Path, name: str, entry: object) -> IrFrame:
    if not isinstance(entry, dict):
        raise CodeFileError(f"{path}: code {name!r} must be a table")
    unknown = set(entry) - _ALLOWED_KEYS
    if unknown:
        raise CodeFileError(f"{path}: code {name!r} has unknown keys {sorted(unknown)}")
    if "carrier_hz" not in entry or "timings" not in entry:
        raise CodeFileError(f"{path}: code {name!r} needs carrier_hz and timings")
    try:
        return IrFrame(
            carrier_hz=entry["carrier_hz"],
            timings=tuple(entry["timings"]),
            duty_cycle=entry.get("duty_cycle"),
        )
    except (TypeError, ValueError) as error:
        raise CodeFileError(f"{path}: code {name!r}: {error}") from error


def dump_codes(codes: Mapping[str, IrFrame], header: str = "") -> str:
    parts = [f"# {line}".rstrip() for line in header.splitlines()]
    for name, frame in codes.items():
        if parts:
            parts.append("")
        key = name if _BARE_KEY.fullmatch(name) else json.dumps(name, ensure_ascii=False)
        parts.append(f"[{key}]")
        parts.append(f"carrier_hz = {frame.carrier_hz}")
        if frame.duty_cycle is not None:
            parts.append(f"duty_cycle = {frame.duty_cycle}")
        parts.append("timings = [")
        for start in range(0, len(frame.timings), _TIMINGS_PER_LINE):
            row = frame.timings[start : start + _TIMINGS_PER_LINE]
            parts.append("    " + ", ".join(str(t) for t in row) + ",")
        parts.append("]")
    return "\n".join(parts) + "\n"


def save_codes(path: Path, codes: Mapping[str, IrFrame], header: str = "") -> None:
    path.write_text(dump_codes(codes, header), encoding="utf-8")


def frame_from_pronto(text: str) -> IrFrame:
    """Convert a learned-raw Pronto hex code (``0000 ffff once repeat ...``) to an IrFrame.

    Uses the once-sequence (the repeat sequence if there is none) and drops the trailing
    lead-out space, so the frame ends with a pulse; inter-frame silence is the sequence's gap.
    """
    try:
        words = [int(word, 16) for word in text.split()]
    except ValueError as error:
        raise CodeFileError(f"invalid Pronto hex: {error}") from error
    if len(words) < 4 or words[0] != 0:
        raise CodeFileError("only learned-raw Pronto codes (starting 0000) are supported")
    frequency_word, once_pairs, repeat_pairs = words[1:4]
    burst = words[4:]
    if frequency_word == 0 or len(burst) != 2 * (once_pairs + repeat_pairs):
        raise CodeFileError("Pronto header does not match its burst data")
    selected = burst[: 2 * once_pairs] if once_pairs else burst
    unit_us = frequency_word * _PRONTO_CLOCK_US
    timings = tuple(max(1, round(word * unit_us)) for word in selected[:-1])
    return IrFrame(carrier_hz=round(1_000_000 / unit_us), timings=timings)
