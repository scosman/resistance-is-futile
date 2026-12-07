"""The Controller on `SerialAmp` (model amp, virtual time): what the amp's read changes at
startup, adoption into zones that are still held, and the all_denon layout end to end (the
Kitchen switch as main's surround mode, outdoor on Zone 2, the Outdoor volume slider)."""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from serial_rig import MAIN, ZONE2, SerialRig, dbl, serial_config, surround_config, zones

from stereo.amp.model import LevelRange, ZoneState
from stereo.config import Config
from stereo.control.controller import Controller, ControllerStatus
from stereo.control.curve import VolumeCurve
from stereo.control.store import SavedState
from stereo.events import HaCommand, ReceiverEvent
from stereo.serial.protocol import encode_level


class Stack:
    def __init__(self, saved: SavedState | None, cfg: Config | None = None, **amp: Any) -> None:
        self.amp_rig = SerialRig(cfg or serial_config(), **amp)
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
    assert amp.sent() == ["PW?", "ZM?", "MV?", "SI?", "MS?", "Z2?"]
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


# --- all_denon.toml: the Kitchen switch as main's surround mode, outdoor on Zone 2 ------------
# architecture.md lists these Controller cases under tests/control/test_controller.py; that rig
# is IR-only and `[amp.surround]` needs the serial driver, so they run here, end to end.

KON, KOFF = "7CH STEREO", "STEREO"
KITCHEN_ON = HaCommand("kitchen_speakers", on=True)
KITCHEN_OFF = HaCommand("kitchen_speakers", on=False)
RECORD_ON = HaCommand("record_player", on=True)
RECORD_OFF = HaCommand("record_player", on=False)


def modes_only(sent: list[str]) -> list[str]:
    return [cmd for cmd in sent if cmd.startswith("MS")]


def zone2_cmds(sent: list[str]) -> list[str]:
    return [cmd for cmd in sent if cmd.startswith("Z2")]


async def all_denon(make_stack: Callable[..., Stack], **amp: Any) -> Stack:
    """Standby; main last on CD, Zone 2 last on DVD (so the AirPlay inputs are sent); every input
    in STEREO (the fake's default)."""
    amp.setdefault("zones", zones((False, "CD", -60.0), (False, "DVD", -60.0)))
    return await make_stack(cfg=surround_config(), **amp).start()


async def stereo_playing(make_stack: Callable[..., Stack]) -> Stack:
    stack = await all_denon(make_stack)
    await stack.post(ReceiverEvent("stereo", "volume", -15.0))
    await stack.post(ReceiverEvent("stereo", "active_start"))
    return stack


def desired_mode(stack: Stack) -> str | None:
    d = stack.amp_rig.amp.desired(MAIN)
    assert d is not None
    return d.surround


async def test_stereo_start_plays_dvd_in_7ch_stereo(make_stack: Callable[..., Stack]) -> None:
    stack = await stereo_playing(make_stack)
    amp = stack.amp_rig
    main = VolumeCurve.for_zone(stack.cfg.amp.zones[MAIN]).from_airplay(-15.0)
    assert amp.sets_since(0) == ["PWON", "ZMON", "SIDVD", encode_level(MAIN, main), "MS7CH STEREO"]
    assert amp.model.reported_mode == "5CH STEREO"
    assert stack.controller.status.amp.zones[MAIN].surround == "5CH STEREO"
    assert not amp.model.on(ZONE2)
    assert desired_mode(stack) == KON


async def test_kitchen_switch_changes_mains_mode_and_never_touches_zone2(
    make_stack: Callable[..., Stack],
) -> None:
    stack = await stereo_playing(make_stack)
    amp = stack.amp_rig
    mark = amp.mark()
    await stack.post(KITCHEN_OFF)
    assert amp.sets_since(mark) == ["MSSTEREO"]
    assert desired_mode(stack) == KOFF and not stack.controller.status.kitchen_on
    await stack.post(KITCHEN_ON)
    assert amp.sets_since(mark) == ["MSSTEREO", "MS7CH STEREO"]
    assert zone2_cmds(amp.sent_since(mark)) == []
    assert stack.controller.status.kitchen_on


