"""Controller scenarios (controller.md, Tests), in virtual time down to `FakeDenonAmp`."""

import logging
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from amp.rig import MAIN, ZONE2, make_config, truth

from stereo.amp.model import LevelRange, ZoneDesired, ZoneId, ZoneState
from stereo.config import validate_config
from stereo.control.curve import VolumeCurve, valid_airplay_db
from stereo.control.store import SavedState
from stereo.events import HaCommand, ReceiverEvent, TimerEvent
from stereo.ir.fake import FakeZoneState

from .conftest import MakeRig
from .rig import ControllerRig, saved_exact

STANDBY_S = 300
# Option 1 curves: AirPlay -15 dB → main -37.5 dB (-75), Zone 2 = main - 11.5 dB = -49 dB (-98).
DB_MID, MAIN_MID, ZONE2_MID = -15.0, -75, -98
DB_LOUDER, MAIN_LOUDER = -11.25, -60  # main -30 dB
UP, DOWN = "MAIN_VOL_UP", "MAIN_VOL_DOWN"
Z2UP, Z2DOWN = "ZONE2_VOL_UP", "ZONE2_VOL_DOWN"
FIX = HaCommand("fix_volume")
MAIN_RESYNC = [("MAIN_ON", 1), ("MAIN_INPUT_cd", 1)]
"""What Fix re-sends first for main playing AirPlay (Option 1: input cd)."""
RECORD_ON, RECORD_OFF = HaCommand("record_player", on=True), HaCommand("record_player", on=False)
KITCHEN_ON = HaCommand("kitchen_speakers", on=True)
KITCHEN_OFF = HaCommand("kitchen_speakers", on=False)


def on(level: int, input: str = "cd") -> FakeZoneState:
    return truth(on=True, input=input, level=level)


def off(level: int, input: str = "cd") -> FakeZoneState:
    return truth(on=False, input=input, level=level)


IDLE = {MAIN: off(MAIN_MID), ZONE2: off(ZONE2_MID)}
"""Standby, state exact, both zones at the AirPlay input and at the AirPlay -15 dB levels."""


def idle() -> dict:
    return {zone: FakeZoneState(z.on, z.input, z.level) for zone, z in IDLE.items()}


async def started(make_crig: MakeRig, **kwargs: Any) -> ControllerRig:
    kwargs.setdefault("zones", idle())
    kwargs.setdefault("airplay_db", {"stereo": DB_MID})
    return await make_crig(**kwargs).start()


async def play(rig: ControllerRig, target: str = "stereo") -> None:
    await rig.receiver(target, "active_start")
    await rig.settle()


def presses(sent: list[tuple[str, int]]) -> list[str]:
    return [name for name, n in sent for _ in range(n)]


def per_zone(data: dict[str, Any]) -> Any:
    return validate_config(data, source="per zone")


# --- start -------------------------------------------------------------------------------


