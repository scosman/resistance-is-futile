import pytest

from stereo.amp.model import (
    AmpState,
    LevelRange,
    ZoneDesired,
    ZoneId,
    ZoneState,
    db_to_level,
    level_to_db,
)


@pytest.mark.parametrize(("db", "level"), [(-40.0, -80), (-7.5, -15), (0.0, 0), (-80.5, -161)])
def test_db_level_round_trip(db: float, level: int) -> None:
    assert db_to_level(db) == level
    assert level_to_db(level) == db


@pytest.mark.parametrize("db", [-40.25, -0.1, 3.3])
def test_db_to_level_rejects_non_half_db(db: float) -> None:
    with pytest.raises(ValueError, match=r"multiple of 0\.5"):
        db_to_level(db)


def test_level_range_basics() -> None:
    r = LevelRange(-64, -60)
    assert not r.exact
    assert -62 in r
    assert -65 not in r
    assert "x" not in r
    assert LevelRange.at(-60).exact
    with pytest.raises(ValueError, match="empty"):
        LevelRange(-59, -60)


def test_shifted_moves_and_clamps_both_ends() -> None:
    assert LevelRange(-64, -60).shifted(4, -161, 36) == LevelRange(-60, -56)
    assert LevelRange(-160, -150).shifted(-20, -161, 36) == LevelRange(-161, -161)
    assert LevelRange(30, 34).shifted(4, -161, 36) == LevelRange(34, 36)


def test_spread_moves_only_the_far_end() -> None:
    assert LevelRange(-64, -60).spread(4, -161, 36) == LevelRange(-64, -56)
    assert LevelRange(-64, -60).spread(-4, -161, 36) == LevelRange(-68, -60)
    assert LevelRange(-160, -150).spread(-8, -161, 36) == LevelRange(-161, -150)


def test_including() -> None:
    assert LevelRange(-60, -50).including(-80) == LevelRange(-80, -50)
    assert LevelRange(-60, -50).including(-40) == LevelRange(-60, -40)
    assert LevelRange(-60, -50).including(-55) == LevelRange(-60, -50)


def test_amp_state_standby_and_with_zone() -> None:
    off = ZoneState(on=False, input="cd", level=LevelRange.at(-60))
    state = AmpState({ZoneId.MAIN: off, ZoneId.ZONE2: off})
    assert state.standby
    unknown = state.with_zone(ZoneId.MAIN, on=None)
    assert unknown.standby  # unknown counts as maybe-off: the settle is waited for
    assert unknown.zones[ZoneId.MAIN].on is None
    assert state.zones[ZoneId.MAIN].on is False  # unchanged original
    assert not state.with_zone(ZoneId.ZONE2, on=True).standby
    assert state.ready_at == float("-inf")


def test_surround_defaults_to_none() -> None:
    """Unknown until read; no mode control unless the Controller asks for one."""
    assert ZoneState(True, "dvd", LevelRange.at(-80)).surround is None
    assert ZoneDesired(True, "dvd", -80).surround is None
