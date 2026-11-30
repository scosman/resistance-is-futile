"""Denon IR codec: 15-bit ("Denon", Sharp format) and Denon-K (Kaseikyo 48-bit).

Timings are signed µs, +mark / -space, the ESPHome `transmit_raw` convention.

15-bit IRP: {38k,264}<1,-3|1,-7>(D:5,F:8,0:2,1,-165,D:5,~F:8,3:2,1,-165). One press is N, I, N
(normal, inverted, normal), as the OEM remote sends it.
Denon-K IRP: {37k,432}<1,-1|1,-3>(8,-4,84:8,50:8,0:4,D:4,S:4,F:12,check:8,1,-173). One press is one
frame. Details: specs/projects/ir_poc/research/architecture-unknowns/denon-ir-codes/.
"""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass

DENON_UNIT_US = 264
DENON_CARRIER_HZ = 38_000
DENON_LEAD_OUT_US = 165 * DENON_UNIT_US
DENONK_UNIT_US = 432
DENONK_CARRIER_HZ = 37_000
DENONK_LEAD_OUT_US = 173 * DENONK_UNIT_US
DENONK_VENDOR = (0x54, 0x32)

FRAME_SPLIT_US = 20_000
"""Spaces longer than this separate frames."""

_DENON_FRAME_LEN = 15 * 2 + 1  # 15 bits + stop mark, without the lead-out
_DENONK_FRAME_LEN = 2 + 48 * 2 + 1  # header + 48 bits + stop mark
_DENONK_MIN_HEADER_MARK_US = 0.65 * 8 * DENONK_UNIT_US
"""First marks at least this long are Denon-K headers; 15-bit frames start with a 264 µs mark."""
_PRONTO_UNIT_US = 0.241246  # µs per Pronto frequency-word count


class DecodeError(ValueError):
    """Timings that are not valid Denon frames."""


@dataclass(frozen=True)
class Denon15:
    """15-bit code in hifi-remote device-OBC form: "02-225" is Denon15(2, 225)."""

    device: int
    obc: int

    def __post_init__(self) -> None:
        _check_range("device", self.device, 31)
        _check_range("obc", self.obc, 255)

    def __str__(self) -> str:
        return f"{self.device:02d}-{self.obc:03d}"


@dataclass(frozen=True)
class DenonK:
    """Kaseikyo code in genre1.genre2.func form: "4.1.292" is DenonK(4, 1, 292)."""

    genre1: int
    genre2: int
    func: int

    def __post_init__(self) -> None:
        _check_range("genre1", self.genre1, 15)
        _check_range("genre2", self.genre2, 15)
        _check_range("func", self.func, 4095)

    def __str__(self) -> str:
        return f"{self.genre1}.{self.genre2}.{self.func}"


type Code = Denon15 | DenonK


@dataclass(frozen=True)
class Press:
    """One decoded key press and where it sits in the timings (µs from the start)."""

    code: Code
    start_us: int
    end_us: int
    """End of the last stop mark; the idle time after it is not part of the press."""


def _check_range(name: str, value: int, top: int) -> None:
    if not 0 <= value <= top:
        raise ValueError(f"{name} must be in 0..{top}, got {value}")


def _bits_lsb(value: int, count: int) -> Iterator[int]:
    return ((value >> i) & 1 for i in range(count))


# --- encoding ---------------------------------------------------------------------------------


def encode_frame15(device: int, obc: int, inverted: bool) -> list[int]:
    """One 15-bit frame: D:5, F:8 (or ~F), frame bits 00 (or 11), LSB first, stop mark, lead-out."""
    Denon15(device, obc)  # range check
    function, frame_bits = (~obc & 0xFF, 0b11) if inverted else (obc, 0b00)
    bits = [*_bits_lsb(device, 5), *_bits_lsb(function, 8), *_bits_lsb(frame_bits, 2)]
    timings: list[int] = []
    for bit in bits:
        timings += [DENON_UNIT_US, -(7 if bit else 3) * DENON_UNIT_US]
    return [*timings, DENON_UNIT_US, -DENON_LEAD_OUT_US]


def denonk_bytes(code: DenonK) -> bytes:
    """The six frame bytes; each is sent LSB first. The last is the check byte."""
    data = [
        *DENONK_VENDOR,
        code.genre1 << 4,
        ((code.func & 0xF) << 4) | code.genre2,
        code.func >> 4,
    ]
    return bytes([*data, data[2] ^ data[3] ^ data[4]])


