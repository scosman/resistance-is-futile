"""The Controller on `SerialAmp` (model amp, virtual time): what the amp's read changes at
startup, and adoption into zones that are still held."""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from serial_rig import MAIN, ZONE2, SerialRig, dbl, serial_config, zones

from stereo.amp.model import LevelRange, ZoneState
from stereo.control.controller import Controller, ControllerStatus
from stereo.control.curve import VolumeCurve
from stereo.control.store import SavedState
from stereo.events import HaCommand, ReceiverEvent
from stereo.serial.protocol import encode_level


class Stack:
    def __init__(self, saved: SavedState | None, **amp: Any) -> None:
        self.amp_rig = SerialRig(serial_config(), **amp)
        self.cfg = self.amp_rig.cfg
        self.clock = self.amp_rig.clock
        self.statuses: list[ControllerStatus] = []
        self.controller = Controller(
            self.cfg,
            self.amp_rig.amp,
            self.clock,
            amp_state=self.amp_rig.amp.state,
            saved=saved,
            on_status=self.statuses.append,
        )
        self.amp_rig.on_change = self.controller.on_amp_state
        self.amp_rig.on_external = self.controller.on_amp_external
        self.task: Any = None

    async def start(self) -> Stack:
        self.task = asyncio.create_task(self.controller.run())
        await self.amp_rig.start()
        await self.settle()
        return self

    async def settle(self) -> None:
        await self.amp_rig.settle(limit_s=60)

    async def post(self, event: Any) -> None:
        self.controller.post(event)
        await self.settle()

    async def stop(self) -> None:
        if self.task is None:
            return
        self.task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self.task
        await self.amp_rig.stop()


@pytest.fixture
async def make_stack() -> AsyncIterator[Callable[..., Stack]]:
    stacks: list[Stack] = []

    def factory(saved: SavedState | None = None, **amp: Any) -> Stack:
        stack = Stack(saved, **amp)
        stacks.append(stack)
        return stack

    yield factory
    for stack in stacks:
        await stack.stop()


def record_saved(main_level: int) -> SavedState:
    return SavedState(
        zones={},
        last_level={MAIN: main_level, ZONE2: dbl(-60.0)},
        record_on=True,
        record_since=datetime(2026, 1, 1, 11, 0, tzinfo=UTC),
    )


async def test_restart_with_the_amp_on_still_goes_to_standby(
    make_stack: Callable[..., Stack],
) -> None:
    stack = make_stack(power=True, zones=zones((True, "CD", -40.0), (False, "CD", -50.0)))
    await stack.start()
    amp = stack.amp_rig
    assert amp.sent() == ["PW?", "ZM?", "MV?", "SI?", "Z2?"]
    desired = amp.amp.desired(MAIN)
    assert desired is not None and (desired.on, desired.input, desired.level) == (
        True,
        "cd",
        dbl(-40.0),
    )
    mark = amp.mark()
    await amp.advance(stack.cfg.schedule.standby_delay_s + 1)
    await stack.settle()
    # Nothing saved: the resume level is the level the amp was at, so no MV is needed.
    assert amp.sets_since(mark) == ["ZMOFF", "PWSTANDBY"]
    assert not amp.model.power


async def test_restart_in_standby_pushes_nothing(make_stack: Callable[..., Stack]) -> None:
    stack = await make_stack().start()
    assert stack.amp_rig.sent() == ["PW?"]
    assert stack.amp_rig.amp.desired(MAIN) is None
    await stack.amp_rig.advance(stack.cfg.schedule.standby_delay_s + 1)
    # Only PW? queries (the initial read + keepalives in standby): nothing else pushed.
    assert all(cmd == "PW?" for cmd in stack.amp_rig.sent())


