import base64
import itertools
import logging

import pytest
from fake_shairport import item_bytes
from hypothesis import given
from hypothesis import strategies as st

from stereo.clock import FakeClock
from stereo.events import ReceiverEvent
from stereo.receivers.metadata import MAX_BUFFER, Item, MetadataParser, parse_item

T = "stereo"

# Verbatim from shairport-sync 5.6.3's pipe output (research: event-interfaces.md).
PVOL_VERBATIM = (
    b"<item><type>73736e63</type><code>70766f6c</code><length>21</length>\n"
    b'<data encoding="base64">\n'
    b"LTE1LjAwLDAuMDAsMC4wMCwwLjAw</data></item>\n"
)


PVOL_HEAD = b"<item><type>73736e63</type><code>70766f6c</code>"


def core_item(code: str, data: bytes) -> bytes:
    return item_bytes(code, data).replace(b"73736e63", b"636f7265")


# A realistic AirPlay 2 session: volume and play-begin before active start, a pause/resume,
# stats, formats, a `core` item and an unknown code mixed in.
SESSION = b"".join(
    [
        item_bytes("pvol", b"-30.00,0.00,0.00,0.00"),
        item_bytes("pbeg"),
        item_bytes("styp", b"Buffered"),
        item_bytes("abeg"),
        core_item("asar", b"Some Artist"),
        item_bytes("sdsc", b"ALAC/44100/S16_LE/2"),
        item_bytes("odsc", b"48000/S16_LE/2"),
        item_bytes("pvol", b"-12.50,0.00,0.00,0.00"),
        item_bytes("arst", b"0/0/0"),
        item_bytes("zzzz", b"whatever"),
        item_bytes("paus"),
        item_bytes("pres"),
        item_bytes("pvol", b"-144.00,0.00,0.00,0.00"),
        item_bytes("pend"),
        item_bytes("aend"),
    ]
)
SESSION_EVENTS = [
    ReceiverEvent(T, "volume", airplay_db=-30.0),
    ReceiverEvent(T, "active_start"),
    ReceiverEvent(T, "volume", airplay_db=-12.5),
    ReceiverEvent(T, "pause"),
    ReceiverEvent(T, "resume"),
    ReceiverEvent(T, "volume", airplay_db=-144.0),
    ReceiverEvent(T, "active_end"),
]


def parser() -> MetadataParser:
    return MetadataParser(T, FakeClock())


def test_session_stream() -> None:
    assert parser().feed(SESSION) == SESSION_EVENTS


@given(st.lists(st.integers(min_value=0, max_value=len(SESSION)), max_size=40))
def test_split_at_any_boundaries(cuts: list[int]) -> None:
    p = parser()
    bounds = [0, *sorted(cuts), len(SESSION)]
    events = [e for a, b in itertools.pairwise(bounds) for e in p.feed(SESSION[a:b])]
    assert events == SESSION_EVENTS


def test_split_at_every_byte() -> None:
    p = parser()
    events = [e for i in range(len(SESSION)) for e in p.feed(SESSION[i : i + 1])]
    assert events == SESSION_EVENTS


@pytest.mark.parametrize(
    ("code", "kind"),
    [
        ("abeg", "active_start"),
        ("aend", "active_end"),
        ("paus", "pause"),
        ("pres", "resume"),
        ("prsm", "resume"),
    ],
)
def test_activity_codes(code: str, kind: str) -> None:
    assert parser().feed(item_bytes(code)) == [ReceiverEvent(T, kind)]


def test_verbatim_pvol() -> None:
    assert parser().feed(PVOL_VERBATIM) == [ReceiverEvent(T, "volume", airplay_db=-15.0)]


def test_pvol_with_software_volume_uses_first_field() -> None:
    events = parser().feed(item_bytes("pvol", b"-15.00,-20.00,-50.00,-6.00"))
    assert events == [ReceiverEvent(T, "volume", airplay_db=-15.0)]


@pytest.mark.parametrize(
    "data", [b"abc", b"-31", b"-31.00,0.00,0.00,0.00", b"5", b"nan", b"inf", b"", b",", b"-1e400"]
)
def test_bad_pvol_gives_no_event(data: bytes) -> None:
    p = parser()
    assert p.feed(item_bytes("pvol", data)) == []
    assert p.feed(item_bytes("abeg")) == [ReceiverEvent(T, "active_start")]


def test_ignored_items() -> None:
    p = parser()
    assert p.feed(core_item("abeg", b"")) == []
    assert p.feed(core_item("pvol", b"-10.00")) == []
    assert p.feed(item_bytes("pbeg") + item_bytes("pend") + item_bytes("snam", b"iPhone")) == []