def _encode_frame_k(code: DenonK) -> list[int]:
    timings = [8 * DENONK_UNIT_US, -4 * DENONK_UNIT_US]
    for byte in denonk_bytes(code):
        for bit in _bits_lsb(byte, 8):
            timings += [DENONK_UNIT_US, -(3 if bit else 1) * DENONK_UNIT_US]
    return [*timings, DENONK_UNIT_US, -DENONK_LEAD_OUT_US]


def encode_press(code: Code) -> list[int]:
    """One key press: N, I, N for 15-bit (96 durations, ~197 ms); one frame for Denon-K (100)."""
    match code:
        case Denon15(device, obc):
            normal = encode_frame15(device, obc, inverted=False)
            return normal + encode_frame15(device, obc, inverted=True) + normal
        case DenonK():
            return _encode_frame_k(code)


def carrier_for(code: Code) -> int:
    return DENON_CARRIER_HZ if isinstance(code, Denon15) else DENONK_CARRIER_HZ


def press_with_gap(code: Code, gap_ms: int) -> list[int]:
    """A press whose final lead-out is stretched to at least `gap_ms` of idle."""
    timings = encode_press(code)
    timings[-1] = -max(-timings[-1], gap_ms * 1000)
    return timings


def chunk(code: Code, presses: int, gap_ms: int) -> list[int]:
    """`presses` presses of one code, each followed by at least `gap_ms` of idle."""
    if presses < 1:
        raise ValueError(f"presses must be >= 1, got {presses}")
    return press_with_gap(code, gap_ms) * presses


# --- decoding ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Frame:
    code: Code
    inverted: bool  # 15-bit only
    start_us: int
    end_us: int


def decode(timings: Sequence[int], tolerance: float = 0.35, *, strict: bool = True) -> list[Code]:
    """The codes pressed, one per press (N,I,N and N,I,N,I,N each count once)."""
    return [press.code for press in decode_presses(timings, tolerance, strict=strict)]


def decode_presses(
    timings: Sequence[int], tolerance: float = 0.35, *, strict: bool = True
) -> list[Press]:
    """Decode timings into presses.

    `strict` raises `DecodeError` on any frame that isn't valid Denon and on 15-bit presses that
    lack the normal or the inverted half. Without it those are dropped, which learned captures
    need: they contain frames with missing or merged pulses.
    """
    frames: list[_Frame] = []
    for start, durations in _split_frames(_normalise(timings)):
        try:
            frames.append(_parse_frame(durations, start, tolerance))
        except DecodeError as err:
            if strict:
                raise DecodeError(f"frame at {start} µs: {err}") from None
    return _group_presses(frames, strict)


def _normalise(timings: Sequence[int]) -> list[int]:
    """Drop zero durations and merge neighbours of the same sign."""
    merged: list[int] = []
    for value in timings:
        if value == 0:
            continue
        if merged and (merged[-1] > 0) == (value > 0):
            merged[-1] += value
        else:
            merged.append(value)
    return merged


def _split_frames(timings: list[int]) -> Iterator[tuple[int, list[int]]]:
    """Yield (start offset, durations from the first mark to the last mark) per frame."""
    offset = 0
    start = 0
    current: list[int] = []
    for value in timings:
        if value < 0 and -value > FRAME_SPLIT_US:
            if current:
                yield start, current
            current = []
        elif value > 0 or current:  # a leading space is idle, not part of a frame
            if not current:
                start = offset
            current.append(value)
        offset += abs(value)
    if current:
        if current[-1] < 0:  # trailing short space after the last mark
            current.pop()
        yield start, current


def _parse_frame(durations: list[int], start: int, tolerance: float) -> _Frame:
    end = start + sum(abs(d) for d in durations)
    if durations[0] >= _DENONK_MIN_HEADER_MARK_US:
        return _Frame(_parse_k(durations, tolerance), False, start, end)
    code, inverted = _parse_15(durations, tolerance)
    return _Frame(code, inverted, start, end)


def _classify_bits(
    durations: Sequence[int], unit: int, periods: tuple[int, int], tolerance: float
) -> list[int]:
    """Bits from (mark, space) pairs followed by a stop mark. Each bit is classified by its
    period (mark + space) against `periods` = (bit 0, bit 1), which tolerates the short marks
    and matching long spaces of learned captures."""
    bits = []
    for i in range(0, len(durations) - 1, 2):
        mark, space = durations[i], -durations[i + 1]
        _check_mark(mark, unit, tolerance)
        period = mark + space
        bit = min((0, 1), key=lambda b: abs(period - periods[b]) / periods[b])
        nominal = periods[bit]
        if abs(period - nominal) > tolerance * nominal:
            raise DecodeError(f"bit period {period} µs matches neither 0 nor 1")
        bits.append(bit)
    _check_mark(durations[-1], unit, tolerance)  # stop mark
    return bits