async def test_restart_with_the_record_player_on_adopts_the_knob_into_the_held_zone(
    make_stack: Callable[..., Stack],
) -> None:
    # Someone had switched main to DVD before the restart; the record player is still on.
    stack = await make_stack(
        saved=record_saved(dbl(-50.0)),
        power=True,
        zones=zones((True, "DVD", -50.0), (False, "CD", -50.0)),
    ).start()
    amp = stack.amp_rig
    mark = amp.mark()
    amp.model.knob(MAIN, dbl(-45.0))
    await stack.settle()
    assert amp.sent_since(mark) == []
    # Adopted into the held zone's reported state: the policy's phono isn't marked done.
    desired = amp.amp.desired(MAIN)
    assert desired is not None and (desired.on, desired.input, desired.level) == (
        True,
        "dvd",
        dbl(-45.0),
    )
    curve = VolumeCurve.for_zone(stack.cfg.amp.zones[MAIN])
    assert stack.controller.status.volume_pct == curve.to_pct(dbl(-45.0))

    # The Volume slider takes the zone: now phono is sent.  Zone 2 is also unholded
    # (record-player zone) and gets turned on at the offset level.
    await stack.post(HaCommand("volume", pct=curve.to_pct(dbl(-45.0))))
    assert amp.sets_since(mark) == ["SIPHONO", "Z2ON", "Z2PHONO", "Z223"]

    # Record player off: both zones off (Zone 2 resumes at the saved level first), standby.
    await stack.post(HaCommand("record_player", on=False))
    assert amp.sets_since(mark) == [
        "SIPHONO",
        "Z2ON",
        "Z2PHONO",
        "Z223",
        "ZMOFF",
        "Z220",
        "Z2OFF",
        "PWSTANDBY",
    ]


async def test_adopting_into_a_held_zone_with_nothing_pushed_only_moves_the_level_target(
    make_stack: Callable[..., Stack],
) -> None:
    stack = await make_stack(saved=record_saved(dbl(-50.0))).start()  # amp in standby
    assert stack.amp_rig.amp.desired(MAIN) is None
    stack.controller.on_amp_external(MAIN, ZoneState(True, "cd", LevelRange.at(dbl(-40.0))))
    assert stack.amp_rig.amp.desired(MAIN) is None
    curve = VolumeCurve.for_zone(stack.cfg.amp.zones[MAIN])
    assert stack.controller.status.volume_pct == curve.to_pct(dbl(-40.0))


async def test_airplay_session_over_serial(make_stack: Callable[..., Stack]) -> None:
    stack = await make_stack(zones=zones((False, "DVD", -60.0), (False, "DVD", -60.0))).start()
    amp = stack.amp_rig
    main_curve = VolumeCurve.for_zone(stack.cfg.amp.zones[MAIN])
    zone2_curve = VolumeCurve.for_zone(stack.cfg.amp.zones[ZONE2])
    offset = stack.cfg.target("stereo").zone2_offset_db
    assert offset is not None

    def levels(airplay_db: float) -> list[str]:
        main = main_curve.from_airplay(airplay_db)
        return [encode_level(MAIN, main), encode_level(ZONE2, zone2_curve.offset(main, offset))]

    await stack.post(ReceiverEvent("stereo", "volume", -15.0))
    await stack.post(ReceiverEvent("stereo", "active_start"))
    main_set, zone2_set = levels(-15.0)
    assert amp.sets_since(0) == ["PWON", "ZMON", "SICD", main_set, "Z2ON", "Z2CD", zone2_set]
    mark = amp.mark()
    await stack.post(ReceiverEvent("stereo", "volume", -5.0))
    assert amp.sent_since(mark) == levels(-5.0)  # one exact set per zone
    # A knob on main: adopted, Zone 2 left where it is (Option 1).
    mark = amp.mark()
    zone2_level = amp.model.zones[ZONE2].level
    amp.model.knob(MAIN, dbl(-30.0))
    await stack.settle()
    assert amp.sent_since(mark) == []
    assert stack.controller.status.volume_pct == main_curve.to_pct(dbl(-30.0))
    assert amp.model.zones[ZONE2].level == zone2_level


async def test_a_session_on_one_zone_after_a_restart_in_standby_ends_in_standby(
    make_stack: Callable[..., Stack],
) -> None:
    # Restarted in standby (zones held: nothing known to push), both zones remembered on.
    stack = await make_stack(zones=zones((True, "CD", -50.0), (True, "CD", -50.0))).start()
    amp = stack.amp_rig
    await stack.post(HaCommand("record_player", on=True))
    assert amp.model.on(ZONE2)  # record player now takes Zone 2 too
    await stack.post(HaCommand("record_player", on=False))
    await amp.advance(stack.cfg.schedule.standby_delay_s + 1)
    await stack.settle()
    assert amp.sets_since(0)[-1] == "PWSTANDBY"
    assert not amp.model.power