async def test_record_player_rereads_the_mode_and_release_parks_before_off(
    make_stack: Callable[..., Stack],
) -> None:
    stack = await stereo_playing(make_stack)
    amp = stack.amp_rig
    mark = amp.mark()
    await stack.post(RECORD_ON)
    # Phono recalls its own mode (STEREO): read after the input change, then set.
    assert amp.sent_since(mark) == ["SIPHONO", "MS?", "MS7CH STEREO"]
    assert desired_mode(stack) == KON
    await stack.post(KITCHEN_OFF)  # applies to the record player too
    assert amp.sets_since(mark)[-1] == "MSSTEREO"
    mark = amp.mark()
    await stack.post(RECORD_OFF)  # back to Stereo (playing); a new session: kitchen on
    assert amp.sent_since(mark) == ["SIDVD", "MS?"]  # DVD recalls 7CH STEREO (rule D)
    assert stack.controller.status.kitchen_on
    assert zone2_cmds(amp.sets_since(0)) == []

    await stack.post(KITCHEN_OFF)
    await stack.post(ReceiverEvent("stereo", "pause"))
    mark = amp.mark()
    await amp.advance(stack.cfg.schedule.standby_delay_s + 1)
    await stack.settle()
    assert amp.sets_since(mark) == ["MS7CH STEREO", "ZMOFF", "PWSTANDBY"]  # park (D9)
    assert desired_mode(stack) == KON
    assert stack.controller.status.kitchen_on  # the session ended


async def test_kitchen_off_while_idle_holds_for_the_next_start(
    make_stack: Callable[..., Stack],
) -> None:
    stack = await all_denon(make_stack)
    amp = stack.amp_rig
    await stack.post(KITCHEN_OFF)
    assert amp.sent() == ["PW?"]  # main held, nothing sent
    await stack.post(ReceiverEvent("stereo", "active_start"))
    assert desired_mode(stack) == KOFF
    assert modes_only(amp.sets_since(0)) == []  # DVD is in STEREO already
    await stack.post(ReceiverEvent("stereo", "active_end"))
    await amp.advance(stack.cfg.schedule.standby_delay_s + 1)
    await stack.settle()
    assert stack.controller.status.kitchen_on
    mark = amp.mark()
    await stack.post(ReceiverEvent("stereo", "active_start"))
    assert desired_mode(stack) == KON
    assert amp.sets_since(mark) == ["PWON", "ZMON"]  # parked in 7CH STEREO: no mode change


async def test_kitchen_toggle_unholds_main_held_with_the_record_player(
    make_stack: Callable[..., Stack],
) -> None:
    stack = await make_stack(
        saved=record_saved(dbl(-50.0)),
        cfg=surround_config(),
        power=True,
        zones=zones((True, "DVD", -50.0), (False, "CD", -50.0)),
    ).start()
    amp = stack.amp_rig
    mark = amp.mark()
    await stack.post(KITCHEN_OFF)
    assert amp.sent_since(mark) == ["SIPHONO", "MS?"]  # Phono is in STEREO: nothing to set
    await stack.post(KITCHEN_ON)
    assert amp.sent_since(mark) == ["SIPHONO", "MS?", "MS7CH STEREO"]
    assert zone2_cmds(amp.sets_since(0)) == []


async def test_outdoor_alone_wakes_the_amp_for_zone2_and_ends_in_standby(
    make_stack: Callable[..., Stack],
) -> None:
    stack = await all_denon(make_stack)
    amp = stack.amp_rig
    zone2 = VolumeCurve.for_zone(stack.cfg.amp.zones[ZONE2])
    await stack.post(ReceiverEvent("outdoor", "volume", 0.0))
    await stack.post(ReceiverEvent("outdoor", "active_start"))
    assert amp.sets_since(0) == ["PWON", "Z2ON", "Z2CD", encode_level(ZONE2, zone2.cap_level)]
    assert zone2.cap_level == dbl(-9.0)
    assert not amp.model.on(MAIN)
    mark = amp.mark()
    await stack.post(ReceiverEvent("outdoor", "volume", -15.0))
    assert amp.sets_since(mark) == [encode_level(ZONE2, zone2.from_airplay(-15.0))]
    await stack.post(ReceiverEvent("outdoor", "pause"))
    mark = amp.mark()
    await amp.advance(stack.cfg.schedule.standby_delay_s + 1)
    await stack.settle()
    assert amp.sets_since(mark) == ["Z2OFF", "PWSTANDBY"]


