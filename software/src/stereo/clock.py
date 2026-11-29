"""Injectable time: `RealClock` for the service, `FakeClock` for tests in virtual time."""

import asyncio
import heapq
import itertools
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol


class TimerHandle(Protocol):
    def cancel(self) -> None: ...


class Clock(Protocol):
    def monotonic(self) -> float: ...

    def now(self) -> datetime:
        """Timezone-aware local wall time."""
        ...

    async def sleep(self, seconds: float) -> None: ...

    def call_at(self, when: float, callback: Callable[[], None]) -> TimerHandle:
        """Run `callback` at `when`, in `monotonic()` time."""
        ...

    def call_later(self, delay: float, callback: Callable[[], None]) -> TimerHandle: ...


class RealClock:
    def monotonic(self) -> float:
        return time.monotonic()

    def now(self) -> datetime:
        return datetime.now().astimezone()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)

    def call_at(self, when: float, callback: Callable[[], None]) -> TimerHandle:
        return self.call_later(when - time.monotonic(), callback)

    def call_later(self, delay: float, callback: Callable[[], None]) -> TimerHandle:
        return asyncio.get_running_loop().call_later(max(delay, 0.0), callback)


@dataclass(order=True)
class _FakeTimer:
    when: float
    seq: int
    callback: Callable[[], None] = field(compare=False)
    cancelled: bool = field(default=False, compare=False)

    def cancel(self) -> None:
        self.cancelled = True


class FakeClock:
    """Virtual time. Nothing happens until a test calls `advance` or `run`.

    Timers and sleeps fire in time order (ties in scheduling order). After each one fires, the
    clock yields to the event loop (`settle`) so woken tasks can run and schedule what comes
    next before time moves on.
    """

    def __init__(
        self, start: datetime = datetime(2026, 1, 1, 12, 0, tzinfo=UTC), settle_rounds: int = 50
    ) -> None:
        if start.tzinfo is None:
            raise ValueError("start must be timezone-aware")
        self._start = start
        self._elapsed = 0.0
        self._timers: list[_FakeTimer] = []
        self._seq = itertools.count()
        self._settle_rounds = settle_rounds

    def monotonic(self) -> float:
        return self._elapsed

    def now(self) -> datetime:
        return self._start + timedelta(seconds=self._elapsed)

    def call_at(self, when: float, callback: Callable[[], None]) -> TimerHandle:
        timer = _FakeTimer(when, next(self._seq), callback)
        heapq.heappush(self._timers, timer)
        return timer

    def call_later(self, delay: float, callback: Callable[[], None]) -> TimerHandle:
        return self.call_at(self._elapsed + delay, callback)

    async def sleep(self, seconds: float) -> None:
        if seconds <= 0:
            await asyncio.sleep(0)
            return
        woken = asyncio.get_running_loop().create_future()

        def wake() -> None:
            if not woken.done():
                woken.set_result(None)

        timer = self.call_later(seconds, wake)
        try:
            await woken
        finally:
            timer.cancel()

    @property
    def pending(self) -> int:
        """Timers and sleeps still due to fire."""
        return sum(not t.cancelled for t in self._timers)

    async def settle(self) -> None:
        """Let every runnable task run until it blocks again."""
        for _ in range(self._settle_rounds):
            await asyncio.sleep(0)

    async def advance(self, seconds: float) -> None:
        if seconds < 0:
            raise ValueError("time only moves forward")
        target = self._elapsed + seconds
        await self.settle()
        while (timer := self._pop_due(target)) is not None:
            self._elapsed = max(self._elapsed, timer.when)
            timer.callback()
            await self.settle()
        self._elapsed = target
        await self.settle()

    async def run[T](self, aw: Awaitable[T], limit_s: float = 86_400) -> T:
        """Advance from timer to timer until `aw` completes. Raises TimeoutError (and cancels
        it) if it hasn't finished within `limit_s` virtual seconds or nothing is scheduled."""
        task = asyncio.ensure_future(aw)
        deadline = self._elapsed + limit_s
        await self.settle()
        while not task.done():
            when = self._next_when()
            if when is None or when > deadline:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
                reason = "nothing scheduled" if when is None else f"not done after {limit_s} s"
                raise TimeoutError(f"FakeClock.run: {reason}")
            await self.advance(max(when - self._elapsed, 0.0))
        return task.result()

    def _next_when(self) -> float | None:
        self._drop_cancelled()
        return self._timers[0].when if self._timers else None

    def _pop_due(self, target: float) -> _FakeTimer | None:
        self._drop_cancelled()
        if self._timers and self._timers[0].when <= target:
            return heapq.heappop(self._timers)
        return None

    def _drop_cancelled(self) -> None:
        while self._timers and self._timers[0].cancelled:
            heapq.heappop(self._timers)
