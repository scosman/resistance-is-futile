import pytest
from hypothesis import given
from hypothesis import strategies as st

from stereo.amp.model import ZoneId, db_to_level
from stereo.config import SOFTWARE_ROOT, load_config
from stereo.serial.protocol import (
    INPUTS,
    LEVEL_RANGE,
    Input,
    Mute,
    Power,
    Unknown,
    Volume,
    ZonePower,
    encode_input,
    encode_level,
    encode_power,
    encode_query,
    encode_zone_power,
    parse,
)

MAIN, ZONE2 = ZoneId.MAIN, ZoneId.ZONE2


@pytest.mark.parametrize(
    ("db", "cmd"),
    [
        (-80.0, "MV00"),
        (-79.5, "MV005"),
        (-34.5, "MV455"),
        (-40.0, "MV40"),
        (0.0, "MV80"),
        (0.5, "MV805"),
        (18.0, "MV98"),
    ],
)
def test_encode_main_levels(db: float, cmd: str) -> None:
    assert encode_level(MAIN, db_to_level(db)) == cmd


@pytest.mark.parametrize(("db", "cmd"), [(-70.0, "Z210"), (-40.0, "Z240"), (18.0, "Z298")])
def test_encode_zone2_levels(db: float, cmd: str) -> None:
    assert encode_level(ZONE2, db_to_level(db)) == cmd


@pytest.mark.parametrize(
    ("zone", "db"), [(MAIN, -80.5), (MAIN, 18.5), (ZONE2, -40.5), (ZONE2, -71.0), (ZONE2, 19.0)]
)
def test_encode_level_out_of_range_or_off_grid_raises(zone: ZoneId, db: float) -> None:
    with pytest.raises(ValueError):
        encode_level(zone, db_to_level(db))


def test_encode_power_input_query() -> None:
    assert (encode_power(True), encode_power(False)) == ("PWON", "PWSTANDBY")
    assert [encode_zone_power(z, on) for z in (MAIN, ZONE2) for on in (True, False)] == [
        "ZMON",
        "ZMOFF",
        "Z2ON",
        "Z2OFF",
    ]
    assert encode_input(MAIN, "cd") == "SICD"
    assert encode_input(MAIN, "tv") == "SITV/CBL"
    assert encode_input(ZONE2, "vaux") == "Z2V.AUX"
    with pytest.raises(ValueError, match="hdp"):
        encode_input(MAIN, "hdp")
    assert [encode_query(q) for q in ("PW", "ZM", "MV", "SI", "Z2", "MU")] == [
        "PW?",
        "ZM?",
        "MV?",
        "SI?",
        "Z2?",
        "MU?",
    ]


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("PWON", Power(True)),
        ("PWSTANDBY", Power(False)),
        ("ZMON", ZonePower(MAIN, True)),
        ("ZMOFF", ZonePower(MAIN, False)),
        ("MV455", Volume(MAIN, -69)),
        ("MV80", Volume(MAIN, 0)),
        ("MV00", Volume(MAIN, -160)),
        ("MV98", Volume(MAIN, 36)),
        ("MV99", Volume(MAIN, None)),
        ("MVMAX 98", Unknown("MVMAX 98")),
        ("MVMAX98", Unknown("MVMAX98")),
        ("MV4", Unknown("MV4")),
        ("MV456", Unknown("MV456")),
        ("MVUP", Unknown("MVUP")),
        ("MUON", Mute(MAIN, True)),
        ("MUOFF", Mute(MAIN, False)),
        ("SICD", Input(MAIN, "cd")),
        ("SITV/CBL", Input(MAIN, "tv")),
        ("SIV.AUX", Input(MAIN, "vaux")),
        ("SIXM", Input(MAIN, None)),
        ("Z2ON", ZonePower(ZONE2, True)),
        ("Z2OFF", ZonePower(ZONE2, False)),
        ("Z240", Volume(ZONE2, -80)),
        ("Z210", Volume(ZONE2, -140)),
        ("Z298", Volume(ZONE2, 36)),
        ("Z299", Volume(ZONE2, None)),
        ("Z2405", Volume(ZONE2, -79)),
        ("Z205", Unknown("Z205")),
        ("Z2CD", Input(ZONE2, "cd")),
        ("Z2PHONO", Input(ZONE2, "phono")),
        ("Z2SOURCE", Input(ZONE2, None)),
        ("Z2MUON", Mute(ZONE2, True)),
        ("Z2MUOFF", Mute(ZONE2, False)),
        ("Z2CVFL 50", Unknown("Z2CVFL 50")),
        ("PSFRONT A", Unknown("PSFRONT A")),
        ("MSSTEREO", Unknown("MSSTEREO")),
        ("CVFL 50", Unknown("CVFL 50")),
        ("SVDVD", Unknown("SVDVD")),
        ("\x00PWON\n", Power(True)),
        ("MV4\x0055", Volume(MAIN, -69)),
        ("  ZMON ", ZonePower(MAIN, True)),
        ("", Unknown("")),
        ("\x00\x00", Unknown("")),
        ("SI", Unknown("SI")),
        ("Z2", Unknown("Z2")),
    ],
)
def test_parse_table(line: str, message: object) -> None:
    assert parse(line) == message


@given(st.data())
def test_roundtrip_levels(data: st.DataObject) -> None:
    zone = data.draw(st.sampled_from(list(ZoneId)))
    lo, hi = LEVEL_RANGE[zone]
    step = 2 if zone == ZONE2 else 1
    level = data.draw(st.integers(lo // step, hi // step)) * step
    assert parse(encode_level(zone, level)) == Volume(zone, level)


@pytest.mark.parametrize("name", ["option1.toml", "option2.toml", "live.toml"])
def test_inputs_cover_config(name: str) -> None:
    cfg = load_config(SOFTWARE_ROOT / "config" / name)
    for zone, z in cfg.amp.zones.items():
        assert z.airplay_input in INPUTS[zone]
    for zone in cfg.record_player.zones:
        assert cfg.record_player.input in INPUTS[zone]
