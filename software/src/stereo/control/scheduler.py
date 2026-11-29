"""Keyed one-shot timers on the injected `Clock`, and the nightly reset time."""

from collections.abc import Callable, Hashable
from datetime import datetime, time, timedelta

from stereo.clock import Clock, TimerHandle


class Timers:
    """One-shot timers by key: starting a key again replaces its timer (unless told to keep it).

    The Controller's timers post a `TimerEvent` to its queue, and an event can be queued and
    then cancelled (a resume handled between the fire and the event) before it is handled.
    `take(key)` tells a live firing from a stale one: it is true once per firing that hasn't
    been cancelled or re-armed since.
    """

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._armed: dict[Hashable, TimerHandle] = {}
        self._fired: set[Hashable] = set()

    def start(
        self, key: Hashable, delay_s: float, callback: Callable[[], None], *, restart: bool = True
    ) -> None:
        """`restart=False` keeps a timer already armed for `key` (its deadline doesn't move)."""
        if key in self._armed:
            if not restart:
                return
            self._armed.pop(key).cancel()
        self._fired.discard(key)

        def fire() -> None:
            del self._armed[key]
            self._fired.add(key)
            callback()

        self._armed[key] = self._clock.call_later(max(delay_s, 0.0), fire)

    def cancel(self, key: Hashable) -> None:
        handle = self._armed.pop(key, None)
        if handle is not None:
            handle.cancel()
        self._fired.discard(key)

    def armed(self, key: Hashable) -> bool:
        return key in self._armed

    def take(self, key: Hashable) -> bool:
        if key in self._fired:
            self._fired.remove(key)
            return True
        return False


def next_daily(now: datetime, at: time) -> datetime:
    """The first local time `at` strictly after `now` (in `now`'s time zone)."""
    candidate = now.replace(hour=at.hour, minute=at.minute, second=0, microsecond=0)
    return candidate if candidate > now else candidate + timedelta(days=1)