async def test_startup_sends_nothing(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await rig.settle()
    await rig.advance(3600)
    assert rig.sent() == []


async def test_fast_start_sends_only_zone_on(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await play(rig)
    assert rig.sent() == [("MAIN_ON", 1), ("ZONE2_ON", 1)]
    assert rig.status.playing["stereo"]


async def test_slow_start_settles_then_goes_to_the_latest_volume(make_crig: MakeRig) -> None:
    zones = {MAIN: off(-100, input="phono"), ZONE2: off(ZONE2_MID)}
    rig = await started(make_crig, zones=zones)
    await rig.receiver("stereo", "active_start")
    for db in (-20.0, -12.0, DB_LOUDER):  # a volume burst during the settle
        await rig.advance(1.0)
        await rig.receiver("stereo", "volume", db)
    await rig.settle()
    main = rig.sent_since(0, "MAIN")
    assert main[:2] == [("MAIN_ON", 1), ("MAIN_INPUT_cd", 1)]
    assert presses(main[2:]) == [UP] * (MAIN_LOUDER + 100)
    assert rig.truth(MAIN) == on(MAIN_LOUDER)
    assert rig.truth(ZONE2).level == -84  # main -30 dB - 11.5 dB, on Zone 2's 1 dB grid (quieter)


async def test_volume_before_active_start_is_the_starting_level(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await rig.receiver("stereo", "volume", DB_LOUDER)
    await rig.settle()
    assert rig.sent() == []  # not playing: nothing moves
    await play(rig)
    assert rig.truth(MAIN).level == MAIN_LOUDER


async def test_volume_burst_is_one_sequence(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await play(rig)
    mark = rig.mark()
    for i in range(1, 21):
        await rig.receiver("stereo", "volume", DB_MID + i * 0.25)  # one main press each
        last_event = rig.clock.monotonic()
        await rig.advance(0.015)
    await rig.settle()
    assert presses(rig.sent_since(mark, "MAIN")) == [UP] * 20
    assert rig.amp_rig.transport.sends[mark].t == pytest.approx(last_event + 0.2)


async def test_new_target_mid_sequence_reverses(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await play(rig)
    mark = rig.mark()
    await rig.receiver("stereo", "volume", 0.0)
    await rig.advance(1.0)  # first chunk on the air
    await rig.receiver("stereo", "volume", -30.0)
    await rig.settle()
    sent = presses(rig.sent_since(mark, "MAIN"))
    assert sent[:4] == [UP] * 4
    assert set(sent[4:]) == {DOWN}
    assert rig.truth(MAIN).level == -135


# --- standby -------------------------------------------------------------------------------


async def test_pause_then_standby_repairs_and_powers_off(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await play(rig)
    await rig.receiver("stereo", "pause")
    await rig.advance(STANDBY_S - 1)
    mark = rig.mark()
    assert rig.sent_since(mark) == []
    await rig.advance(1)
    await rig.settle()
    assert rig.sent_since(mark, "MAIN") == [
        ("MAIN_PRESET_M40", 1),
        (UP, 4),
        (UP, 1),
        ("MAIN_OFF", 1),
    ]
    assert rig.sent_since(mark, "ZONE2") == [
        ("ZONE2_PRESET_M40", 1),
        (Z2DOWN, 4),
        (Z2DOWN, 4),
        (Z2DOWN, 1),
        ("ZONE2_OFF", 1),
    ]
    assert rig.truth(MAIN) == off(MAIN_MID) and rig.truth(ZONE2) == off(ZONE2_MID)
    assert rig.believed(MAIN) == ZoneState(False, "cd", LevelRange.at(MAIN_MID))


async def test_standby_repair_with_the_floor_method(make_crig: MakeRig) -> None:
    floor = {"anchor": "floor"}
    rig = await started(make_crig, zone_cfg={"main": floor, "zone2": floor}, presets_work=False)
    await play(rig)
    await rig.receiver("stereo", "active_end")
    mark = rig.mark()
    await rig.advance(STANDBY_S)
    await rig.settle()
    main = presses(rig.sent_since(mark, "MAIN"))
    floor_presses = MAIN_MID - (-161) + 2
    assert main == [DOWN] * floor_presses + [UP] * (MAIN_MID + 161) + ["MAIN_OFF"]
    assert rig.truth(MAIN) == off(MAIN_MID)


async def test_resume_within_the_delay_sends_nothing(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await play(rig)
    mark = rig.mark()
    await rig.receiver("stereo", "pause")
    await rig.advance(240)
    await rig.receiver("stereo", "resume")
    await rig.advance(3600)
    assert rig.sent_since(mark) == []
    assert rig.truth(MAIN).on and rig.truth(ZONE2).on


async def test_a_second_pause_does_not_extend_standby(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await play(rig)
    await rig.receiver("stereo", "pause")
    await rig.advance(200)
    await rig.receiver("stereo", "active_end")
    await rig.advance(100)
    await rig.settle()
    assert not rig.truth(MAIN).on


async def test_process_exit_is_like_active_end(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await play(rig)
    await rig.receiver("stereo", "process_exited")
    assert not rig.status.playing["stereo"]
    await rig.advance(STANDBY_S)
    await rig.settle()
    assert not rig.truth(MAIN).on and not rig.truth(ZONE2).on


async def test_stale_standby_event_is_ignored(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await play(rig)
    await rig.receiver("stereo", "pause")
    await rig.receiver("stereo", "resume")
    rig.controller.post(TimerEvent("standby", MAIN))  # as if it fired just before the resume
    await rig.settle()
    assert rig.truth(MAIN).on


# --- options ---------------------------------------------------------------------------------


async def test_option1_zone2_follows_main_at_the_offset(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await play(rig)
    for db, main in ((-30.0, -135), (0.0, -15), (-144.0, -135)):
        await rig.receiver("stereo", "volume", db)
        await rig.settle()
        assert rig.truth(MAIN).level == main
        assert rig.truth(ZONE2).level == max(main - 23, -140)
    assert rig.truth(ZONE2).level <= rig.cfg.amp.zones[ZONE2].cap_level


async def test_per_zone_targets_are_independent(
    make_crig: MakeRig, per_zone_data: dict[str, Any]
) -> None:
    cfg = per_zone(per_zone_data)
    zone2_min = cfg.amp.zones[ZONE2].min_level  # the outdoor curve's bottom
    zones = {MAIN: off(-80, input="dvd"), ZONE2: off(zone2_min)}
    rig = await started(make_crig, cfg=cfg, zones=zones, airplay_db={"stereo": -20.0})
    await play(rig, "outdoor")
    assert rig.sent() == [("ZONE2_ON", 1)]
    await rig.receiver("outdoor", "volume", -30.0)
    await play(rig, "stereo")
    await rig.receiver("outdoor", "pause")
    await rig.advance(STANDBY_S)
    await rig.settle()
    assert not rig.truth(ZONE2).on
    assert rig.truth(ZONE2).level == zone2_min
    assert rig.truth(MAIN) == on(-95, input="dvd")  # AirPlay -20 on main's curve


async def test_outdoor_volume_slider_on_the_per_zone_layout(
    make_crig: MakeRig, per_zone_data: dict[str, Any]
) -> None:
    zones = {MAIN: off(-80, input="dvd"), ZONE2: off(-100)}
    rig = await started(
        make_crig,
        cfg=per_zone(per_zone_data),
        zones=zones,
        airplay_db={"stereo": -20.0, "outdoor": -15.0},
    )
    zone2_curve = VolumeCurve.for_zone(rig.cfg.amp.zones[ZONE2])
    await rig.command(HaCommand("zone2_volume", pct=75.0))  # idle: the level target only
    await rig.settle()
    assert rig.sent() == []
    # On the slider's scale, in Zone 2's whole-dB steps.
    assert rig.status.zone2_volume_pct == zone2_curve.to_pct(zone2_curve.from_pct(75.0))
    await play(rig, "outdoor")  # comes on at its AirPlay level
    assert rig.truth(ZONE2) == on(zone2_curve.from_airplay(-15.0))
    await rig.command(HaCommand("zone2_volume", pct=75.0))
    await rig.settle()
    assert rig.truth(ZONE2).level == zone2_curve.from_pct(75.0)
    assert not rig.truth(MAIN).on  # Zone 2 only
    await rig.receiver("outdoor", "volume", -15.0)  # the next AirPlay volume takes over
    await rig.settle()
    assert rig.truth(ZONE2).level == zone2_curve.from_airplay(-15.0)
    assert rig.status.zone2_volume_pct == zone2_curve.to_pct(zone2_curve.from_airplay(-15.0))


async def test_outdoor_volume_slider_is_ignored_on_option1(
    make_crig: MakeRig, caplog: pytest.LogCaptureFixture
) -> None:
    rig = await started(make_crig)
    await play(rig)
    before = rig.status
    mark = rig.mark()
    with caplog.at_level(logging.INFO):
        await rig.command(HaCommand("zone2_volume", pct=100.0))
        await rig.settle()
    assert rig.sent_since(mark) == []
    assert rig.status == before
    assert "Zone 2 volume slider needs Zone 2's own target; ignored" in caplog.text


# --- kitchen speakers (Zone 2 switch) ------------------------------------------------------


async def test_kitchen_off_while_playing_turns_zone2_off_and_main_plays_on(
    make_crig: MakeRig,
) -> None:
    rig = await started(make_crig)
    await play(rig)
    assert rig.status.kitchen_on
    await rig.command(KITCHEN_OFF)
    await rig.settle()
    assert not rig.status.kitchen_on
    assert not rig.truth(ZONE2).on
    assert rig.truth(MAIN) == on(MAIN_MID)
    # AirPlay volume still moves main only; Zone 2 stays off.
    await rig.receiver("stereo", "volume", DB_LOUDER)
    await rig.settle()
    assert rig.truth(MAIN).level == MAIN_LOUDER
    assert not rig.truth(ZONE2).on


async def test_kitchen_on_while_playing_joins_at_the_offset(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await play(rig)
    await rig.command(KITCHEN_OFF)
    await rig.receiver("stereo", "volume", DB_LOUDER)
    await rig.settle()
    await rig.command(KITCHEN_ON)
    await rig.settle()
    assert rig.status.kitchen_on
    # Zone 2 offset = zone2_offset_db * 2 = -23 levels, but Zone 2 step is 2, so -83 → -84.
    assert rig.truth(ZONE2) == on(MAIN_LOUDER - 24)


async def test_kitchen_off_holds_through_a_short_pause(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await play(rig)
    await rig.command(KITCHEN_OFF)
    await rig.receiver("stereo", "pause")
    await rig.receiver("stereo", "active_end")
    await rig.advance(STANDBY_S - 60)
    await play(rig)
    assert not rig.status.kitchen_on
    assert rig.truth(MAIN).on and not rig.truth(ZONE2).on


async def test_kitchen_comes_back_on_for_the_next_session(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await play(rig)
    await rig.command(KITCHEN_OFF)
    await rig.receiver("stereo", "pause")
    await rig.advance(STANDBY_S)
    await rig.settle()
    assert rig.status.kitchen_on  # back on as the stereo goes to standby
    assert not rig.truth(MAIN).on
    await play(rig)
    assert rig.truth(MAIN).on and rig.truth(ZONE2).on


async def test_kitchen_off_while_idle_holds_for_a_start_within_the_delay(
    make_crig: MakeRig,
) -> None:
    rig = await started(make_crig)
    await rig.command(KITCHEN_OFF)
    await rig.advance(60)
    await play(rig)
    assert not rig.status.kitchen_on
    assert rig.sent() == [("MAIN_ON", 1)]
    assert not rig.truth(ZONE2).on


async def test_kitchen_off_while_idle_expires(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await rig.command(KITCHEN_OFF)
    await rig.advance(STANDBY_S)
    assert rig.status.kitchen_on
    await play(rig)
    assert rig.truth(MAIN).on and rig.truth(ZONE2).on


async def test_kitchen_on_while_paused_gets_a_standby_timer(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await play(rig)
    await rig.command(KITCHEN_OFF)
    await rig.receiver("stereo", "pause")
    await rig.settle()
    await rig.command(KITCHEN_ON)
    await rig.settle()
    assert rig.truth(ZONE2).on
    await rig.advance(STANDBY_S)
    await rig.settle()
    assert not rig.truth(MAIN).on and not rig.truth(ZONE2).on


async def test_kitchen_off_with_the_record_player_on(make_crig: MakeRig) -> None:
    """The record player has both zones; turning kitchen off releases Zone 2."""
    rig = await started(make_crig)
    await rig.command(RECORD_ON)
    await rig.settle()
    assert rig.truth(ZONE2).on and rig.truth(ZONE2).input == "phono"
    await rig.command(KITCHEN_OFF)
    await rig.settle()
    assert not rig.truth(ZONE2).on
    assert rig.truth(MAIN) == on(MAIN_MID, input="phono")


# --- record player -----------------------------------------------------------------------


async def test_record_player_on_off_from_standby(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await rig.command(RECORD_ON)
    await rig.settle()
    # Both zones go to Phono (sources aligned).
    main_sent = rig.sent_since(0, "MAIN")
    zone2_sent = rig.sent_since(0, "ZONE2")
    assert main_sent[:2] == [("MAIN_ON", 1), ("MAIN_INPUT_phono", 1)]
    assert zone2_sent[0] == ("ZONE2_ON", 1)
    assert ("ZONE2_INPUT_phono", 1) in zone2_sent
    assert rig.truth(MAIN) == on(MAIN_MID, input="phono")
    assert rig.truth(ZONE2).on and rig.truth(ZONE2).input == "phono"
    assert rig.status.record_on

    await rig.command(HaCommand("volume", pct=75.0))  # AirPlay -7.5 → main -22.5 dB
    await rig.settle()
    assert rig.truth(MAIN).level == -45
    assert rig.status.volume_pct == pytest.approx(75.0)

    await rig.command(RECORD_OFF)
    await rig.settle()
    # Both zones return to the AirPlay level and turn off.
    assert not rig.truth(MAIN).on
    assert not rig.truth(ZONE2).on
    assert rig.truth(MAIN) == off(MAIN_MID)
    # Zone 2 input restored to cd (AirPlay).
    assert rig.truth(ZONE2).input == "cd"


async def test_airplay_after_a_loud_record_session_starts_at_the_airplay_level(
    make_crig: MakeRig,
) -> None:
    rig = await started(make_crig)
    await rig.command(RECORD_ON)
    await rig.command(HaCommand("volume", pct=85.0))
    await rig.settle()
    assert rig.truth(MAIN).level == -33
    await rig.command(RECORD_OFF)
    await rig.settle()
    mark = rig.mark()
    await play(rig)
    assert rig.sent_since(mark) == [("MAIN_ON", 1), ("ZONE2_ON", 1)]  # fast path, at -37.5 dB
    assert rig.truth(MAIN) == on(MAIN_MID)


async def test_idle_slider_is_not_restored_by_the_nightly_repair(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await rig.command(HaCommand("volume", pct=85.0))
    await rig.advance(await hours_to_nightly(rig))
    await rig.settle()
    assert rig.sent()[-1] == ("POWER_OFF", 1)
    assert rig.truth(MAIN) == off(MAIN_MID)
    await rig.command(RECORD_ON)  # the idle slider setting is still the next record level
    await rig.settle()
    assert rig.truth(MAIN) == on(-33, input="phono")


async def test_slider_after_record_off_is_not_restored_by_the_repair(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await rig.command(RECORD_ON)
    await rig.settle()
    await rig.command(RECORD_OFF)  # repair under way
    await rig.command(HaCommand("volume", pct=85.0))
    await rig.settle()
    assert rig.truth(MAIN) == off(MAIN_MID)


async def test_slider_during_airplay_is_not_restored_by_the_standby_repair(
    make_crig: MakeRig,
) -> None:
    rig = await started(make_crig)
    await play(rig)
    await rig.command(HaCommand("volume", pct=85.0))
    await rig.settle()
    await rig.receiver("stereo", "pause")
    await rig.advance(STANDBY_S)
    await rig.settle()
    assert rig.truth(MAIN) == off(MAIN_MID)
    mark = rig.mark()
    await play(rig)
    assert rig.sent_since(mark) == [("MAIN_ON", 1), ("ZONE2_ON", 1)]


async def test_record_volume_moves_main_while_airplay_plays(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await play(rig)
    await rig.command(HaCommand("volume", pct=0.0))
    await rig.settle()
    assert rig.truth(MAIN).level == -135
    assert rig.truth(ZONE2).level == ZONE2_MID  # the slider controls main only
    await rig.receiver("stereo", "volume", DB_MID)
    await rig.settle()
    assert rig.truth(MAIN).level == MAIN_MID  # the next AirPlay volume takes over again


async def test_record_volume_while_idle_is_the_next_record_level(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await rig.command(HaCommand("volume", pct=75.0))
    await rig.settle()
    assert rig.sent() == []
    await rig.command(RECORD_ON)
    await rig.settle()
    assert rig.truth(MAIN) == on(-45, input="phono")


async def test_record_auto_off(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await rig.command(RECORD_ON)
    await rig.advance(4 * 3600 - 1)
    assert rig.truth(MAIN).on and rig.status.record_on
    await rig.advance(1)
    await rig.settle()
    assert not rig.status.record_on
    assert rig.truth(MAIN) == off(MAIN_MID)


async def test_airplay_start_keeps_the_record_player_on(make_crig: MakeRig) -> None:
    """Sources aligned: both zones stay on Phono while the record player is on."""
    rig = await started(make_crig)
    await rig.command(RECORD_ON)
    await rig.settle()
    await play(rig)
    assert rig.truth(MAIN) == on(MAIN_MID, input="phono")  # main stays on phono
    assert rig.truth(ZONE2).input == "phono"  # Zone 2 stays on phono too (aligned)
    assert rig.status.record_on
    # Auto-off is still running: after 4 h the record player turns off.
    await rig.advance(4 * 3600)
    await rig.settle()
    assert not rig.status.record_on
    # AirPlay is still playing, so both zones go back to AirPlay (CD) on record off.
    assert rig.truth(MAIN) == on(MAIN_MID)
    assert rig.truth(ZONE2).input == "cd"


async def test_record_off_while_its_airplay_target_plays_hands_back(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await play(rig)
    await rig.command(RECORD_ON)  # record takes both zones (aligned on Phono)
    await rig.settle()
    assert rig.truth(MAIN).input == "phono"
    assert rig.truth(ZONE2).input == "phono"
    mark = rig.mark()
    await rig.command(RECORD_OFF)
    await rig.settle()
    # Both zones switch back to AirPlay (CD input).
    main_sent = rig.sent_since(mark, "MAIN")
    zone2_sent = rig.sent_since(mark, "ZONE2")
    assert ("MAIN_INPUT_cd", 1) in main_sent
    assert ("ZONE2_INPUT_cd", 1) in zone2_sent
    assert rig.truth(MAIN) == on(MAIN_MID)
    assert rig.truth(ZONE2).on and rig.truth(ZONE2).input == "cd"


async def test_resume_keeps_the_record_player(make_crig: MakeRig) -> None:
    """Both a flush-resume and a pause-resume keep the record player on (it always wins)."""
    rig = await started(make_crig)
    await play(rig)
    await rig.command(RECORD_ON)  # both zones → phono (aligned)
    await rig.settle()
    assert rig.truth(ZONE2).input == "phono"
    mark = rig.mark()
    await rig.receiver("stereo", "resume")  # shairport-sync after a flush (track skip)
    await rig.settle()
    assert rig.status.record_on
    assert rig.sent_since(mark) == []
    assert rig.truth(MAIN) == on(MAIN_MID, input="phono")
    assert rig.truth(ZONE2).input == "phono"
    # A resume after a pause also keeps the record player on.
    await rig.receiver("stereo", "pause")
    await rig.receiver("stereo", "resume")
    await rig.settle()
    assert rig.status.record_on
    assert rig.truth(MAIN) == on(MAIN_MID, input="phono")


async def test_airplay_volume_updates_both_zones_while_record_player_is_on(
    make_crig: MakeRig,
) -> None:
    """One volume: AirPlay volume events set the amp level on both zones under the record player,
    so the HA slider tracks the AirPlay level and Zone 2 follows at the offset."""
    rig = await started(make_crig)
    await rig.command(RECORD_ON)
    await rig.settle()
    # AirPlay starts but can't take any zone (record player has both).
    await play(rig)
    assert rig.truth(MAIN) == on(MAIN_MID, input="phono")
    assert rig.truth(ZONE2).input == "phono"
    # AirPlay volume change: both zones' levels update.
    await rig.receiver("stereo", "volume", DB_LOUDER)
    await rig.settle()
    assert rig.truth(MAIN).level == MAIN_LOUDER  # amp volume changed
    assert rig.truth(MAIN).input == "phono"  # still on phono
    # Zone 2 follows main at the offset.
    assert rig.truth(ZONE2).input == "phono"
    main = rig.cfg.amp.zones[MAIN]
    assert rig.status.volume_pct == VolumeCurve.for_zone(main).to_pct(MAIN_LOUDER)


async def test_record_off_switches_to_cd_at_once(make_crig: MakeRig) -> None:
    """Record off with no AirPlay playing: switch to CD and release (standby)."""
    rig = await started(make_crig)
    await rig.command(RECORD_ON)
    await rig.settle()
    mark = rig.mark()
    await rig.command(RECORD_OFF)
    await rig.settle()
    # Input goes to CD (AirPlay input) and the zone powers off.
    sent = rig.sent_since(mark)
    inputs = [name for name, _n in sent if "INPUT" in name]
    assert "MAIN_INPUT_cd" in inputs
    assert not rig.truth(MAIN).on


async def test_repeated_record_commands_are_ignored(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await rig.command(RECORD_OFF)
    await rig.command(RECORD_ON)
    await rig.advance(3600)
    await rig.command(RECORD_ON)  # doesn't restart the 4 h
    await rig.advance(3 * 3600)
    await rig.settle()
    assert not rig.status.record_on


# --- record player in the kitchen (Zone 2 alignment and kitchen gate) ----------------------


async def test_record_player_resets_kitchen_even_when_off(make_crig: MakeRig) -> None:
    """Kitchen off before the record player starts: record-on resets it, Zone 2 joins on Phono."""
    rig = await started(make_crig)
    await rig.command(KITCHEN_OFF)
    await rig.advance(60)  # within the standby delay: kitchen holds off
    await rig.command(RECORD_ON)
    await rig.settle()
    # Kitchen reset on record start turns kitchen back on, so Zone 2 joins.
    assert rig.status.kitchen_on
    assert rig.truth(MAIN) == on(MAIN_MID, input="phono")
    assert rig.truth(ZONE2).on and rig.truth(ZONE2).input == "phono"


async def test_kitchen_off_during_record_releases_zone2(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await rig.command(RECORD_ON)
    await rig.settle()
    assert rig.truth(ZONE2).on and rig.truth(ZONE2).input == "phono"
    await rig.command(KITCHEN_OFF)
    await rig.settle()
    assert not rig.truth(ZONE2).on
    assert rig.truth(MAIN) == on(MAIN_MID, input="phono")  # main continues


async def test_kitchen_on_during_record_joins_on_phono(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await rig.command(RECORD_ON)
    await rig.settle()
    await rig.command(KITCHEN_OFF)
    await rig.settle()
    assert not rig.truth(ZONE2).on
    await rig.command(KITCHEN_ON)
    await rig.settle()
    assert rig.truth(ZONE2).on and rig.truth(ZONE2).input == "phono"


async def test_record_on_resets_kitchen_switch(make_crig: MakeRig) -> None:
    """Turning the record player on is a new session: kitchen goes back on."""
    rig = await started(make_crig)
    await play(rig)
    await rig.command(KITCHEN_OFF)
    assert not rig.status.kitchen_on
    await rig.command(RECORD_ON)
    assert rig.status.kitchen_on
    await rig.settle()
    # Both zones are on Phono.
    assert rig.truth(MAIN).input == "phono"
    assert rig.truth(ZONE2).on and rig.truth(ZONE2).input == "phono"


async def test_record_off_resets_kitchen_switch(make_crig: MakeRig) -> None:
    """Turning the record player off ends its session: kitchen goes back on."""
    rig = await started(make_crig)
    await rig.command(RECORD_ON)
    await rig.settle()
    await rig.command(KITCHEN_OFF)
    assert not rig.status.kitchen_on
    await rig.command(RECORD_OFF)
    await rig.settle()
    assert rig.status.kitchen_on


async def test_record_off_kitchen_was_off_airplay_playing_zone2_rejoins(
    make_crig: MakeRig,
) -> None:
    """Record on, AirPlay starts, kitchen off, record off: kitchen reset takes Zone 2 to AirPlay."""
    rig = await started(make_crig)
    await rig.command(RECORD_ON)
    await rig.settle()
    await play(rig)  # AirPlay can't take any zone (record has both)
    await rig.command(KITCHEN_OFF)
    await rig.settle()
    assert not rig.truth(ZONE2).on  # released by kitchen off
    await rig.command(RECORD_OFF)
    await rig.settle()
    # Kitchen back on and AirPlay playing: Zone 2 goes to AirPlay.
    assert rig.status.kitchen_on
    assert rig.truth(MAIN) == on(MAIN_MID)
    assert rig.truth(ZONE2).on and rig.truth(ZONE2).input == "cd"


async def test_record_zone2_level_follows_main_at_offset(make_crig: MakeRig) -> None:
    """Zone 2 under the record player uses the same zone2_offset_db as AirPlay."""
    rig = await started(make_crig)
    await rig.command(RECORD_ON)
    await rig.settle()
    # At AirPlay -15 dB: main at MAIN_MID (-75), Zone 2 at ZONE2_MID (-98).
    assert rig.truth(MAIN).level == MAIN_MID
    assert rig.truth(ZONE2).level == ZONE2_MID
    # Slider to 75%: main at -45. Zone 2 offset = -11.5 dB → -68 half-dB, on 2-step grid.
    await rig.command(HaCommand("volume", pct=75.0))
    await rig.settle()
    assert rig.truth(MAIN).level == -45
    assert rig.truth(ZONE2).level == -68  # -22.5 dB - 11.5 dB = -34 dB → -68 half-dB


async def test_restart_with_record_on_zone2_on_phono(make_crig: MakeRig) -> None:
    """Restart with the record player on: both zones stay on Phono, no IR sent."""
    zones = {MAIN: on(MAIN_MID, input="phono"), ZONE2: on(ZONE2_MID, input="phono")}
    since = make_crig(zones=zones).clock.now() - timedelta(hours=1)
    saved = saved_exact(zones, record_on=True, record_since=since)
    rig = await started(make_crig, zones=zones, saved=saved)
    assert rig.status.record_on
    assert rig.sent() == []  # no IR at startup
    # Both zones stay on Phono until auto-off.
    await rig.advance(3 * 3600)
    await rig.settle()
    assert not rig.status.record_on
    assert not rig.truth(MAIN).on and not rig.truth(ZONE2).on


# --- partly known and unknown levels ---------------------------------------------------------


async def test_partly_known_range_while_playing_steps_from_the_top(make_crig: MakeRig) -> None:
    zones = {MAIN: off(-78), ZONE2: off(ZONE2_MID)}
    saved = saved_exact(zones, airplay_db={"stereo": DB_LOUDER})
    saved = SavedState(
        {**saved.zones, MAIN: ZoneState(False, "cd", LevelRange(-80, -75))},
        saved.last_level,
        saved.airplay_db,
    )
    rig = await started(make_crig, zones=zones, saved=saved)
    await play(rig)
    main = rig.sent_since(0, "MAIN")
    assert "MAIN_PRESET_M40" not in presses(main)
    assert presses(main) == ["MAIN_ON"] + [UP] * (MAIN_LOUDER + 75)
    assert rig.truth(MAIN).level == MAIN_LOUDER - 3  # never above the target
    assert rig.believed(MAIN).level == LevelRange(MAIN_LOUDER - 5, MAIN_LOUDER)
    # Silent again: the standby repair anchors.
    await rig.receiver("stereo", "pause")
    await rig.advance(STANDBY_S)
    await rig.settle()
    assert rig.truth(MAIN) == off(MAIN_LOUDER)
    assert rig.believed(MAIN).level.exact


async def test_partly_known_range_while_silent_anchors(make_crig: MakeRig) -> None:
    zones = {MAIN: on(-78), ZONE2: off(ZONE2_MID)}
    saved = saved_exact(zones, airplay_db={"stereo": DB_MID})
    saved = SavedState(
        {**saved.zones, MAIN: ZoneState(True, "cd", LevelRange(-80, -75))},
        {MAIN: -78, ZONE2: ZONE2_MID},
        saved.airplay_db,
    )
    rig = await started(make_crig, zones=zones, saved=saved)
    await rig.advance(STANDBY_S)  # believed on at startup: standby timer
    await rig.settle()
    assert rig.sent_since(0, "MAIN")[0] == ("MAIN_PRESET_M40", 1)
    assert rig.truth(MAIN) == off(MAIN_MID)  # the AirPlay level of the zone's target


async def test_no_saved_state_anchors_at_minus_40_while_playing(make_crig: MakeRig) -> None:
    rig = await started(make_crig, saved=None)
    await rig.receiver("stereo", "volume", DB_MID)
    await rig.settle()
    assert rig.sent() == []
    await play(rig)
    main = rig.sent_since(0, "MAIN")
    assert main[:3] == [("MAIN_ON", 1), ("MAIN_INPUT_cd", 1), ("MAIN_PRESET_M40", 1)]
    assert presses(main[3:]) == [UP] * 5
    assert rig.sent_since(0, "ZONE2")[2] == ("ZONE2_PRESET_M40", 1)
    assert rig.truth(MAIN) == on(MAIN_MID) and rig.truth(ZONE2) == on(ZONE2_MID)


async def test_transmit_failure_mid_chunk_while_playing(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await play(rig)
    rig.amp_rig.transport.fail_next("unknown", after_presses=2)
    mark = rig.mark()
    await rig.receiver("stereo", "volume", DB_LOUDER)
    await rig.settle()
    assert "MAIN_PRESET_M40" not in presses(rig.sent_since(mark))
    believed = rig.believed(MAIN).level
    assert not believed.exact and believed.hi == MAIN_LOUDER
    assert rig.truth(MAIN).level < MAIN_LOUDER
    await rig.receiver("stereo", "pause")
    await rig.advance(STANDBY_S)
    await rig.settle()
    assert rig.truth(MAIN) == off(MAIN_LOUDER) and rig.believed(MAIN).level.exact


# --- Fix ---------------------------------------------------------------------------------------


async def test_fix_while_playing_presets_down_then_back(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await play(rig)
    mark = rig.mark()
    await rig.command(FIX)
    await rig.settle()
    assert rig.sent_since(mark, "MAIN") == [*MAIN_RESYNC, ("MAIN_PRESET_M40", 1), (UP, 4), (UP, 1)]
    # Zone 2 (-49 dB) is below every preset: only the floor anchor is a drop.
    zone2 = rig.sent_since(mark, "ZONE2")
    assert zone2[:2] == [("ZONE2_ON", 1), ("ZONE2_INPUT_cd", 1)]
    assert set(presses(zone2[2:])) == {Z2DOWN, Z2UP}
    assert rig.truth(MAIN) == on(MAIN_MID) and rig.truth(ZONE2) == on(ZONE2_MID)


async def test_fix_below_every_preset_floor_anchors(make_crig: MakeRig) -> None:
    rig = await started(make_crig, airplay_db={"stereo": -25.0})  # main -57.5 dB
    await play(rig)
    level = rig.truth(MAIN).level
    assert level < -80
    mark = rig.mark()
    await rig.command(FIX)
    await rig.settle()
    main = presses(rig.sent_since(mark, "MAIN"))
    assert main == presses(MAIN_RESYNC) + [DOWN] * (level + 161 + 2) + [UP] * (level + 161)
    assert rig.truth(MAIN).level == level


async def test_fix_with_the_floor_method(make_crig: MakeRig) -> None:
    rig = await started(make_crig, zone_cfg={"main": {"anchor": "floor"}})
    await play(rig)
    mark = rig.mark()
    await rig.command(FIX)
    await rig.settle()
    main = presses(rig.sent_since(mark, "MAIN"))
    assert main == presses(MAIN_RESYNC) + [DOWN] * (MAIN_MID + 161 + 2) + [UP] * (MAIN_MID + 161)


async def test_fix_resends_off_and_does_not_anchor_zones_that_are_off(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await rig.command(FIX)
    await rig.settle()
    assert rig.sent() == [("MAIN_OFF", 1), ("ZONE2_OFF", 1)]
    await rig.command(RECORD_ON)
    await rig.settle()
    mark = rig.mark()
    await rig.command(FIX)
    await rig.settle()
    # Both zones are on (record player has both); Fix re-sends ON + phono + anchor.
    main = rig.sent_since(mark, "MAIN")
    zone2 = rig.sent_since(mark, "ZONE2")
    assert main[:3] == [("MAIN_ON", 1), ("MAIN_INPUT_phono", 1), ("MAIN_PRESET_M40", 1)]
    assert zone2[0] == ("ZONE2_ON", 1)
    assert ("ZONE2_INPUT_phono", 1) in zone2


async def test_fix_repairs_a_missed_zone_on(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    # Every IR press of the AirPlay start is lost: the amp stays in standby while the software
    # believes both zones are on and playing. Driven without the rig's checks, which would
    # (rightly) flag the believed state as wrong.
    amp = rig.amp_rig.amp
    real_press = amp.press
    amp.press = lambda *args, **kwargs: None  # type: ignore[method-assign]
    rig.controller.post(ReceiverEvent("stereo", "active_start"))
    await rig.clock.advance(60)
    amp.press = real_press  # type: ignore[method-assign]
    assert rig.believed(MAIN).on and rig.believed(ZONE2).on
    assert not rig.truth(MAIN).on and not rig.truth(ZONE2).on
    rig.controller.post(FIX)
    await rig.settle()  # checks the real amp against the believed state again
    assert rig.truth(MAIN) == on(MAIN_MID) and rig.truth(ZONE2) == on(ZONE2_MID)
    assert rig.believed(MAIN).level == LevelRange.at(MAIN_MID)


# --- nightly -------------------------------------------------------------------------------


async def hours_to_nightly(rig: ControllerRig) -> float:
    now = rig.clock.now()
    nxt = now.replace(hour=4, minute=0, second=0, microsecond=0)
    if nxt <= now:
        nxt += timedelta(days=1)
    return (nxt - now).total_seconds()


async def test_nightly_runs_when_idle(make_crig: MakeRig, tmp_path: Path) -> None:
    rig = await started(make_crig)
    await rig.advance(await hours_to_nightly(rig) - 1)
    assert rig.sent() == []
    await rig.advance(1)
    await rig.settle()
    sent = rig.sent()
    assert sent[:2] == [("MAIN_ON", 1), ("ZONE2_ON", 1)]
    assert sent[-1] == ("POWER_OFF", 1)
    assert ("MAIN_PRESET_M40", 1) in sent and ("ZONE2_PRESET_M40", 1) in sent
    assert rig.truth(MAIN) == off(MAIN_MID) and rig.truth(ZONE2) == off(ZONE2_MID)
    await rig.advance(1)
    rig.store.flush()
    assert '"last_nightly": "2026-01-02"' in (tmp_path / "state.json").read_text()


async def test_nightly_skipped_while_playing_then_runs_next_night(
    make_crig: MakeRig, caplog: pytest.LogCaptureFixture
) -> None:
    rig = await started(make_crig)
    await play(rig)
    mark = rig.mark()
    with caplog.at_level(logging.INFO, "stereo.control"):
        await rig.advance(await hours_to_nightly(rig))
        await rig.settle()
    assert rig.sent_since(mark) == []
    assert "nightly reset skipped" in caplog.text
    await rig.receiver("stereo", "active_end")
    await rig.advance(STANDBY_S)
    await rig.settle()
    mark = rig.mark()
    await rig.advance(await hours_to_nightly(rig))
    await rig.settle()
    assert rig.sent_since(mark)[-1] == ("POWER_OFF", 1)


async def test_nightly_skipped_while_the_record_player_is_on(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await rig.advance(await hours_to_nightly(rig) - 3600)
    await rig.command(RECORD_ON)
    await rig.settle()
    mark = rig.mark()
    await rig.advance(3600)
    await rig.settle()
    assert rig.sent_since(mark) == []


async def test_nightly_disabled(make_crig: MakeRig, option1_data: dict[str, Any]) -> None:
    option1_data["schedule"]["nightly_reset"] = ""
    rig = await started(make_crig, cfg=make_config(option1_data))
    await rig.advance(2 * 86_400)
    assert rig.sent() == []


async def test_nightly_preempted_by_airplay_start(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await rig.advance(await hours_to_nightly(rig))
    await rig.advance(8.0)  # zones on, settled, repairs under way
    await rig.receiver("stereo", "active_start")
    await rig.settle()
    assert ("POWER_OFF", 1) not in rig.sent()
    assert rig.truth(MAIN) == on(MAIN_MID) and rig.truth(ZONE2) == on(ZONE2_MID)
    await rig.receiver("stereo", "active_end")
    await rig.advance(STANDBY_S)
    await rig.settle()
    assert not rig.truth(MAIN).on and not rig.truth(ZONE2).on


# --- restart -------------------------------------------------------------------------------


async def test_restart_reloads_state_without_sending(make_crig: MakeRig, tmp_path: Path) -> None:
    first = await started(make_crig)
    await play(first)
    await first.receiver("stereo", "volume", DB_LOUDER)
    await first.settle()
    first.store.flush()
    saved = await first.store.load()
    assert saved is not None
    assert saved.airplay_db == {"stereo": DB_LOUDER}
    truth_now = {
        zone: FakeZoneState(z.on, z.input, z.level) for zone, z in first.amp_rig.amp.zones.items()
    }
    await first.stop()

    second = await started(make_crig, zones=truth_now, saved=saved)
    assert second.controller.airplay_db("stereo") == DB_LOUDER
    await second.advance(STANDBY_S - 1)
    assert second.sent() == []  # no IR at startup
    await second.advance(1)  # zones believed on: standby timers
    await second.settle()
    assert not second.truth(MAIN).on and not second.truth(ZONE2).on
    assert second.truth(MAIN).level == MAIN_LOUDER


async def test_restart_with_the_record_player_on_continues_auto_off(make_crig: MakeRig) -> None:
    zones = {MAIN: on(MAIN_MID, input="phono"), ZONE2: on(ZONE2_MID, input="phono")}
    rig0 = make_crig(zones=zones)  # only for its clock's start time
    since = rig0.clock.now() - timedelta(hours=3)
    saved = saved_exact(zones, record_on=True, record_since=since)
    rig = await started(make_crig, zones=zones, saved=saved)
    assert rig.status.record_on
    await rig.advance(STANDBY_S)
    assert rig.truth(MAIN).on  # the record player holds both zones: no standby
    assert rig.truth(ZONE2).on
    await rig.advance(3600 - STANDBY_S)
    await rig.settle()
    assert not rig.status.record_on and not rig.truth(MAIN).on
    assert not rig.truth(ZONE2).on


async def test_restart_with_record_overdue_turns_off_at_once(make_crig: MakeRig) -> None:
    zones = {MAIN: on(MAIN_MID, input="phono"), ZONE2: on(ZONE2_MID, input="phono")}
    since = make_crig(zones=zones).clock.now() - timedelta(hours=5)
    rig = await started(
        make_crig, zones=zones, saved=saved_exact(zones, record_on=True, record_since=since)
    )
    await rig.advance(0)
    await rig.settle()
    assert not rig.status.record_on and not rig.truth(MAIN).on
    assert not rig.truth(ZONE2).on


async def test_record_player_on_at_startup_still_moves_with_the_slider(make_crig: MakeRig) -> None:
    zones = {MAIN: on(MAIN_MID, input="phono"), ZONE2: on(ZONE2_MID, input="phono")}
    since = make_crig(zones=zones).clock.now()
    rig = await started(
        make_crig, zones=zones, saved=saved_exact(zones, record_on=True, record_since=since)
    )
    # At startup both zones are pushed at their believed state (no IR sent).
    assert rig.pushed == [
        (MAIN, ZoneDesired(True, "phono", MAIN_MID), True),
        (ZONE2, ZoneDesired(True, "phono", ZONE2_MID), True),
    ]
    await rig.command(HaCommand("volume", pct=75.0))
    await rig.settle()
    assert rig.truth(MAIN) == on(-45, input="phono")
    # Zone 2 follows main at the offset (slider unholds it).
    assert rig.truth(ZONE2).on and rig.truth(ZONE2).input == "phono"


async def test_unknown_power_at_startup_has_no_desired_state(make_crig: MakeRig) -> None:
    rig = await started(make_crig, saved=None)
    assert rig.pushed == []
    await rig.command(FIX)
    await rig.advance(3600)
    assert rig.sent() == []


# --- input handling and outputs ------------------------------------------------------------


@pytest.mark.parametrize("db", [float("nan"), 5.0, -50.0, float("-inf"), None])
def test_valid_airplay_db_rejects(db: float | None) -> None:
    assert not valid_airplay_db(db)


def test_valid_airplay_db_accepts() -> None:
    assert all(valid_airplay_db(db) for db in (-144.0, -30.0, -12.5, 0.0))


async def test_bad_volume_is_dropped(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await play(rig)
    mark = rig.mark()
    for db in (float("nan"), 5.0, -50.0):
        await rig.receiver("stereo", "volume", db)
    await rig.settle()
    assert rig.sent_since(mark) == []
    assert rig.controller.airplay_db("stereo") == DB_MID


async def test_unknown_target_and_zone2_slider_are_ignored(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await rig.receiver("nobody", "active_start")
    await rig.command(HaCommand("zone2_volume", pct=50.0))
    await rig.receiver("stereo", "process_started")
    await rig.settle()
    assert rig.sent() == []


async def test_status_published_on_change(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    count = len(rig.statuses)
    assert count >= 1
    await rig.receiver("stereo", "process_started")
    assert len(rig.statuses) == count  # nothing changed
    await play(rig)
    assert rig.statuses[-1].playing == {"stereo": True, "outdoor": False}
    assert rig.statuses[-1].amp.zones[MAIN].on


async def test_state_is_saved_and_mirrored(make_crig: MakeRig, tmp_path: Path) -> None:
    rig = await started(make_crig)
    await play(rig)
    await rig.advance(1)
    assert (tmp_path / "state.json").exists()
    assert rig.mirror.published
    saved = await rig.store.load()
    assert saved is not None
    assert saved.zones[MAIN] == ZoneState(True, "cd", LevelRange.at(MAIN_MID))
    assert saved.last_level == {MAIN: MAIN_MID, ZONE2: ZONE2_MID}


async def test_outdoor_events_go_to_the_outdoor_controller(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await rig.receiver("outdoor", "active_start")
    await rig.settle()
    assert rig.plug.states() == [True]
    assert rig.status.playing["outdoor"]
    assert rig.sent() == []
    await rig.receiver("outdoor", "volume", -10.0)
    assert rig.controller.airplay_db("outdoor") == -10.0
    await rig.receiver("outdoor", "pause")
    await rig.advance(STANDBY_S)
    assert rig.plug.states() == [True, False]


# --- changes made at the amp ---------------------------------------------------------------


def spy_adopt(rig: ControllerRig) -> list[tuple[ZoneId, ZoneDesired, bool]]:
    """Records `Amp.adopt` calls instead of passing them on, so nothing reaches the IR."""
    calls: list[tuple[ZoneId, ZoneDesired, bool]] = []

    def adopt(zone: ZoneId, d: ZoneDesired, *, playing: bool) -> None:
        calls.append((zone, d, playing))

    rig.amp.adopt = adopt  # type: ignore[method-assign]
    return calls


def at_amp(level: int, input: str = "cd") -> ZoneState:
    return ZoneState(True, input, LevelRange.at(level))


async def test_external_level_is_adopted_clamped(make_crig: MakeRig) -> None:
    rig = await started(make_crig)
    await play(rig)
    calls = spy_adopt(rig)
    main = rig.cfg.amp.zones[MAIN]
    mark, pushes = rig.mark(), len(rig.pushed)

    rig.controller.on_amp_external(MAIN, at_amp(MAIN_LOUDER))
    assert calls == [(MAIN, ZoneDesired(True, "cd", MAIN_LOUDER), True)]
    assert rig.status.volume_pct == VolumeCurve.for_zone(main).to_pct(MAIN_LOUDER)
    rig.controller.on_amp_external(MAIN, at_amp(main.cap_level + 10))
    rig.controller.on_amp_external(MAIN, at_amp(main.min_level - 10))
    assert [d.level for _, d, _ in calls] == [MAIN_LOUDER, main.cap_level, main.min_level]
    assert rig.status.volume_pct == 0.0

    # Adopting sends nothing, and the next event doesn't push it either; Option 1 Zone 2 stays.
    await rig.receiver("stereo", "process_started")
    await rig.settle()
    assert rig.pushed[pushes:] == []
    assert rig.sent_since(mark) == []
    zone2 = rig.amp.desired(ZONE2)
    assert zone2 is not None and zone2.level == ZONE2_MID

    # The next AirPlay volume sets an exact level from AirPlay again.
    await rig.receiver("stereo", "volume", DB_LOUDER)
    await rig.settle()
    assert rig.truth(MAIN).level == MAIN_LOUDER


async def test_external_level_under_the_record_player_moves_record_volume(
    make_crig: MakeRig,
) -> None:
    rig = await started(make_crig)
    await rig.command(RECORD_ON)
    await rig.settle()
    calls = spy_adopt(rig)
    rig.controller.on_amp_external(MAIN, at_amp(-90, input="phono"))
    assert calls == [(MAIN, ZoneDesired(True, "phono", -90), True)]
    main = rig.cfg.amp.zones[MAIN]
    assert rig.status.volume_pct == VolumeCurve.for_zone(main).to_pct(-90)


async def test_external_change_on_an_unowned_or_inexact_zone_is_ignored(
    make_crig: MakeRig,
) -> None:
    rig = await started(make_crig)
    calls = spy_adopt(rig)
    before = rig.status.volume_pct
    rig.controller.on_amp_external(MAIN, at_amp(MAIN_LOUDER))  # idle: no owner
    await play(rig)
    rig.controller.on_amp_external(MAIN, ZoneState(True, "cd", LevelRange(-80, -60)))
    assert calls == []
    assert rig.status.volume_pct == before
