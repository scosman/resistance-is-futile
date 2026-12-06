import math

import pytest

from stereo.amp.model import ZoneId
from stereo.events import HaCommand, ReceiverEvent, TimerEvent


def test_valid_events() -> None:
    assert ReceiverEvent("stereo", "volume", -12.5).airplay_db == -12.5
    assert ReceiverEvent("stereo", "active_start").airplay_db is None
    assert HaCommand("record_player", on=False).on is False
    assert HaCommand("kitchen_speakers", on=True).on is True
    assert HaCommand("volume", pct=0).pct == 0
    assert HaCommand("zone2_volume", pct=100).pct == 100
    assert HaCommand("fix_volume").kind == "fix_volume"
    assert TimerEvent("standby", ZoneId.ZONE2).zone is ZoneId.ZONE2
    assert TimerEvent("nightly").zone is None
    assert TimerEvent("session_end").zone is None


@pytest.mark.parametrize(
    "build",
    [
        lambda: ReceiverEvent("stereo", "volume"),
        lambda: ReceiverEvent("stereo", "pause", -10.0),
        lambda: HaCommand("record_player"),
        lambda: HaCommand("kitchen_speakers"),
        lambda: HaCommand("fix_volume", on=True),
        lambda: HaCommand("volume"),
        lambda: HaCommand("volume", pct=100.5),
        lambda: HaCommand("volume", pct=-1),
        lambda: HaCommand("zone2_volume", pct=math.nan),
        lambda: HaCommand("record_player", on=True, pct=50),
        lambda: TimerEvent("standby"),
        lambda: TimerEvent("nightly", ZoneId.MAIN),
    ],
)
def test_malformed_events_rejected(build) -> None:
    with pytest.raises(ValueError):
        build()
