from stereo.amp.model import ZoneId
from stereo.ir.codec import Denon15
from stereo.ir.codes import (
    CODES,
    INPUTS,
    MAIN_INPUTS,
    PRESET_CMDS,
    ZONE2_INPUTS,
    ZONE_CMDS,
    Cmd,
)


def test_every_command_has_a_code() -> None:
    assert set(CODES) == set(Cmd)


def test_codes_are_distinct_across_commands_and_inputs() -> None:
    every = [*CODES.values(), *MAIN_INPUTS.values(), *ZONE2_INPUTS.values()]
    assert len(set(every)) == len(every)


def test_spot_check_against_code_table() -> None:
    assert CODES[Cmd.POWER_ON] == Denon15(2, 225)
    assert CODES[Cmd.ZONE2_VOL_UP] == Denon15(12, 141)
    assert CODES[Cmd.MAIN_PRESET_M40] == Denon15(12, 134)
    assert CODES[Cmd.MUTE_TOGGLE] == Denon15(2, 240)
    assert MAIN_INPUTS["phono"] == Denon15(2, 195)
    assert MAIN_INPUTS["dvd"] == Denon15(2, 227)
    assert ZONE2_INPUTS["cd"] == Denon15(12, 144)


def test_config_inputs_exist() -> None:
    # common.toml / all_denon.toml: main dvd or cd, Zone 2 cd, record player phono.
    assert {"dvd", "cd", "phono"} <= set(MAIN_INPUTS)
    assert "cd" in ZONE2_INPUTS


def test_preset_levels_are_half_db() -> None:
    for zone in ZoneId:
        assert set(PRESET_CMDS[zone]) == {0, -40, -80}
    assert PRESET_CMDS[ZoneId.MAIN][-80] is Cmd.MAIN_PRESET_M40
    assert PRESET_CMDS[ZoneId.ZONE2][-40] is Cmd.ZONE2_PRESET_M20


def test_zone_tables_cover_both_zones() -> None:
    assert set(ZONE_CMDS) == set(INPUTS) == set(ZoneId)
    assert ZONE_CMDS[ZoneId.ZONE2].vol_down is Cmd.ZONE2_VOL_DOWN
    assert ZONE_CMDS[ZoneId.MAIN].on is Cmd.MAIN_ON


def test_cmd_values_are_their_names() -> None:
    assert all(cmd.value == cmd.name for cmd in Cmd)
