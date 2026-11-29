import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from stereo.clock import FakeClock, RealClock


async def test_sleep_wakes_only_when_time_reaches_it() -> None:
    clock = FakeClock()
    task = asyncio.create_task(clock.sleep(5))
    await clock.advance(4.9)
    assert not task.done()
    await clock.advance(0.1)
    assert task.done()
    assert clock.monotonic() == 5


async def test_sleepers_wake_in_time_order() -> None:
    clock = FakeClock()
    woke: list[tuple[str, float]] = []

    async def sleeper(name: str, seconds: float) -> None:
        await clock.sleep(seconds)
        woke.append((name, clock.monotonic()))

    tasks = [asyncio.create_task(sleeper(n, s)) for n, s in [("c", 3), ("a", 1), ("b", 2)]]
    await clock.advance(10)
    assert woke == [("a", 1), ("b", 2), ("c", 3)]
    assert all(t.done() for t in tasks)
    assert clock.monotonic() == 10


async def test_timers_fire_in_order_with_ties_in_scheduling_order() -> None:
    clock = FakeClock()
    fired: list[str] = []
    clock.call_at(2, lambda: fired.append("at2-first"))
    clock.call_later(1, lambda: fired.append("later1"))
    clock.call_at(2, lambda: fired.append("at2-second"))
    await clock.advance(2)
    assert fired == ["later1", "at2-first", "at2-second"]


async def test_cancelled_timer_does_not_fire() -> None:
    clock = FakeClock()
    fired: list[str] = []
    handle = clock.call_later(1, lambda: fired.append("x"))
    assert clock.pending == 1
    handle.cancel()
    assert clock.pending == 0
    await clock.advance(5)
    assert fired == []


async def test_cancelled_sleeper_is_skipped() -> None:
    clock = FakeClock()
    task = asyncio.create_task(clock.sleep(1))
    await clock.settle()
    assert clock.pending == 1
    task.cancel()
    await clock.settle()
    assert clock.pending == 0
    await clock.advance(2)
    assert task.cancelled()


async def test_sleep_zero_or_negative_returns_without_a_timer() -> None:
    clock = FakeClock()
    await clock.sleep(0)
    await clock.sleep(-1)
    assert clock.pending == 0


async def test_now_follows_virtual_time() -> None:
    start = datetime(2026, 11, 29, 3, 59, tzinfo=UTC)
    clock = FakeClock(start)
    await clock.advance(90)
    assert clock.now() == start + timedelta(seconds=90)


def test_naive_start_rejected() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        FakeClock(datetime(2026, 1, 1))


async def test_advance_rejects_negative() -> None:
    with pytest.raises(ValueError):
        await FakeClock().advance(-1)


async def test_looping_task_gets_every_wake_within_one_advance() -> None:
    clock = FakeClock()
    ticks: list[float] = []

    async def ticker() -> None:
        while True:
            await clock.sleep(0.3)
            ticks.append(round(clock.monotonic(), 6))

    task = asyncio.create_task(ticker())
    await clock.advance(1.0)
    task.cancel()
    assert ticks == [0.3, 0.6, 0.9]
    assert clock.monotonic() == 1.0


async def test_run_drives_chained_sleeps_and_returns_value() -> None:
    clock = FakeClock()

    async def work() -> str:
        await clock.sleep(7)
        await clock.sleep(0.5)
        return "done"

    assert await clock.run(work()) == "done"
    assert clock.monotonic() == 7.5


async def test_run_times_out_past_limit_and_cancels() -> None:
    clock = FakeClock()
    task = asyncio.create_task(clock.sleep(100))
    with pytest.raises(TimeoutError, match="not done"):
        await clock.run(task, limit_s=10)
    assert task.cancelled()
    assert clock.monotonic() == 0


async def test_run_times_out_when_nothing_is_scheduled() -> None:
    clock = FakeClock()
    with pytest.raises(TimeoutError, match="nothing scheduled"):
        await clock.run(asyncio.Event().wait())


async def test_real_clock_basics() -> None:
    clock = RealClock()
    t0 = clock.monotonic()
    await clock.sleep(0)
    fired = asyncio.Event()
    clock.call_later(0, fired.set)
    await asyncio.wait_for(fired.wait(), 1)
    at_fired = asyncio.Event()
    clock.call_at(clock.monotonic() - 1, at_fired.set)
    await asyncio.wait_for(at_fired.wait(), 1)
    assert clock.monotonic() >= t0
    assert clock.now().tzinfo is not None
