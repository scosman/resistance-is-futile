import random
import re
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from stereo.ir.codec import (
    DENON_CARRIER_HZ,
    DENON_LEAD_OUT_US,
    DENONK_CARRIER_HZ,
    DENONK_LEAD_OUT_US,
    Code,
    DecodeError,
    Denon15,
    DenonK,
    carrier_for,
    chunk,
    decode,
    decode_presses,
    denonk_bytes,
    encode_frame15,
    encode_press,
    from_pronto,
    press_with_gap,
)
from stereo.ir.codes import CODES, INPUTS

FIXTURE = Path(__file__).parents[1] / "fixtures" / "stereo_ir_pronto.yaml"

denon15_codes = st.builds(Denon15, st.integers(0, 31), st.integers(0, 255))
denonk_codes = st.builds(DenonK, st.integers(0, 15), st.integers(0, 15), st.integers(0, 4095))
any_code = st.one_of(denon15_codes, denonk_codes)


def pronto_captures() -> list[tuple[str, str]]:
    """(switch name + action, Pronto data) for each capture in the fixture."""
    captures = []
    name = ""
    for line in FIXTURE.read_text().splitlines():
        if match := re.search(r'name: "(\w+)"', line):
            name = match[1]
        elif match := re.search(r"(turn_\w+_action)", line):
            action = match[1]
        elif match := re.search(r'data: "([0-9a-f ]+)"', line):
            captures.append((f"{name}.{action}", match[1]))
    return captures


CAPTURE_CODES = {
    "DenonOnOffIrBlaster.turn_on_action": Denon15(2, 225),
    "DenonOnOffIrBlaster.turn_off_action": Denon15(2, 226),
    "DenonInputPhonoIrBlaster.turn_on_action": Denon15(2, 195),
    "DenonInputAuxIrBlaster.turn_on_action": Denon15(2, 198),
    "DenonZone2OnIrBlaster.turn_on_action": Denon15(2, 123),
    "DenonZone2OffIrBlaster.turn_on_action": Denon15(2, 124),
    "DenonVolUpIrBlaster.turn_on_action": Denon15(2, 241),
    "DenonVolDownIrBlaster.turn_on_action": Denon15(2, 242),
}


# --- golden ---------------------------------------------------------------------------------


def test_fixture_has_every_capture() -> None:
    assert [name for name, _ in pronto_captures()] == list(CAPTURE_CODES)


@pytest.mark.parametrize(("name", "pronto"), pronto_captures())
def test_pronto_captures_decode(name: str, pronto: str) -> None:
    assert decode(from_pronto(pronto), strict=False) == [CAPTURE_CODES[name]]


def test_pronto_captures_have_glitched_frames() -> None:
    power_on = dict(pronto_captures())["DenonOnOffIrBlaster.turn_on_action"]
    with pytest.raises(DecodeError, match="durations"):
        decode(from_pronto(power_on))


def test_frame15_matches_worked_example() -> None:
    # protocol-encoding.md, "Worked example: 02-225 POWER ON", frame 1.
    expected = [264, 792, 264, 1848, 264, 792, 264, 792, 264, 792]
    expected += [264, 1848, 264, 792, 264, 792, 264, 792, 264, 792, 264, 1848, 264, 1848]
    expected += [264, 1848, 264, 792, 264, 792, 264, 43560]
    signed = [v if i % 2 == 0 else -v for i, v in enumerate(expected)]
    assert encode_frame15(2, 225, inverted=False) == signed


def test_research_pronto_decodes() -> None:
    # protocol-encoding.md: the generated N + I Pronto for 02-225.
    pronto = (
        "0000 006D 0000 0020 000A 001E 000A 0046 000A 001E 000A 001E 000A 001E 000A 0046 000A "
        "001E 000A 001E 000A 001E 000A 001E 000A 0046 000A 0046 000A 0046 000A 001E 000A 001E "
        "000A 0679 000A 001E 000A 0046 000A 001E 000A 001E 000A 001E 000A 001E 000A 0046 000A "
        "0046 000A 0046 000A 0046 000A 001E 000A 001E 000A 001E 000A 0046 000A 0046 000A 0679"
    )
    assert decode(from_pronto(pronto)) == [Denon15(2, 225)]


@pytest.mark.parametrize(
    ("func", "expected"),
    [(292, "54 32 40 41 12 13"), (293, "54 32 40 51 12 03"), (294, "54 32 40 61 12 33")],
)
def test_denonk_bytes_match_denon_doc(func: int, expected: str) -> None:
    assert denonk_bytes(DenonK(4, 1, func)).hex(" ") == expected


# --- encoding -------------------------------------------------------------------------------


