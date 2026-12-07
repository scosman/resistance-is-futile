import pytest
from hypothesis import given
from hypothesis import strategies as st

from stereo.amp.model import ZoneId, db_to_level
from stereo.config import SOFTWARE_ROOT, load_config
from stereo.serial.protocol import (
    CHANNEL_RANGE,
    CHANNELS,
    INPUTS,
    LEVEL_RANGE,
    ROOM_EQ,
    ROOM_EQ_QUERY,
    SETTABLE_MODES,
    ChannelLevel,
    Input,
    Mute,
    Power,
    RoomEq,
    SurroundMode,
    Unknown,
    Volume,
    ZonePower,
    encode_channel_level,
    encode_input,
    encode_level,
    encode_mode,
    encode_power,
    encode_query,
    encode_room_eq,
    encode_zone_power,
    mode_reported,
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
    assert [encode_query(q) for q in ("PW", "ZM", "MV", "SI", "Z2", "MU", "MS", "CV")] == [
        "PW?",
        "ZM?",
        "MV?",
        "SI?",
        "Z2?",
        "MU?",
        "MS?",
        "CV?",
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
        ("MSSTEREO", SurroundMode("STEREO")),
        ("MS5CH STEREO", SurroundMode("5CH STEREO")),
        ("MS7CH STEREO", SurroundMode("7CH STEREO")),
        ("MSDOLBY PL2 M", SurroundMode("DOLBY PL2 M")),
        ("MSQUICK0", Unknown("MSQUICK0")),
        ("MSQUICK1", Unknown("MSQUICK1")),
        ("MS", Unknown("MS")),
        ("CVFL 50", ChannelLevel("FL", 0)),
        ("CVFR 62", ChannelLevel("FR", 24)),
        ("CVC 505", ChannelLevel("C", 1)),
        ("CVSL 38", ChannelLevel("SL", -24)),
        ("CVSR 445", ChannelLevel("SR", -11)),
        ("CVSW 00", ChannelLevel("SW", None)),
        ("CVSW 50", ChannelLevel("SW", 0)),
        ("CVSBL 44", ChannelLevel("SBL", -12)),
        ("CVSBR 56", ChannelLevel("SBR", 12)),
        ("CVSB 50", ChannelLevel("SB", 0)),
        ("CVFL 00", Unknown("CVFL 00")),
        ("CVSW 005", Unknown("CVSW 005")),
        ("CVFL 37", Unknown("CVFL 37")),
        ("CVFL 625", Unknown("CVFL 625")),
        ("CVFL50", Unknown("CVFL50")),
        ("CVFL UP", Unknown("CVFL UP")),
        ("CVEND", Unknown("CVEND")),
        ("CVXX 50", Unknown("CVXX 50")),
        ("PSROOM EQ:OFF", RoomEq("OFF")),
        ("PSROOM EQ:AUDYSSEY", RoomEq("AUDYSSEY")),
        ("PSROOM EQ:BYP.LR ", RoomEq("BYP.LR")),
        ("PSROOM EQ: ?", Unknown("PSROOM EQ: ?")),
        ("PSROOM EQ:", Unknown("PSROOM EQ:")),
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


@pytest.mark.parametrize("name", ["option1.toml", "all_denon.toml", "live.toml"])
def test_inputs_cover_config(name: str) -> None:
    cfg = load_config(SOFTWARE_ROOT / "config" / name)
    for zone, z in cfg.amp.zones.items():
        assert z.airplay_input in INPUTS[zone]
    for zone in cfg.record_player.zones:
        assert cfg.record_player.input in INPUTS[zone]


def test_encode_mode() -> None:
    assert encode_mode("7CH STEREO") == "MS7CH STEREO"
    assert encode_mode("STEREO") == "MSSTEREO"
    assert encode_mode("PURE DIRECT") == "MSPURE DIRECT"
    for name in ("5CH STEREO", "stereo", "QUICK1", ""):
        with pytest.raises(ValueError, match="not a surround mode"):
            encode_mode(name)


@pytest.mark.parametrize(
    ("channel", "db", "cmd"),
    [
        ("SL", -12.0, "CVSL 38"),
        ("SL", -5.5, "CVSL 445"),
        ("SR", -6.0, "CVSR 44"),
        ("FL", 0.0, "CVFL 50"),
        ("C", 0.5, "CVC 505"),
        ("SBR", 11.5, "CVSBR 615"),
        ("FR", 12.0, "CVFR 62"),
    ],
)
def test_encode_channel_level(channel: str, db: float, cmd: str) -> None:
    assert encode_channel_level(channel, db_to_level(db)) == cmd


@pytest.mark.parametrize(("channel", "db"), [("SL", -12.5), ("FL", 12.5), ("SB", 0.0), ("X", 0)])
def test_encode_channel_level_out_of_range_or_unknown_raises(channel: str, db: float) -> None:
    with pytest.raises(ValueError):
        encode_channel_level(channel, db_to_level(db))


@given(st.sampled_from(CHANNELS), st.integers(*CHANNEL_RANGE))
def test_roundtrip_channel_levels(channel: str, level: int) -> None:
    assert parse(encode_channel_level(channel, level)) == ChannelLevel(channel, level)


def test_room_eq() -> None:
    assert ROOM_EQ_QUERY == "PSROOM EQ: ?"
    for value in ROOM_EQ:
        assert parse(encode_room_eq(value)) == RoomEq(value)
    with pytest.raises(ValueError, match="Room EQ"):
        encode_room_eq("ON")


def test_mode_reported() -> None:
    assert mode_reported("7CH STEREO", "5CH STEREO")  # SB amps on Zone 2
    assert mode_reported("7CH STEREO", "7CH STEREO")
    assert not mode_reported("7CH STEREO", "STEREO")
    assert mode_reported("STEREO", "STEREO")
    assert not mode_reported("STEREO", "5CH STEREO")
    assert not mode_reported("STEREO", None)
    assert all(mode_reported(mode, parse(encode_mode(mode)).name) for mode in SETTABLE_MODES)
