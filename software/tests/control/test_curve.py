import pytest
from amp.rig import option1_config_data
from hypothesis import given
from hypothesis import strategies as st

from stereo.config import validate_config
from stereo.control.curve import VolumeCurve

CFG = validate_config(option1_config_data(), "option1")
MAIN = VolumeCurve.for_zone(CFG.amp.zones["main"])  # -67.5 .. -7.5 dB, 0.5 dB steps
ZONE2 = VolumeCurve.for_zone(CFG.amp.zones["zone2"])  # -70 .. -19 dB, 1 dB steps
CURVES = [MAIN, ZONE2]
airplay = st.one_of(st.floats(-40, 10), st.just(-144.0))


def test_endpoints() -> None:
    assert MAIN.from_airplay(-30.0) == -135
    assert MAIN.from_airplay(0.0) == -15
    assert MAIN.from_airplay(-15.0) == -75
    assert ZONE2.from_airplay(-30.0) == -140
    assert ZONE2.from_airplay(0.0) == -38


def test_mute_and_out_of_range() -> None:
    assert MAIN.from_airplay(-144.0) == MAIN.min_level
    assert MAIN.from_airplay(-31.0) == MAIN.min_level
    assert MAIN.from_airplay(3.0) == MAIN.cap_level


def test_nan_is_rejected() -> None:
    with pytest.raises(ValueError, match="NaN"):
        MAIN.from_airplay(float("nan"))


def test_quantized_to_the_step_ties_toward_quieter() -> None:
    # Zone 2 spans 102 half-dB over 30 AirPlay dB: -29.5 → -138.3 → nearest whole dB -138.
    assert ZONE2.from_airplay(-29.5) == -138
    assert ZONE2.clamp(-137) == -138  # a tie between -138 and -136
    assert MAIN.clamp(-75) == -75
    assert MAIN.clamp(0) == MAIN.cap_level
    assert ZONE2.clamp(-500) == ZONE2.min_level


def test_pct() -> None:
    assert MAIN.from_pct(0) == MAIN.min_level
    assert MAIN.from_pct(100) == MAIN.cap_level
    assert MAIN.from_pct(50) == MAIN.from_airplay(-15.0)
    assert MAIN.to_pct(MAIN.min_level) == 0
    assert MAIN.to_pct(MAIN.cap_level) == 100
    assert MAIN.to_pct(-200) == 0 and MAIN.to_pct(30) == 100


@pytest.mark.parametrize("curve", CURVES)
def test_pct_round_trip_on_every_level(curve: VolumeCurve) -> None:
    for level in range(curve.min_level, curve.cap_level + 1, curve.step):
        assert curve.from_pct(curve.to_pct(level)) == level


def test_option1_offset() -> None:
    assert ZONE2.offset(MAIN.cap_level, -11.5) == ZONE2.cap_level
    assert ZONE2.offset(MAIN.min_level, -11.5) == ZONE2.min_level
    assert ZONE2.offset(-75, -11.5) == -98
    assert ZONE2.offset(-60, -11.5) == -84  # -83 is between whole dB: quieter
    assert ZONE2.offset(MAIN.cap_level, +20.0) == ZONE2.cap_level  # never above the cap


def test_bad_curves() -> None:
    with pytest.raises(ValueError):
        VolumeCurve(-10, -20, 1)
    with pytest.raises(ValueError):
        VolumeCurve(-139, -38, 2)


@given(st.sampled_from(CURVES), airplay, airplay)
def test_monotonic_and_bounded(curve: VolumeCurve, a: float, b: float) -> None:
    la, lb = curve.from_airplay(a), curve.from_airplay(b)
    for level in (la, lb):
        assert curve.min_level <= level <= curve.cap_level
        assert level % curve.step == 0
    if a <= b:
        assert la <= lb


@given(st.integers(-200, 60), st.floats(-30, 30))
def test_offset_bounded(level: int, offset_db: float) -> None:
    result = ZONE2.offset(level, offset_db)
    assert ZONE2.min_level <= result <= ZONE2.cap_level and result % 2 == 0
