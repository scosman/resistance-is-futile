"""Named Denon AVR-888 IR commands.

From specs/projects/ir_poc/research/architecture-unknowns/denon-ir-codes/code-table.md. The
volume presets (12-131..137) come from sibling models' docs; the 2026-11-29 bench test
confirmed -20/-40 dB work on the 888 in both zones (stereo_v2/docs/bench_ir_presets.md).
"""

from dataclasses import dataclass
from enum import StrEnum

from stereo.amp.model import Level, ZoneId
from stereo.ir.codec import Code, Denon15

DENON_TOP_DB = 18.0
"""Highest level the AVR-888 displays, for both zones."""


class Cmd(StrEnum):
    POWER_ON = "POWER_ON"
    POWER_OFF = "POWER_OFF"
    MAIN_ON = "MAIN_ON"
    MAIN_OFF = "MAIN_OFF"
    ZONE2_ON = "ZONE2_ON"
    ZONE2_OFF = "ZONE2_OFF"
    MAIN_VOL_UP = "MAIN_VOL_UP"
    MAIN_VOL_DOWN = "MAIN_VOL_DOWN"
    ZONE2_VOL_UP = "ZONE2_VOL_UP"
    ZONE2_VOL_DOWN = "ZONE2_VOL_DOWN"
    MAIN_PRESET_0 = "MAIN_PRESET_0"
    MAIN_PRESET_M20 = "MAIN_PRESET_M20"
    MAIN_PRESET_M40 = "MAIN_PRESET_M40"
    ZONE2_PRESET_0 = "ZONE2_PRESET_0"
    ZONE2_PRESET_M20 = "ZONE2_PRESET_M20"
    ZONE2_PRESET_M40 = "ZONE2_PRESET_M40"
    MUTE_TOGGLE = "MUTE_TOGGLE"


CODES: dict[Cmd, Code] = {
    Cmd.POWER_ON: Denon15(2, 225),
    Cmd.POWER_OFF: Denon15(2, 226),
    Cmd.MAIN_ON: Denon15(2, 121),
    Cmd.MAIN_OFF: Denon15(2, 122),
    Cmd.ZONE2_ON: Denon15(2, 123),
    Cmd.ZONE2_OFF: Denon15(2, 124),
    Cmd.MAIN_VOL_UP: Denon15(2, 241),
    Cmd.MAIN_VOL_DOWN: Denon15(2, 242),
    Cmd.ZONE2_VOL_UP: Denon15(12, 141),
    Cmd.ZONE2_VOL_DOWN: Denon15(12, 142),
    Cmd.MAIN_PRESET_0: Denon15(12, 131),
    Cmd.MAIN_PRESET_M20: Denon15(12, 133),
    Cmd.MAIN_PRESET_M40: Denon15(12, 134),
    Cmd.ZONE2_PRESET_0: Denon15(12, 135),
    Cmd.ZONE2_PRESET_M20: Denon15(12, 136),
    Cmd.ZONE2_PRESET_M40: Denon15(12, 137),
    Cmd.MUTE_TOGGLE: Denon15(2, 240),
}

# Input codes select a source name; which jack it plays is the amp's Input Assign setting.
MAIN_INPUTS: dict[str, Code] = {
    "phono": Denon15(2, 195),
    "cd": Denon15(2, 196),
    "tuner": Denon15(2, 197),
    "aux": Denon15(2, 198),
    "sat": Denon15(2, 200),
    "tv": Denon15(2, 201),
    "hdp": Denon15(2, 202),
    "vaux": Denon15(2, 204),
    "vcr": Denon15(2, 205),
    "dvr": Denon15(2, 206),
    "tape": Denon15(2, 210),
    "dvd": Denon15(2, 227),
}

# Zone 2 can't play the optical or coaxial inputs (owner's manual).
ZONE2_INPUTS: dict[str, Code] = {
    "sat": Denon15(12, 138),
    "phono": Denon15(12, 143),
    "cd": Denon15(12, 144),
    "tuner": Denon15(12, 145),
    "hdp": Denon15(12, 146),
    "vaux": Denon15(12, 147),
    "vcr": Denon15(12, 148),
    "aux": Denon15(12, 152),
    "dvr": Denon15(12, 153),
    "tv": Denon15(12, 155),
    "tape": Denon15(12, 156),
    "dvd": Denon15(12, 190),
}

INPUTS: dict[ZoneId, dict[str, Code]] = {ZoneId.MAIN: MAIN_INPUTS, ZoneId.ZONE2: ZONE2_INPUTS}

PRESET_CMDS: dict[ZoneId, dict[Level, Cmd]] = {
    ZoneId.MAIN: {0: Cmd.MAIN_PRESET_0, -40: Cmd.MAIN_PRESET_M20, -80: Cmd.MAIN_PRESET_M40},
    ZoneId.ZONE2: {0: Cmd.ZONE2_PRESET_0, -40: Cmd.ZONE2_PRESET_M20, -80: Cmd.ZONE2_PRESET_M40},
}


@dataclass(frozen=True)
class ZoneCmds:
    on: Cmd
    off: Cmd
    vol_up: Cmd
    vol_down: Cmd


ZONE_CMDS: dict[ZoneId, ZoneCmds] = {
    ZoneId.MAIN: ZoneCmds(Cmd.MAIN_ON, Cmd.MAIN_OFF, Cmd.MAIN_VOL_UP, Cmd.MAIN_VOL_DOWN),
    ZoneId.ZONE2: ZoneCmds(Cmd.ZONE2_ON, Cmd.ZONE2_OFF, Cmd.ZONE2_VOL_UP, Cmd.ZONE2_VOL_DOWN),
}