def test_denon15_press_is_normal_inverted_normal() -> None:
    press = encode_press(Denon15(2, 225))
    assert len(press) == 96
    normal = encode_frame15(2, 225, inverted=False)
    assert press == normal + encode_frame15(2, 225, inverted=True) + normal


def test_inverted_frame_complements_function_and_frame_bits_only() -> None:
    normal, inverted = encode_frame15(2, 225, False), encode_frame15(2, 225, True)
    bits = (
        [(-space > 1000) for space in normal[1:30:2]],
        [(-space > 1000) for space in inverted[1:30:2]],
    )
    assert bits[0][:5] == bits[1][:5]  # device unchanged
    assert all(a != b for a, b in zip(bits[0][5:], bits[1][5:], strict=True))


def test_denonk_press_is_one_frame_with_header() -> None:
    press = encode_press(DenonK(4, 1, 292))
    assert len(press) == 100
    assert press[:2] == [3456, -1728]
    assert press[-2:] == [432, -DENONK_LEAD_OUT_US]


def test_carriers() -> None:
    assert carrier_for(Denon15(2, 225)) == DENON_CARRIER_HZ == 38_000
    assert carrier_for(DenonK(4, 1, 292)) == DENONK_CARRIER_HZ == 37_000


@pytest.mark.parametrize("code", [Denon15(2, 241), DenonK(4, 1, 372)])
@pytest.mark.parametrize("gap_ms", [0, 20, 300])
def test_press_with_gap_only_stretches_the_last_space(code: Code, gap_ms: int) -> None:
    plain, gapped = encode_press(code), press_with_gap(code, gap_ms)
    assert gapped[:-1] == plain[:-1]
    assert gapped[-1] == -max(-plain[-1], gap_ms * 1000)
    assert -gapped[-1] >= gap_ms * 1000


def test_chunk_repeats_the_gapped_press() -> None:
    assert chunk(Denon15(2, 241), 3, 300) == press_with_gap(Denon15(2, 241), 300) * 3
    assert len(chunk(Denon15(2, 241), 4, 300)) == 384


def test_chunk_rejects_no_presses() -> None:
    with pytest.raises(ValueError, match="presses"):
        chunk(Denon15(2, 241), 0, 300)


@pytest.mark.parametrize(
    "build", [lambda: Denon15(32, 0), lambda: Denon15(0, 256), lambda: Denon15(-1, 0)]
)
def test_denon15_range_checked(build) -> None:
    with pytest.raises(ValueError, match="must be in"):
        build()


@pytest.mark.parametrize(
    "build", [lambda: DenonK(16, 1, 0), lambda: DenonK(4, 16, 0), lambda: DenonK(4, 1, 4096)]
)
def test_denonk_range_checked(build) -> None:
    with pytest.raises(ValueError, match="must be in"):
        build()


def test_code_strings() -> None:
    assert str(Denon15(2, 225)) == "02-225"
    assert str(Denon15(12, 41)) == "12-041"
    assert str(DenonK(4, 1, 292)) == "4.1.292"


# --- round trips ----------------------------------------------------------------------------


def table_codes() -> list[Code]:
    return [*CODES.values(), *(code for inputs in INPUTS.values() for code in inputs.values())]


@pytest.mark.parametrize("code", table_codes(), ids=str)
def test_table_codes_round_trip(code: Code) -> None:
    assert decode(encode_press(code)) == [code]
    assert decode(chunk(code, 4, 300)) == [code] * 4


@given(any_code)
def test_any_code_round_trips(code: Code) -> None:
    assert decode(encode_press(code)) == [code]


@given(any_code, st.integers(1, 6), st.integers(0, 500))
def test_chunk_round_trips(code: Code, presses: int, gap_ms: int) -> None:
    assert decode(chunk(code, presses, gap_ms)) == [code] * presses


@given(st.lists(st.tuples(any_code, st.integers(0, 400)), min_size=1, max_size=5))
def test_mixed_sequences_round_trip(presses: list[tuple[Code, int]]) -> None:
    timings = [t for code, gap in presses for t in press_with_gap(code, gap)]
    assert decode(timings) == [code for code, _ in presses]


@given(any_code, st.randoms(use_true_random=False))
def test_decode_tolerates_jitter(code: Code, rng: random.Random) -> None:
    jittered = [round(t * rng.uniform(0.75, 1.25)) for t in encode_press(code)]
    assert decode(jittered) == [code]


def test_press_offsets() -> None:
    timings = chunk(Denon15(2, 241), 2, 300)
    first, second = decode_presses(timings)
    press_us = sum(abs(t) for t in press_with_gap(Denon15(2, 241), 300))
    assert first.start_us == 0
    assert first.end_us == sum(abs(t) for t in encode_press(Denon15(2, 241))) - DENON_LEAD_OUT_US
    assert second.start_us == press_us
    assert second.start_us - first.end_us == 300_000


