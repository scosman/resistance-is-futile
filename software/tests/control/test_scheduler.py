from datetime import UTC, datetime, time, timedelta, timezone

from stereo.clock import FakeClock
from stereo.control.scheduler import Timers, next_daily


async def test_timer_fires_once_and_take_reports_it() -> None:
    clock = FakeClock()
    timers = Timers(clock)
    fired: list[float] = []
    timers.start("a", 10, lambda: fired.append(clock.monotonic()))
    assert timers.armed("a") and not timers.take("a")
    await clock.advance(20)
    assert fired == [10]
    assert not timers.armed("a")
    assert timers.take("a")
    assert not timers.take("a")


async def test_cancel_and_rearm_make_a_queued_firing_stale() -> None:
    clock = FakeClock()
    timers = Timers(clock)
    timers.start("a", 1, lambda: None)
    await clock.advance(1)
    timers.cancel("a")
    assert not timers.take("a")
    timers.start("a", 1, lambda: None)
    await clock.advance(1)
    timers.start("a", 5, lambda: None)  # re-armed before the first firing was handled
    assert not timers.take("a")
    timers.cancel("missing")  # no-op


async def test_restart_or_keep() -> None:
    clock = FakeClock()
    timers = Timers(clock)
    fired: list[str] = []
    timers.start("a", 10, lambda: fired.append("first"))
    await clock.advance(5)
    timers.start("a", 10, lambda: fired.append("kept"), restart=False)
    await clock.advance(5)
    assert fired == ["first"]
    timers.start("b", 10, lambda: fired.append("old"))
    await clock.advance(5)
    timers.start("b", 10, lambda: fired.append("new"))
    await clock.advance(20)
    assert fired == ["first", "new"]


async def test_negative_delay_fires_at_once() -> None:
    clock = FakeClock()
    timers = Timers(clock)
    fired: list[float] = []
    timers.start("a", -5, lambda: fired.append(clock.monotonic()))
    await clock.advance(0)
    assert fired == [0]


def test_next_daily() -> None:
    at = time(4, 0)
    assert next_daily(datetime(2026, 1, 1, 3, 0, tzinfo=UTC), at) == datetime(
        2026, 1, 1, 4, 0, tzinfo=UTC
    )
    assert next_daily(datetime(2026, 1, 1, 4, 0, tzinfo=UTC), at) == datetime(
        2026, 1, 2, 4, 0, tzinfo=UTC
    )
    assert next_daily(datetime(2026, 1, 1, 12, 0, tzinfo=UTC), at) == datetime(
        2026, 1, 2, 4, 0, tzinfo=UTC
    )
    local = timezone(timedelta(hours=-8))
    assert next_daily(datetime(2026, 1, 1, 23, 30, tzinfo=local), at).utcoffset() == timedelta(
        hours=-8
    )
