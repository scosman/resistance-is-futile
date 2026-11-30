import json
import logging
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from stereo.amp.model import LevelRange, ZoneId, ZoneState
from stereo.clock import FakeClock
from stereo.control.store import SavedState, StateStore, from_json, to_json

from .rig import FakeMirror

MAIN, ZONE2 = ZoneId.MAIN, ZoneId.ZONE2
STATE = SavedState(
    zones={
        MAIN: ZoneState(False, "dvd", LevelRange.at(-70)),
        ZONE2: ZoneState(None, None, LevelRange(-140, 36)),
    },
    last_level={MAIN: -70, ZONE2: -76},
    airplay_db={"stereo": -12.5, "outdoor": -144.0},
    record_on=True,
    record_since=datetime(2026, 11, 29, 21, 0, tzinfo=UTC),
    last_nightly=date(2026, 11, 29),
)


def store(tmp_path: Path, mirror: FakeMirror | None = None) -> tuple[StateStore, FakeClock]:
    clock = FakeClock()
    return StateStore(tmp_path / "state" / "state.json", clock, mirror), clock


def test_json_round_trip() -> None:
    text = to_json(STATE, datetime(2026, 11, 29, 21, 3, 11, tzinfo=UTC))
    data = json.loads(text)
    assert data["version"] == 1 and data["updated"] == "2026-11-29T21:03:11Z"
    assert data["amp"]["zone2"] == {
        "on": None,
        "input": None,
        "level": [-140, 36],
        "last_level": -76,
    }
    assert from_json(text) == STATE


def test_default_state_round_trip() -> None:
    plain = SavedState(zones=STATE.zones, last_level=STATE.last_level)
    assert from_json(to_json(plain, datetime(2026, 1, 1, tzinfo=UTC))) == plain


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.update(version=2),
        lambda d: d["amp"]["main"].update(level=[-60, -70]),
        lambda d: d["amp"]["main"].update(level=[-60]),
        lambda d: d["targets"]["stereo"].update(airplay_db=5.0),
        lambda d: d["record_player"].update(since="2026-11-29T21:00:00"),
        lambda d: d["amp"].update(zone3=d["amp"]["main"]),
        lambda d: d.pop("record_player"),
    ],
)
def test_invalid_json_is_rejected(mutate: object) -> None:
    data = json.loads(to_json(STATE, datetime(2026, 1, 1, tzinfo=UTC)))
    mutate(data)  # type: ignore[operator]
    with pytest.raises(ValueError, match="invalid state"):
        from_json(json.dumps(data))
    with pytest.raises(ValueError):
        from_json("{not json")


async def test_save_then_load(tmp_path: Path) -> None:
    mirror = FakeMirror()
    s, _ = store(tmp_path, mirror)
    s.save(STATE)
    assert mirror.published and from_json(mirror.published[-1]) == STATE
    assert not list(s.path.parent.glob("*.tmp"))
    loaded, _ = store(tmp_path, FakeMirror())
    assert await loaded.load() == STATE


async def test_missing_file_seeds_from_the_retained_copy(tmp_path: Path) -> None:
    mirror = FakeMirror(retained=to_json(STATE, datetime(2026, 1, 1, tzinfo=UTC)))
    s, _ = store(tmp_path, mirror)
    assert await s.load() == STATE
    assert mirror.asked == [3.0]


async def test_nothing_saved_anywhere(tmp_path: Path) -> None:
    assert await store(tmp_path, FakeMirror())[0].load() is None
    assert await store(tmp_path)[0].load() is None
    assert await store(tmp_path, FakeMirror(retained="garbage"))[0].load() is None


async def test_corrupt_file_is_moved_aside(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    mirror = FakeMirror(retained=to_json(STATE, datetime(2026, 1, 1, tzinfo=UTC)))
    s, _ = store(tmp_path, mirror)
    s.path.parent.mkdir(parents=True)
    s.path.write_text("{broken")
    with caplog.at_level(logging.ERROR):
        assert await s.load() is None  # corrupt: start unknown, not from MQTT
    assert "saved state corrupt" in caplog.text
    assert not s.path.exists()
    assert (s.path.parent / "state.json.bad").read_text() == "{broken"


async def test_unreadable_file(tmp_path: Path) -> None:
    s, _ = store(tmp_path)
    s.path.mkdir(parents=True)  # a directory: reading fails with an OSError
    assert await s.load() is None


async def test_writes_are_throttled(tmp_path: Path) -> None:
    mirror = FakeMirror()
    s, clock = store(tmp_path, mirror)
    s.save(STATE)
    later = SavedState(STATE.zones, {MAIN: -60, ZONE2: -76})
    latest = SavedState(STATE.zones, {MAIN: -50, ZONE2: -76})
    await clock.advance(0.1)
    s.save(later)
    s.save(latest)
    assert len(mirror.published) == 1
    await clock.advance(0.39)
    assert len(mirror.published) == 1
    await clock.advance(0.01)
    assert len(mirror.published) == 2
    assert from_json(s.path.read_text()) == latest
    s.save(latest)  # unchanged: not rewritten
    await clock.advance(5)
    assert len(mirror.published) == 2


async def test_flush_writes_what_is_pending(tmp_path: Path) -> None:
    s, clock = store(tmp_path)
    s.save(STATE)
    pending = SavedState(STATE.zones, {MAIN: -60, ZONE2: -76})
    s.save(pending)
    s.flush()
    assert from_json(s.path.read_text()) == pending
    s.flush()  # nothing pending
    await clock.advance(1)


async def test_loaded_state_is_not_rewritten(tmp_path: Path) -> None:
    store(tmp_path)[0].save(STATE)
    mirror = FakeMirror()
    s, _ = store(tmp_path, mirror)
    assert await s.load() == STATE
    s.save(STATE)
    assert mirror.published == []


def test_write_error_is_logged_not_raised(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    (tmp_path / "state").write_text("a file where the directory should be")
    s, _ = store(tmp_path)
    with caplog.at_level(logging.ERROR):
        s.save(STATE)
    assert "can't write state" in caplog.text