async def test_outdoor_and_stereo_play_together_independently(
    make_stack: Callable[..., Stack],
) -> None:
    stack = await stereo_playing(make_stack)
    amp = stack.amp_rig
    mark = amp.mark()
    await stack.post(ReceiverEvent("outdoor", "active_start"))
    assert [cmd for cmd in amp.sets_since(mark) if not cmd.startswith("Z2")] == []
    await stack.post(KITCHEN_OFF)
    await stack.post(ReceiverEvent("stereo", "pause"))
    await amp.advance(stack.cfg.schedule.standby_delay_s + 1)
    await stack.settle()
    assert amp.model.on(ZONE2) and not amp.model.on(MAIN)  # outdoor still playing
    assert amp.model.power


async def test_outdoor_volume_slider_moves_zone2_until_the_next_airplay_volume(
    make_stack: Callable[..., Stack],
) -> None:
    stack = await stereo_playing(make_stack)
    amp = stack.amp_rig
    zone2 = VolumeCurve.for_zone(stack.cfg.amp.zones[ZONE2])
    await stack.post(ReceiverEvent("outdoor", "volume", -15.0))
    await stack.post(ReceiverEvent("outdoor", "active_start"))
    main_level = amp.model.zones[MAIN].level
    mark = amp.mark()
    await stack.post(HaCommand("zone2_volume", pct=25.0))
    assert amp.sets_since(mark) == [encode_level(ZONE2, zone2.from_pct(25.0))]
    assert amp.model.zones[MAIN].level == main_level  # the slider controls Zone 2 only
    assert stack.controller.status.zone2_volume_pct == zone2.to_pct(zone2.from_pct(25.0))
    await stack.post(ReceiverEvent("outdoor", "volume", -15.0))
    assert amp.model.zones[ZONE2].level == zone2.from_airplay(-15.0)  # AirPlay takes over
    assert stack.controller.status.zone2_volume_pct == zone2.to_pct(zone2.from_airplay(-15.0))


async def test_outdoor_volume_slider_while_idle_sends_nothing(
    make_stack: Callable[..., Stack],
) -> None:
    stack = await all_denon(make_stack)
    await stack.post(HaCommand("zone2_volume", pct=50.0))
    assert stack.amp_rig.sent() == ["PW?"]
    zone2 = VolumeCurve.for_zone(stack.cfg.amp.zones[ZONE2])
    assert stack.controller.status.zone2_volume_pct == zone2.to_pct(zone2.from_pct(50.0))


async def test_outdoor_alone_from_standby_with_main_last_on(
    make_stack: Callable[..., Stack],
) -> None:
    """Regression: the live failure where outdoor alone looped on PWON because the wake
    brought main back and ZMOFF (before Z2ON) put the amp back in standby."""
    # Main was the last zone on; both off now (standby).
    stack = await all_denon(make_stack, zones=zones((True, "DVD", -60.0), (False, "DVD", -60.0)))
    amp = stack.amp_rig
    zone2 = VolumeCurve.for_zone(stack.cfg.amp.zones[ZONE2])
    await stack.post(ReceiverEvent("outdoor", "volume", -15.0))
    await stack.post(ReceiverEvent("outdoor", "active_start"))
    # Exactly one PWON (no loop), Zone 2 on at its level, main off, amp on.
    pwon_count = sum(1 for cmd in amp.sent() if cmd == "PWON")
    assert pwon_count == 1
    assert amp.model.on(ZONE2)
    assert not amp.model.on(MAIN)
    assert amp.model.power
    z2_level = encode_level(ZONE2, zone2.from_airplay(-15.0))
    sets = amp.sets_since(0)
    assert "Z2ON" in sets and "Z2CD" in sets and z2_level in sets
    # Zone 2 on comes before main off (the fix).
    assert sets.index("Z2ON") < sets.index("ZMOFF")
    # Outdoor ends: standby after the delay.
    await stack.post(ReceiverEvent("outdoor", "pause"))
    await amp.advance(stack.cfg.schedule.standby_delay_s + 1)
    await stack.settle()
    # Z2OFF triggers auto-standby (main is already off): the service sees PWSTANDBY and
    # does not need to send one.
    assert not amp.model.power


async def test_standby_delay_is_1_min_on_all_denon(
    make_stack: Callable[..., Stack],
) -> None:
    """The all_denon config overrides standby_delay_s to 60 s."""
    stack = await all_denon(make_stack)
    assert stack.cfg.schedule.standby_delay_s == 60
