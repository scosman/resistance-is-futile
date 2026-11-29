from pathlib import Path

import pytest

from irtx.codes import (
    CodeFileError,
    bundled_codes_path,
    dump_codes,
    frame_from_pronto,
    load_codes,
    save_codes,
)
from irtx.model import IrFrame
from tests.fakes import frame

# NEC-style header: 0x6d = 109 -> 26.3 us units (38 kHz); 2 once pairs, no repeat pairs.
PRONTO = "0000 006d 0002 0000 0156 00ab 0015 0f14"
DENON_NAMES = {
    "power_on",
    "power_off",
    "input_phono",
    "input_aux",
    "zone2_on",
    "zone2_off",
    "volume_up",
    "volume_down",
}


def test_save_and_load_round_trip(tmp_path: Path) -> None:
    codes = {
        "volume_up": frame(*range(1, 30)),
        "odd name.x": frame(100, carrier_hz=0, duty_cycle=33),
        "vol\U0001f50a": frame(5),
    }
    path = tmp_path / "codes.toml"
    save_codes(path, codes, header="test codes\nsecond line")
    text = path.read_text(encoding="utf-8")
    assert text.startswith("# test codes\n# second line\n\n[volume_up]\n")
    assert '["odd name.x"]' in text
    assert load_codes(path) == codes


def test_dump_without_header() -> None:
    assert dump_codes({"a": frame(1)}) == "[a]\ncarrier_hz = 38000\ntimings = [\n    1,\n]\n"


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("a = 1", "'a' must be a table"),
        ("[a]\ncarrier_hz = 38000", "needs carrier_hz and timings"),
        ("[a]\ncarrier_hz = 38000\ntimings = [1]\nextra = 2", "unknown keys"),
        ("[a]\ncarrier_hz = 38000\ntimings = [1, 2]", "code 'a': .*odd count"),
        ("[a]\ncarrier_hz = 38000\ntimings = 5", "code 'a'"),
        ("[a", "codes.toml"),
    ],
)
def test_load_rejects_bad_entries(tmp_path: Path, body: str, message: str) -> None:
    path = tmp_path / "codes.toml"
    path.write_text(body)
    with pytest.raises(CodeFileError, match=message):
        load_codes(path)


def test_load_missing_file(tmp_path: Path) -> None:
    with pytest.raises(CodeFileError, match=r"missing\.toml"):
        load_codes(tmp_path / "missing.toml")


def test_frame_from_pronto_scales_and_drops_lead_out() -> None:
    f = frame_from_pronto(PRONTO)
    assert f.carrier_hz == 38_029
    unit = 109 * 0.241246
    assert f.timings == (round(0x156 * unit), round(0xAB * unit), round(0x15 * unit))
    assert f.timings == (8993, 4497, 552)


def test_frame_from_pronto_uses_repeat_part_when_no_once_part() -> None:
    assert frame_from_pronto("0000 006d 0000 0001 0015 0040").timings == (552,)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("0100 006d 0001 0000 0015 0040", "learned-raw"),
        ("0000 006d", "learned-raw"),
        ("0000 006d 0002 0000 0015 0040", "does not match"),
        ("0000 0000 0001 0000 0015 0040", "does not match"),
        ("0000 zz", "invalid Pronto hex"),
    ],
)
def test_frame_from_pronto_rejects(text: str, message: str) -> None:
    with pytest.raises(CodeFileError, match=message):
        frame_from_pronto(text)


def test_bundled_denon_codes() -> None:
    codes = load_codes(bundled_codes_path())
    assert set(codes) == DENON_NAMES
    for code in codes.values():
        assert isinstance(code, IrFrame)
        assert code.carrier_hz == 38_029
        assert code.duty_cycle is None
        assert 90 <= len(code.timings) <= 160
        assert code.duration_us < 300_000  # fits a single 500 ms LIRC write
    assert codes["volume_up"] != codes["volume_down"]
