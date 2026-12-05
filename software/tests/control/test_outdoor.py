import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator

import pytest

from stereo.clock import FakeClock
from stereo.config import SOFTWARE_ROOT, load_config
from stereo.events import ReceiverEvent, ReceiverEventKind
from stereo.outdoor import OutdoorController

from .rig import FakePlug

CFG = load_config(SOFTWARE_ROOT / "config" / "option1.toml")
DELAY = CFG.schedule.standby_delay_s
PLUG = "091918d409a58c740e4a0658255838d327d09c4bcfa9a8590e4e73ee1994966e"


class Outdoor:
    def __init__(self) -> None:
        self.clock = FakeClock()
        self.plug = FakePlug()
        self.plug.clock_now = self.clock.monotonic
        self.ctl = OutdoorController(CFG.targets, self.plug, self.clock, standby_delay_s=DELAY)

    async def event(self, kind: ReceiverEventKind, db: float | None = None) -> None:
        self.ctl.handle(ReceiverEvent("outdoor", kind, db))
        await self.clock.settle()


@pytest.fixture
async def outdoor() -> AsyncIterator[Outdoor]:
    o = Outdoor()
    task = asyncio.create_task(o.ctl.run())
    yield o
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


async def test_start_then_standby(outdoor: Outdoor) -> None:
    assert outdoor.ctl.handles("outdoor") and not outdoor.ctl.handles("stereo")
    await outdoor.event("active_start")
    assert outdoor.plug.calls == [(PLUG, True, 0)]
    await outdoor.event("pause")
    await outdoor.clock.advance(DELAY - 1)
    assert outdoor.plug.states() == [True]
    await outdoor.clock.advance(1)
    assert outdoor.plug.calls[-1] == (PLUG, False, DELAY)


async def test_resume_cancels_standby(outdoor: Outdoor) -> None:
    await outdoor.event("active_start")
    await outdoor.event("pause")
    await outdoor.clock.advance(DELAY - 10)
    await outdoor.event("resume")
    await outdoor.event("volume", -10.0)
    await outdoor.clock.advance(DELAY * 2)
    assert outdoor.plug.states() == [True, True]


async def test_stop_events_do_not_extend_standby(outdoor: Outdoor) -> None:
    await outdoor.event("active_start")
    await outdoor.event("pause")
    await outdoor.clock.advance(100)
    await outdoor.event("active_end")
    await outdoor.event("process_exited")
    await outdoor.event("process_started")
    await outdoor.clock.advance(DELAY - 100)
    assert outdoor.plug.states() == [True, False]


async def test_failures_retried_with_backoff_then_given_up(
    outdoor: Outdoor, caplog: pytest.LogCaptureFixture
) -> None:
    outdoor.plug.failures = 10
    with caplog.at_level(logging.WARNING, "stereo.outdoor"):
        await outdoor.event("active_start")
        await outdoor.clock.advance(60)
    assert [t for _, _, t in outdoor.plug.calls] == [0, 1, 3, 7]
    assert "next try at the next transition" in caplog.text
    outdoor.plug.failures = 0
    await outdoor.event("resume")  # the next transition tries again
    assert outdoor.plug.states() == [True] * 5


async def test_a_newer_transition_replaces_a_retry() -> None:
    o = Outdoor()
    o.ctl = OutdoorController(CFG.targets, o.plug, o.clock, standby_delay_s=0.5)
    task = asyncio.create_task(o.ctl.run())
    o.plug.failures = 1
    await o.event("active_start")  # fails at 0, retry due at 1
    await o.event("pause")  # off at 0.5, during the backoff
    await o.clock.advance(5)
    assert o.plug.calls == [(PLUG, True, 0), (PLUG, False, 1)]
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


async def test_startup_turns_a_leftover_plug_off(outdoor: Outdoor) -> None:
    outdoor.ctl.start()
    await outdoor.clock.advance(DELAY)
    assert outdoor.plug.states() == [False]


def test_handle_rejects_other_targets() -> None:
    with pytest.raises(KeyError):
        Outdoor().ctl.handle(ReceiverEvent("stereo", "active_start"))