def _check_mark(mark: int, unit: int, tolerance: float) -> None:
    # Only long marks are rejected: learned captures shorten marks (receiver AGC) by up to half.
    if mark > unit * (1 + tolerance):
        raise DecodeError(f"mark {mark} µs too long for a {unit} µs unit")


def _from_bits(bits: Sequence[int]) -> int:
    return sum(bit << i for i, bit in enumerate(bits))


def _parse_15(durations: list[int], tolerance: float) -> tuple[Denon15, bool]:
    if len(durations) != _DENON_FRAME_LEN:
        raise DecodeError(f"15-bit frame has {len(durations)} durations, expected 31")
    unit = DENON_UNIT_US
    bits = _classify_bits(durations, unit, (4 * unit, 8 * unit), tolerance)
    device, function, frame_bits = _from_bits(bits[:5]), _from_bits(bits[5:13]), bits[13:]
    match frame_bits:
        case [0, 0]:
            return Denon15(device, function), False
        case [1, 1]:
            return Denon15(device, ~function & 0xFF), True
        case _:
            raise DecodeError(f"frame bits {frame_bits} are Sharp, not Denon")


def _parse_k(durations: list[int], tolerance: float) -> DenonK:
    if len(durations) != _DENONK_FRAME_LEN:
        raise DecodeError(f"Denon-K frame has {len(durations)} durations, expected 99")
    unit = DENONK_UNIT_US
    header_mark, header_space = durations[0], -durations[1]
    if abs(header_space - 4 * unit) > tolerance * 4 * unit:
        raise DecodeError(f"Denon-K header space {header_space} µs")
    if header_mark > 8 * unit * (1 + tolerance):
        raise DecodeError(f"Denon-K header mark {header_mark} µs")
    bits = _classify_bits(durations[2:], unit, (2 * unit, 4 * unit), tolerance)
    data = [_from_bits(bits[i : i + 8]) for i in range(0, 48, 8)]
    if tuple(data[:2]) != DENONK_VENDOR:
        raise DecodeError(f"Kaseikyo vendor {data[0]:02x} {data[1]:02x} is not Denon")
    if data[2] & 0xF:
        raise DecodeError(f"Denon-K parity nibble is {data[2] & 0xF}, expected 0")
    if data[5] != data[2] ^ data[3] ^ data[4]:
        raise DecodeError(f"Denon-K check byte {data[5]:02x} is wrong")
    return DenonK(data[2] >> 4, data[3] & 0xF, (data[3] >> 4) | (data[4] << 4))


def _group_presses(frames: list[_Frame], strict: bool) -> list[Press]:
    """Every Denon-K frame is a press. 15-bit frames of one code that alternate normal/inverted
    form a press, which needs both halves (that is what the receiver validates)."""
    presses: list[Press] = []
    run: list[_Frame] = []

    def close_run() -> None:
        if not run:
            return
        if {f.inverted for f in run} == {False, True}:
            presses.append(Press(run[0].code, run[0].start_us, run[-1].end_us))
        elif strict:
            half = "inverted" if not run[0].inverted else "normal"
            raise DecodeError(f"{run[0].code} at {run[0].start_us} µs has no {half} frame")
        run.clear()

    for frame in frames:
        if isinstance(frame.code, DenonK):
            close_run()
            presses.append(Press(frame.code, frame.start_us, frame.end_us))
            continue
        if run and (frame.code != run[-1].code or frame.inverted == run[-1].inverted):
            close_run()
        run.append(frame)
    close_run()
    return presses


# --- Pronto -----------------------------------------------------------------------------------


def from_pronto(pronto: str) -> list[int]:
    """Signed µs timings from a learned Pronto hex code (`0000 <freq> <n1> <n2> ...`): the
    once-sequence followed by one copy of the repeat sequence."""
    try:
        words = [int(word, 16) for word in pronto.split()]
    except ValueError:
        raise DecodeError("Pronto code is not hex words") from None
    if len(words) < 4 or words[0] != 0:
        raise DecodeError("only learned Pronto codes (starting 0000) are supported")
    frequency, once, repeat = words[1:4]
    bursts = words[4:]
    if frequency == 0:
        raise DecodeError("Pronto code has frequency word 0")
    if len(bursts) != 2 * (once + repeat) or not bursts:
        raise DecodeError(f"Pronto code has {len(bursts)} burst words, header says {once}+{repeat}")
    unit = frequency * _PRONTO_UNIT_US
    return [round(n * unit) * (1 if i % 2 == 0 else -1) for i, n in enumerate(bursts)]
