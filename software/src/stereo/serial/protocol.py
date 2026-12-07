"""The Denon serial protocol (Ver. 5.4.0, AVR-888 / AVR-2308CI): commands and line parsing.

Pure: no I/O. Lines end in a bare CR on the wire; the link strips it. Replies and the amp's own
events have the same form, so `parse` doesn't tell them apart. Volume codec after denon-rs232
(MIT): `MV` + (dB + 80) with a trailing `5` for a half step; Zone 2 whole dB only.
"""

import re
from dataclasses import dataclass
from typing import Literal

from stereo.amp.model import Level, ZoneId

TOP_DB = 18.0
"""Highest level either zone takes (`MV98`, `Z298`)."""

LEVEL_RANGE: dict[ZoneId, tuple[Level, Level]] = {
    ZoneId.MAIN: (-160, 36),  # -80.0 .. +18.0 dB in 0.5 dB
    ZoneId.ZONE2: (-140, 36),  # -70 .. +18 dB in whole dB
}
"""(lowest, highest) level each zone can be set to."""

_SOURCES = {
    "phono": "PHONO",
    "cd": "CD",
    "tuner": "TUNER",
    "dvd": "DVD",
    "tv": "TV/CBL",
    "vcr": "VCR",
    "dvr": "DVR",
    "vaux": "V.AUX",
    "aux": "AUX",
}
INPUTS: dict[ZoneId, dict[str, str]] = {ZoneId.MAIN: _SOURCES, ZoneId.ZONE2: dict(_SOURCES)}
"""Config input name -> protocol code. Zone 2 takes the SI names (protocol p.13). The IR names
hdp, sat and tape have no code here."""
CODE_TO_INPUT: dict[str, str] = {code: name for name, code in _SOURCES.items()}

SETTABLE_MODES = frozenset(
    {
        "DIRECT",
        "PURE DIRECT",
        "STEREO",
        "STANDARD",
        "DOLBY DIGITAL",
        "DTS SURROUND",
        "7CH STEREO",
        "ROCK ARENA",
        "JAZZ CLUB",
        "MONO MOVIE",
        "MATRIX",
        "VIDEO GAME",
        "VIRTUAL",
    }
)
"""The surround modes `MS` sets (v5.4.0 pp.7-8). `5CH STEREO` is an event only."""
_REPORTED_AS: dict[str, frozenset[str]] = {"7CH STEREO": frozenset({"7CH STEREO", "5CH STEREO"})}
"""`MS7CH STEREO` runs as 5CH STEREO when the surround back amps are assigned to Zone 2."""

CHANNELS = ("FL", "FR", "C", "SW", "SL", "SR", "SBL", "SBR")
"""The channels `CV` sets (v5.4.0 p.5)."""
CHANNEL_RANGE: tuple[Level, Level] = (-24, 24)
"""-12 .. +12 dB in half-dB (`CV38` .. `CV62`)."""
ROOM_EQ = ("AUDYSSEY", "BYP.LR", "FLAT", "MANUAL", "OFF")
"""The `PSROOM EQ:` values."""
ROOM_EQ_QUERY = "PSROOM EQ: ?"
"""The document's spelling, with the space."""

type Query = Literal["PW", "ZM", "MV", "SI", "Z2", "MU", "MS", "CV"]


def mode_reported(want: str, reported: str | None) -> bool:
    """Whether an amp reporting `reported` is in the mode `want` was set to."""
    return reported is not None and reported in _REPORTED_AS.get(want, frozenset({want}))


@dataclass(frozen=True)
class Power:
    on: bool


@dataclass(frozen=True)
class ZonePower:
    zone: ZoneId
    on: bool


@dataclass(frozen=True)
class Volume:
    zone: ZoneId
    level: Level | None
    """None: "---", below the bottom of the range."""


@dataclass(frozen=True)
class Input:
    zone: ZoneId
    name: str | None
    """None: a code with no config name (e.g. `Z2SOURCE`, `SIXM`)."""


@dataclass(frozen=True)
class Mute:
    zone: ZoneId
    on: bool


@dataclass(frozen=True)
class SurroundMode:
    """Main's surround mode."""

    name: str
    """The text after `MS`, e.g. "5CH STEREO"."""


@dataclass(frozen=True)
class ChannelLevel:
    """One channel's level in main's current surround mode."""

    channel: str
    """One of `CHANNELS`, or "SB" (a single surround back speaker)."""
    level: Level | None
    """Half-dB from 0 dB; None: the subwoofer off (`CVSW 00`)."""


@dataclass(frozen=True)
class RoomEq:
    """Audyssey (Room EQ) in main's current surround mode."""

    value: str
    """The text after `PSROOM EQ:`, e.g. "OFF"."""


@dataclass(frozen=True)
class Unknown:
    raw: str


type Message = (
    Power | ZonePower | Volume | Input | Mute | SurroundMode | ChannelLevel | RoomEq | Unknown
)


# --- encoding ------------------------------------------------------------------------------


def encode_power(on: bool) -> str:
    return "PWON" if on else "PWSTANDBY"


def encode_zone_power(zone: ZoneId, on: bool) -> str:
    return f"{_prefix(zone)}{'ON' if on else 'OFF'}"


def encode_input(zone: ZoneId, name: str) -> str:
    code = INPUTS[zone].get(name)
    if code is None:
        raise ValueError(f"{zone} has no serial input {name!r}")
    return f"{'SI' if zone == ZoneId.MAIN else 'Z2'}{code}"


