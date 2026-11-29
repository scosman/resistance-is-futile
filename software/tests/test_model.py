import pytest

from stereo.amp.model import db_to_level, level_to_db


@pytest.mark.parametrize(("db", "level"), [(-40.0, -80), (-7.5, -15), (0.0, 0), (-80.5, -161)])
def test_db_level_round_trip(db: float, level: int) -> None:
    assert db_to_level(db) == level
    assert level_to_db(level) == db


@pytest.mark.parametrize("db", [-40.25, -0.1, 3.3])
def test_db_to_level_rejects_non_half_db(db: float) -> None:
    with pytest.raises(ValueError, match=r"multiple of 0\.5"):
        db_to_level(db)