def test_held_frames_collapse_into_one_press() -> None:
    normal = encode_frame15(2, 225, False)
    inverted = encode_frame15(2, 225, True)
    assert decode(normal + inverted + normal + inverted + normal) == [Denon15(2, 225)]


def test_normal_after_normal_starts_a_new_press() -> None:
    press = encode_press(Denon15(2, 241))
    assert decode(press + press) == [Denon15(2, 241)] * 2


def test_normalises_zeros_merged_spaces_and_leading_idle() -> None:
    press = encode_press(Denon15(2, 241))
    split_lead_out = [*press[:-1], -20_000, -(abs(press[-1]) - 20_000)]
    assert decode([-5000, 0, *split_lead_out, 0]) == [Denon15(2, 241)]


def test_trailing_lead_out_optional() -> None:
    assert decode(encode_press(Denon15(2, 241))[:-1]) == [Denon15(2, 241)]
    assert decode([*encode_press(Denon15(2, 241))[:-1], -500]) == [Denon15(2, 241)]


def test_empty_timings_decode_to_nothing() -> None:
    assert decode([]) == []


# --- rejections -----------------------------------------------------------------------------


def with_space(frame: list[int], index: int, value: int) -> list[int]:
    changed = list(frame)
    changed[index] = value
    return changed


def sharp_frame() -> list[int]:
    # Frame bits 01 (Sharp), the 14th bit's space is index 27.
    return with_space(encode_frame15(2, 225, False), 27, -1848)


def bad_check_byte() -> list[int]:
    frame = encode_press(DenonK(4, 1, 292))
    # Flip the last check bit (byte 6, bit 8): its space is the one before the stop mark.
    return with_space(frame, 97, -432 if frame[97] == -1296 else -1296)


def wrong_vendor() -> list[int]:
    frame = encode_press(DenonK(4, 1, 292))
    return with_space(frame, 3, -1296 if frame[3] == -432 else -432)


def nonzero_parity_nibble() -> list[int]:
    frame = encode_press(DenonK(4, 1, 292))
    # Byte 3 bit 0 (index 2 + 2*16 + 1): a 1 in the parity nibble; fix the check byte to match.
    frame = with_space(frame, 35, -1296)
    return with_space(frame, 83, -1296 if frame[83] == -432 else -432)


@pytest.mark.parametrize(
    ("timings", "message"),
    [
        (sharp_frame() + encode_frame15(2, 225, True), "Sharp"),
        (encode_frame15(2, 225, False), "no inverted frame"),
        (encode_frame15(2, 225, True), "no normal frame"),
        (encode_frame15(2, 225, False) + encode_frame15(2, 226, True), "no inverted frame"),
        (encode_press(Denon15(2, 225))[4:], "durations"),
        (encode_press(DenonK(4, 1, 292))[:-4], "durations"),
        (bad_check_byte(), "check byte"),
        (wrong_vendor(), "vendor"),
        (nonzero_parity_nibble(), "parity nibble"),
        (with_space(encode_press(Denon15(2, 225)), 0, 600), "mark"),
        (with_space(encode_press(Denon15(2, 225)), 1, -5000), "bit period"),
        (with_space(encode_press(DenonK(4, 1, 1)), 1, -3000), "header space"),
        (with_space(encode_press(DenonK(4, 1, 1)), 0, 6000), "header mark"),
    ],
)
def test_strict_rejects(timings: list[int], message: str) -> None:
    with pytest.raises(DecodeError, match=message):
        decode(timings)


def test_lenient_drops_bad_frames_and_keeps_good_presses() -> None:
    good = encode_press(Denon15(2, 241))
    timings = encode_frame15(2, 225, False) + bad_check_byte() + good
    assert decode(timings, strict=False) == [Denon15(2, 241)]


@pytest.mark.parametrize(
    ("pronto", "message"),
    [
        ("0100 006d 0001 0000 000a 001e", "learned"),
        ("0000 006d", "learned"),
        ("0000 006d 0002 0000 000a 001e", "burst words"),
        ("0000 0000 0001 0000 000a 001e", "frequency"),
        ("0000 006d 0000 0000", "burst words"),
        ("0000 xyz", "hex"),
    ],
)
def test_from_pronto_rejects(pronto: str, message: str) -> None:
    with pytest.raises(DecodeError, match=message):
        from_pronto(pronto)


def test_from_pronto_includes_repeat_sequence() -> None:
    assert from_pronto("0000 006d 0001 0001 000a 001e 000a 0046") == [263, -789, 263, -1841]