def encode_level(zone: ZoneId, level: Level) -> str:
    lo, hi = LEVEL_RANGE[zone]
    if not lo <= level <= hi:
        raise ValueError(f"{zone}: {level / 2} dB is outside {lo / 2}..{hi / 2} dB")
    if zone == ZoneId.ZONE2:
        if level % 2:
            raise ValueError(f"zone2: {level / 2} dB is not a whole dB")
        return f"Z2{level // 2 + 80:02d}"
    v = level + 160
    return f"MV{v // 2:02d}" + ("5" if v % 2 else "")


def encode_query(what: Query) -> str:
    return f"{what}?"


def encode_mode(name: str) -> str:
    if name not in SETTABLE_MODES:
        raise ValueError(f"{name!r} is not a surround mode the amp sets")
    return f"MS{name}"


def encode_channel_level(channel: str, level: Level) -> str:
    """`CVSL 38` for -12 dB, `CVSL 445` for -5.5 dB (the space is the document's)."""
    if channel not in CHANNELS:
        raise ValueError(f"unknown channel {channel!r} (one of: {', '.join(CHANNELS)})")
    lo, hi = CHANNEL_RANGE
    if not lo <= level <= hi:
        raise ValueError(f"{channel}: {level / 2} dB is outside {lo / 2}..{hi / 2} dB")
    v = level + 100
    return f"CV{channel} {v // 2:02d}" + ("5" if v % 2 else "")


def encode_room_eq(value: str) -> str:
    if value not in ROOM_EQ:
        raise ValueError(f"unknown Room EQ {value!r} (one of: {', '.join(ROOM_EQ)})")
    return f"PSROOM EQ:{value}"


def _prefix(zone: ZoneId) -> str:
    return "ZM" if zone == ZoneId.MAIN else "Z2"


# --- parsing -------------------------------------------------------------------------------

_LEVEL = re.compile(r"^(\d\d)(5?)$")
_CHANNEL_LEVEL = re.compile(r"^CV(SBL|SBR|SB|FL|FR|SL|SR|SW|C) (\d\d)(5?)$")
_ROOM_EQ_PREFIX = "PSROOM EQ:"
_SIMPLE: dict[str, Message] = {
    "PWON": Power(True),
    "PWSTANDBY": Power(False),
    "ZMON": ZonePower(ZoneId.MAIN, True),
    "ZMOFF": ZonePower(ZoneId.MAIN, False),
    "MUON": Mute(ZoneId.MAIN, True),
    "MUOFF": Mute(ZoneId.MAIN, False),
    "Z2ON": ZonePower(ZoneId.ZONE2, True),
    "Z2OFF": ZonePower(ZoneId.ZONE2, False),
    "Z2MUON": Mute(ZoneId.ZONE2, True),
    "Z2MUOFF": Mute(ZoneId.ZONE2, False),
}


def parse(line: str) -> Message:
    line = line.replace("\x00", "").replace("\n", "").strip()
    if line in _SIMPLE:
        return _SIMPLE[line]
    if line.startswith("MV"):
        return _volume(ZoneId.MAIN, line[2:], line)
    if line.startswith("SI") and len(line) > 2:
        return Input(ZoneId.MAIN, CODE_TO_INPUT.get(line[2:]))
    if line.startswith("MS") and len(line) > 2 and not line.startswith("MSQUICK"):
        return SurroundMode(line[2:])
    if line.startswith("CV"):
        return _channel_level(line)
    if line.startswith(_ROOM_EQ_PREFIX):
        value = line[len(_ROOM_EQ_PREFIX) :].strip()
        return RoomEq(value) if value not in ("", "?") else Unknown(line)
    if line.startswith("Z2") and len(line) > 2:
        rest = line[2:]
        if rest[0].isdigit():
            return _volume(ZoneId.ZONE2, rest, line)
        if rest.startswith(("MU", "CV")):
            return Unknown(line)
        if rest in CODE_TO_INPUT:
            return Input(ZoneId.ZONE2, CODE_TO_INPUT[rest])
        if rest[0].isalpha():
            return Input(ZoneId.ZONE2, None)
    return Unknown(line)


def _volume(zone: ZoneId, digits: str, line: str) -> Message:
    """`MVMAX 98` and anything else that isn't 2 digits (+ an optional 5) is Unknown. Zone 2's
    3-digit half step isn't in the document (ambiguity 8); parsed defensively."""
    match = _LEVEL.match(digits)
    if match is None:
        return Unknown(line)
    nn, half = int(match[1]), bool(match[2])
    if nn == 99:
        return Volume(zone, None) if not half else Unknown(line)
    level = (nn - 80) * 2 + half
    lo, hi = LEVEL_RANGE[zone]
    if not lo <= level <= hi:
        return Unknown(line)
    return Volume(zone, level)


def _channel_level(line: str) -> Message:
    """`CVEND` (later models' end marker), `CVFL UP` and levels outside the range are
    Unknown; `00` is only the subwoofer's "off"."""
    match = _CHANNEL_LEVEL.match(line)
    if match is None:
        return Unknown(line)
    channel, nn, half = match[1], int(match[2]), bool(match[3])
    if nn == 0 and not half:
        return ChannelLevel(channel, None) if channel == "SW" else Unknown(line)
    level = (nn - 50) * 2 + half
    lo, hi = CHANNEL_RANGE
    if not lo <= level <= hi:
        return Unknown(line)
    return ChannelLevel(channel, level)