@pytest.mark.parametrize(
    "bad",
    [
        PVOL_HEAD + b'<length>4</length>\n<data encoding="base64">\n!!!!</data></item>\n',
        PVOL_HEAD + b'<length>9</length>\n<data encoding="base64">\nLTUuMDA=</data></item>\n',
        b"<item><type>73736e63</type><code>61626567</code><length>x</length></item>\n",
        b"complete garbage</item>\n",
        b"<item><type>73736e63</type><code>70766f6c</code><length>5</length></item>\n",
    ],
    ids=["bad-base64", "length-mismatch", "bad-length", "garbage", "missing-data"],
)
def test_malformed_items_are_skipped(bad: bytes) -> None:
    assert parser().feed(bad + item_bytes("abeg")) == [ReceiverEvent(T, "active_start")]


def test_long_base64_on_one_line() -> None:
    data = b"x" * 300
    raw = item_bytes("snam", data)
    assert len(base64.b64encode(data)) > 76 and raw.count(b"\n") == 3
    assert parse_item(raw.removesuffix(b"</item>\n")) == Item("ssnc", "snam", data)


def test_zero_length_item() -> None:
    raw = item_bytes("abeg")
    assert b"<data" not in raw
    assert parse_item(raw.removesuffix(b"</item>\n")) == Item("ssnc", "abeg", b"")


def test_overflow_drops_to_next_item() -> None:
    p = parser()
    assert p.feed(b"<item>" + b"x" * MAX_BUFFER) == []
    # The stuck fragment is gone; junk before the next item doesn't stop it parsing.
    assert p.feed(b"tail" + item_bytes("abeg") + b"<item><type>") == [
        ReceiverEvent(T, "active_start")
    ]
    assert p.feed(b"x" * MAX_BUFFER) == []
    assert p.feed(item_bytes("aend")) == [ReceiverEvent(T, "active_end")]


def test_overflow_keeps_a_partial_item_after_the_junk() -> None:
    p = parser()
    raw = item_bytes("abeg")
    assert p.feed(b"<item>" + b"x" * MAX_BUFFER + raw[:10]) == []
    assert p.feed(raw[10:]) == [ReceiverEvent(T, "active_start")]


def test_formats_logged_at_info(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, "stereo.receivers")
    parser().feed(item_bytes("odsc", b"48000/S16_LE/2") + item_bytes("styp", b"Buffered"))
    logged = [(r.levelno, r.getMessage(), r.__dict__["value"]) for r in caplog.records]
    assert logged == [
        (logging.INFO, "output format", "48000/S16_LE/2"),
        (logging.INFO, "stream type", "Buffered"),
    ]


async def feed_stats(p: MetadataParser, clock: FakeClock, too_late: list[int]) -> None:
    for n in too_late:
        p.feed(item_bytes("arst", f"0/{n}/0".encode()))
        await clock.advance(1)


def silent_warnings(caplog: pytest.LogCaptureFixture) -> int:
    return sum("playing but silent" in r.getMessage() for r in caplog.records)


async def test_silent_stream_warns_once_after_10s(caplog: pytest.LogCaptureFixture) -> None:
    clock = FakeClock()
    p = MetadataParser(T, clock)
    p.feed(item_bytes("abeg"))
    await feed_stats(p, clock, list(range(11)))  # rising for 9 s so far
    assert silent_warnings(caplog) == 0
    await feed_stats(p, clock, list(range(11, 20)))
    assert silent_warnings(caplog) == 1
    # Recovers (stops rising), then starts again: one new warning after another 10 s.
    await feed_stats(p, clock, [19, 19, *range(20, 32)])
    assert silent_warnings(caplog) == 2


async def test_silent_stream_needs_active(caplog: pytest.LogCaptureFixture) -> None:
    clock = FakeClock()
    p = MetadataParser(T, clock)
    await feed_stats(p, clock, list(range(15)))
    p.feed(item_bytes("abeg") + item_bytes("aend"))
    await feed_stats(p, clock, list(range(15, 30)))
    assert silent_warnings(caplog) == 0


async def test_steady_stats_dont_warn(caplog: pytest.LogCaptureFixture) -> None:
    clock = FakeClock()
    p = MetadataParser(T, clock)
    p.feed(item_bytes("abeg"))
    await feed_stats(p, clock, [3] * 20)
    p.feed(item_bytes("arst", b"garbage"))
    assert silent_warnings(caplog) == 0
