from collections.abc import Callable

import pytest

from stereo.amp.model import AmpState, LevelRange, ZoneState
from stereo.amp.reconciler import FixJob, NightlyJob, RepairJob
from stereo.ir.fake import FakeDenonAmp, FakeZoneState

from .rig import MAIN, ZONE2, Rig, believed_from, believing, truth

type MakeRig = Callable[..., Rig]

UP, DOWN = "MAIN_VOL_UP", "MAIN_VOL_DOWN"
RESYNC_CD = [("MAIN_ON", 1), ("MAIN_INPUT_cd", 1)]
"""What a Fix re-sends first for main desired on at cd."""
RESYNC_CD_PRESSES = [name for name, _ in RESYNC_CD]
FLOOR = {"anchor": "floor"}


def on(level: int, input: str = "cd") -> FakeZoneState:
    return truth(on=True, input=input, level=level)


async def started(make_rig: MakeRig, **kwargs: object) -> Rig:
    return await make_rig(**kwargs).start()


def count(rig: Rig, name: str) -> int:
    return rig.presses().count(name)


# --- basics ------------------------------------------------------------------------------------


async def test_startup_sends_nothing(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zones={MAIN: on(-60), ZONE2: truth(level=-90)})
    await rig.settle()
    assert rig.rec.desired(MAIN) is None
    rig.want(MAIN, level=-60)  # already true
    rig.want(ZONE2, on=False, level=-90, playing=False)
    await rig.settle()
    assert rig.sent() == []


async def test_idle_only_at_quiescence(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zones={MAIN: on(-60), ZONE2: truth()})
    await rig.settle()
    assert rig.rec.idle
    rig.want(MAIN, level=-58)
    assert not rig.rec.idle
    await rig.advance(0.1)  # waiting out the debounce is not idle
    assert not rig.rec.idle
    await rig.settle()
    assert rig.rec.idle
    assert rig.amp.zones[MAIN].level == -58


async def test_fast_start_sends_only_zone_on(make_rig: MakeRig) -> None:
    rig = await started(make_rig)
    rig.want(MAIN, level=-60)
    await rig.settle()
    assert rig.sent() == [("MAIN_ON", 1)]


async def test_slow_start_settles_then_goes_to_the_latest_level(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zones={MAIN: truth(input="phono"), ZONE2: truth()})
    rig.want(MAIN, level=-60)
    for level in (-50, -45, -40):  # a volume burst during the settle
        await rig.advance(1.0)
        rig.want(MAIN, level=level)
    await rig.settle()
    assert rig.sent() == [("MAIN_ON", 1), ("MAIN_INPUT_cd", 1)] + [(UP, 4)] * 5
    assert rig.transport.sends[1].t >= rig.transport.sends[0].t + rig.cfg.amp.settle_s
    assert all(r.outcome == "applied" for r in rig.amp.received)
    assert rig.believed(MAIN) == ZoneState(True, "cd", LevelRange.at(-40))


async def test_nothing_is_planned_before_the_settle_ends(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zones={MAIN: truth(input="phono"), ZONE2: truth()})
    rig.want(MAIN, level=-60)
    await rig.advance(2.0)  # MAIN_ON sent, amp settling
    rig.want(MAIN, input="tv", level=-58)
    await rig.settle()
    assert rig.sent() == [("MAIN_ON", 1), ("MAIN_INPUT_tv", 1), (UP, 2)]


async def test_volume_burst_is_one_debounced_sequence(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zones={MAIN: on(-60), ZONE2: truth()})
    for i in range(20):
        rig.want(MAIN, level=-59 + i)
        await rig.advance(0.015)
    last_change = rig.clock.monotonic() - 0.015
    await rig.settle()
    assert rig.transport.sends[0].t == pytest.approx(last_change + 0.2)
    assert rig.presses() == [UP] * 20
    assert rig.amp.zones[MAIN].level == -40


async def test_long_move_is_chunked(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zones={MAIN: on(-60), ZONE2: truth()})
    rig.want(MAIN, level=-45)
    await rig.settle()
    assert rig.sent() == [(UP, 4)] * 3 + [(UP, 3)]


async def test_new_target_reverses_at_the_next_chunk(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zones={MAIN: on(-60), ZONE2: truth()})
    rig.want(MAIN, level=-30)
    await rig.advance(1.0)  # first chunk on the air
    rig.want(MAIN, level=-70)
    await rig.settle()
    assert rig.sent()[0] == (UP, 4)
    assert rig.presses()[4:] == [DOWN] * 14
    assert rig.amp.zones[MAIN].level == -70


async def test_zones_take_turns(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zones={MAIN: on(-60), ZONE2: on(-90)})
    rig.want(MAIN, level=-30)
    rig.want(ZONE2, level=-50)
    await rig.settle()
    zones = [name.split("_")[0] for name, _ in rig.sent()]
    assert zones[:6] == ["MAIN", "ZONE2"] * 3
    assert rig.amp.zones[MAIN].level == -30
    assert rig.amp.zones[ZONE2].level == -50


async def test_both_zones_on_together(make_rig: MakeRig) -> None:
    rig = await started(make_rig)
    rig.want(MAIN, level=-60)
    rig.want(ZONE2, level=-90)
    await rig.settle()
    assert rig.sent() == [("MAIN_ON", 1), ("ZONE2_ON", 1)]
    assert rig.transport.sends[1].t >= rig.transport.sends[0].t + rig.cfg.amp.settle_s
    assert rig.amp.zones[ZONE2].on


async def test_power_off_when_desired_off(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zones={MAIN: on(-60), ZONE2: on(-90)})
    rig.want(MAIN, on=False, level=-60, playing=False)
    await rig.settle()
    assert rig.sent() == [("MAIN_OFF", 1)]
    assert not rig.amp.zones[MAIN].on


async def test_unknown_power_state_resends_the_code(make_rig: MakeRig) -> None:
    def main_unknown(amp: object) -> object:
        return believing()(amp).with_zone(MAIN, on=None)  # type: ignore[arg-type]

    rig = await started(make_rig, zones={MAIN: on(-60), ZONE2: truth()}, believed=main_unknown)
    rig.want(MAIN, level=-56)
    await rig.settle()
    assert rig.sent() == [("MAIN_ON", 1), (UP, 4)]
    assert rig.believed(MAIN).on is True


async def test_a_bug_stops_the_loop_loudly(
    make_rig: MakeRig, caplog: pytest.LogCaptureFixture
) -> None:
    rig = await started(make_rig)

    async def broken(*args: object, **kwargs: object) -> None:
        raise RuntimeError("boom")

    rig.driver.zone_power = broken  # type: ignore[method-assign]
    rig.want(MAIN, level=-60)
    with pytest.raises(RuntimeError, match="boom"):
        await rig.settle()
    assert "reconciler stopped" in caplog.text
    rig.task = None  # already finished


async def test_bad_input_rejected(make_rig: MakeRig) -> None:
    rig = make_rig()
    with pytest.raises(ValueError, match="no input"):
        rig.want(ZONE2, input="nope", level=-90)


# --- safety ----------------------------------------------------------------------------------


async def test_desired_above_the_cap_stops_at_the_cap(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zones={MAIN: on(-20), ZONE2: on(-44)})
    rig.want(MAIN, level=0)
    rig.want(ZONE2, level=0)
    await rig.settle()
    assert rig.amp.zones[MAIN].level == rig.cfg.amp.zones[MAIN].cap_level == -15
    assert rig.amp.zones[ZONE2].level == rig.cfg.amp.zones[ZONE2].cap_level == -38


async def test_desired_below_the_floor_stops_at_the_floor(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zones={MAIN: on(-155), ZONE2: truth()})
    rig.want(MAIN, level=-400)
    await rig.settle()
    assert rig.presses() == [DOWN] * 6
    assert rig.believed(MAIN).level == LevelRange.at(-161)


async def test_unknown_range_while_silent_anchors_before_any_up_step(make_rig: MakeRig) -> None:
    rig = await started(
        make_rig,
        zones={MAIN: on(-60), ZONE2: truth()},
        believed=believing(main=LevelRange(-161, 36)),
    )
    rig.want(MAIN, level=-40, playing=False)
    await rig.settle()
    assert rig.sent()[0] == ("MAIN_PRESET_M40", 1)
    assert count(rig, UP) == 40
    assert rig.believed(MAIN).level == LevelRange.at(-40)


# --- anchors ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("believed", "real", "preset"),
    [
        (LevelRange(-30, -15), -20, "MAIN_PRESET_M20"),  # highest preset at or below lo
        (LevelRange(-120, -100), -110, "MAIN_PRESET_M40"),  # below -40 dB: jump up to -40 dB
    ],
)
async def test_preset_anchor_choice(
    make_rig: MakeRig, believed: LevelRange, real: int, preset: str
) -> None:
    rig = await started(
        make_rig, zones={MAIN: on(real), ZONE2: truth()}, believed=believing(main=believed)
    )
    rig.want(MAIN, level=-60, playing=False)
    await rig.settle()
    assert rig.sent()[0] == (preset, 1)
    assert rig.believed(MAIN).level == LevelRange.at(-60)
    assert rig.amp.zones[MAIN].level == -60


async def test_low_cap_never_anchors_above_it(make_rig: MakeRig) -> None:
    rig = await started(
        make_rig,
        zone_cfg={"zone2": {"cap_db": -45.0}},
        zones={MAIN: truth(), ZONE2: on(-120)},
        believed=believing(zone2=LevelRange(-130, -110)),
    )
    rig.want(ZONE2, level=-100, playing=False)
    await rig.settle()  # every press is checked against the cap
    # The -40 dB preset would be above the cap: floor anchor instead.
    assert rig.presses() == ["ZONE2_VOL_DOWN"] * 17 + ["ZONE2_VOL_UP"] * 20
    assert rig.amp.zones[ZONE2].level == -100


async def test_no_usable_preset_falls_back_to_floor(make_rig: MakeRig) -> None:
    rig = await started(
        make_rig,
        zone_cfg={"main": {"presets_db": [-20.0]}},
        zones={MAIN: on(-110), ZONE2: truth()},
        believed=believing(main=LevelRange(-120, -100)),
    )
    rig.want(MAIN, level=-60, playing=False)
    await rig.settle()
    # (hi - floor) / step + 2 down, then up from the floor.
    assert rig.presses() == [DOWN] * 63 + [UP] * 101
    assert rig.amp.zones[MAIN].level == -60


async def test_floor_anchor_method(make_rig: MakeRig) -> None:
    rig = await started(
        make_rig,
        zone_cfg={"zone2": FLOOR},
        presets_work=False,
        zones={MAIN: truth(), ZONE2: on(-80)},
        believed=believing(zone2=LevelRange(-90, -70)),
    )
    rig.want(ZONE2, level=-80, playing=False)
    await rig.settle()
    assert rig.presses() == ["ZONE2_VOL_DOWN"] * 37 + ["ZONE2_VOL_UP"] * 30
    assert rig.believed(ZONE2).level == LevelRange.at(-80)


async def test_failure_during_a_floor_anchor_restarts_it(make_rig: MakeRig) -> None:
    rig = await started(
        make_rig,
        zone_cfg={"main": FLOOR},
        zones={MAIN: on(-150), ZONE2: truth()},
        believed=believing(main=LevelRange(-152, -150)),
    )
    rig.transport.fail_next("unknown", after_presses=1)
    rig.want(MAIN, level=-150, playing=False)
    await rig.settle()
    # 13 planned; the first chunk of 4 fails (1 landed), then a fresh 13 from the same top.
    assert rig.presses() == [DOWN] * (4 + 13) + [UP] * 11
    assert rig.believed(MAIN).level == LevelRange.at(-150)


async def test_narrow_range_while_playing_steps_from_the_top(make_rig: MakeRig) -> None:
    rig = await started(
        make_rig,
        zones={MAIN: on(-62), ZONE2: truth()},
        believed=believing(main=LevelRange(-64, -60)),
    )
    rig.want(MAIN, level=-60)  # the top of the range: nothing to do
    await rig.settle()
    assert rig.sent() == []
    rig.want(MAIN, level=-50)
    await rig.settle()
    assert rig.presses() == [UP] * 10
    assert rig.believed(MAIN).level == LevelRange(-54, -50)
    assert rig.amp.zones[MAIN].level == -52


async def test_narrow_range_while_silent_anchors(make_rig: MakeRig) -> None:
    rig = await started(
        make_rig,
        zones={MAIN: on(-62), ZONE2: truth()},
        believed=believing(main=LevelRange(-64, -60)),
    )
    rig.want(MAIN, level=-50, playing=False)
    await rig.settle()
    assert rig.sent()[0] == ("MAIN_PRESET_M40", 1)
    assert rig.believed(MAIN).level == LevelRange.at(-50)


async def test_unknown_range_while_playing_uses_the_normal_anchor(make_rig: MakeRig) -> None:
    rig = await started(
        make_rig,
        zones={MAIN: on(-62), ZONE2: truth()},
        believed=believing(main=LevelRange(-161, 36)),
    )
    rig.want(MAIN, level=-50)
    await rig.advance(10.0)
    rig.want(MAIN, level=-48)
    await rig.settle()
    # The quickest safe recovery: the -40 dB preset (never above it), then up to the target.
    assert rig.presses() == ["MAIN_PRESET_M40"] + [UP] * 32
    assert rig.believed(MAIN).level == LevelRange.at(-48)
    assert rig.amp.zones[MAIN].level == -48


async def test_unknown_range_while_playing_floor_method(make_rig: MakeRig) -> None:
    rig = await started(
        make_rig,
        zone_cfg={"main": FLOOR},
        zones={MAIN: on(-62), ZONE2: truth()},
        believed=believing(main=LevelRange(-161, 36)),
    )
    rig.want(MAIN, level=-50)
    await rig.advance(10.0)
    rig.want(MAIN, level=-48)  # a volume change mid-anchor doesn't abandon it
    await rig.settle()
    assert rig.presses() == [DOWN] * 199 + [UP] * 113
    assert rig.amp.zones[MAIN].level == -48


async def test_partly_known_range_while_playing_steps_from_the_top(make_rig: MakeRig) -> None:
    rig = await started(
        make_rig,
        zones={MAIN: on(-62), ZONE2: truth()},
        believed=believing(main=LevelRange(-100, 36)),
    )
    rig.want(MAIN, level=-50)
    await rig.settle()
    assert rig.presses() == [DOWN] * 86
    assert rig.believed(MAIN).level == LevelRange(-161, -50)
    assert rig.amp.zones[MAIN].level == -148  # never above the target


async def test_resume_abandons_a_silent_floor_anchor(make_rig: MakeRig) -> None:
    rig = await started(
        make_rig,
        zone_cfg={"main": FLOOR},
        zones={MAIN: on(-60), ZONE2: truth()},
        believed=believing(main=LevelRange(-64, -56)),
    )
    rig.want(MAIN, level=-60, playing=False)  # paused: the floor anchor starts
    await rig.advance(3.0)
    rig.want(MAIN, level=-60)  # playback resumes
    await rig.settle()
    # Two chunks of the 107-press anchor went out (the second was on the air), then back up
    # from the top of the range.
    assert rig.presses() == [DOWN] * 8 + [UP] * 4
    assert rig.believed(MAIN).level == LevelRange(-68, -60)


# --- transport failures ----------------------------------------------------------------------


async def test_zone2_failure_while_playing_does_not_anchor(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zones={MAIN: truth(), ZONE2: on(-100)})
    rig.transport.fail_next("unknown", after_presses=2)
    rig.want(ZONE2, level=-90)
    await rig.settle()
    assert rig.presses() == ["ZONE2_VOL_UP"] * 5
    assert rig.believed(ZONE2).level == LevelRange(-98, -90)
    assert rig.amp.zones[ZONE2].level == -94  # never above the target mid-song


async def test_failure_mid_chunk_while_playing_stays_below_target(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zones={MAIN: on(-60), ZONE2: truth()})
    rig.transport.fail_next("unknown", after_presses=2)
    rig.want(MAIN, level=-50)
    await rig.settle()
    assert rig.believed(MAIN).level == LevelRange(-54, -50)
    assert rig.amp.zones[MAIN].level == -52
    assert "MAIN_PRESET_M40" not in rig.presses()


async def test_failure_then_silent_adjustment_anchors(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zones={MAIN: on(-60), ZONE2: truth()})
    rig.transport.fail_next("unknown", after_presses=2)
    rig.want(MAIN, level=-50, playing=False)
    await rig.settle()
    assert rig.sent()[:2] == [(UP, 4), ("MAIN_PRESET_M40", 1)]
    assert rig.believed(MAIN).level == LevelRange.at(-50)
    assert rig.amp.zones[MAIN].level == -50


@pytest.mark.parametrize("delivered", [0, 2, 4])
async def test_failure_near_the_cap_never_exceeds_it(make_rig: MakeRig, delivered: int) -> None:
    rig = await started(make_rig, zones={MAIN: on(-23), ZONE2: truth()})
    rig.transport.fail_next("unknown", after_presses=delivered)
    rig.want(MAIN, level=-15)
    await rig.settle()  # checks the real level against the cap
    assert rig.believed(MAIN).level.hi == -15


async def test_waits_for_the_connection(make_rig: MakeRig) -> None:
    rig = await make_rig().start(connected=False)
    rig.want(MAIN, level=-60)
    await rig.advance(30)
    assert rig.sent() == []
    assert not rig.rec.idle
    await rig.transport.start()
    await rig.settle()
    assert rig.sent() == [("MAIN_ON", 1)]


async def test_not_connected_send_is_retried(make_rig: MakeRig) -> None:
    rig = await started(make_rig)
    rig.transport.fail_next("not_connected")
    rig.want(MAIN, level=-60)
    await rig.advance(0.5)
    assert rig.sent() == []
    await rig.settle()
    assert rig.sent() == [("MAIN_ON", 1)]
    assert rig.transport.sends[0].t == pytest.approx(1.0)


# --- jobs ------------------------------------------------------------------------------------


async def test_fix_realigns_zones_that_are_on(make_rig: MakeRig) -> None:
    # The amp drifted 2 dB above what the software believes.
    rig = await started(
        make_rig,
        zones={MAIN: on(-26), ZONE2: truth(level=-90)},
        believed=believing(main=LevelRange.at(-30)),
    )
    rig.want(MAIN, level=-30)
    job = FixJob((MAIN, ZONE2))
    rig.rec.request(job)
    await rig.settle()
    # Zone 2 has no desired state: nothing to resync it to, and it is off.
    assert rig.sent() == [*RESYNC_CD, ("MAIN_PRESET_M20", 1), (UP, 4), (UP, 4), (UP, 2)]
    assert rig.amp.zones[MAIN].level == -30
    assert rig.jobs == [(job, "done")]


async def test_fix_repairs_a_missed_zone_on(make_rig: MakeRig) -> None:
    # MAIN_ON (and everything after it) never reached the amp: it is still in standby at its
    # old input, but the software believes main is on at the desired level.
    rig = await started(
        make_rig,
        zones={MAIN: truth(on=False, input="dvd", level=-60), ZONE2: truth(level=-90)},
        believed=_believed_main(ZoneState(on=True, input="cd", level=LevelRange.at(-60))),
    )
    rig.want(MAIN, level=-60)
    await rig.clock.settle()
    assert rig.sent() == []  # believed already there: the normal path never resends
    job = FixJob((MAIN,))
    rig.rec.request(job)
    await rig.settle()
    assert rig.sent() == [*RESYNC_CD, ("MAIN_PRESET_M40", 1)] + [(UP, 4)] * 5
    # The resent ON woke the amp: the input waited out the settle window.
    on_t, input_t = (r.t for r in rig.transport.sends[:2])
    assert input_t - on_t >= rig.cfg.amp.settle_s
    assert rig.amp.zones[MAIN] == truth(on=True, input="cd", level=-60)
    assert rig.jobs == [(job, "done")]


async def test_fix_repairs_a_missed_zone_off(make_rig: MakeRig) -> None:
    rig = await started(
        make_rig,
        zones={MAIN: on(-60), ZONE2: truth(level=-90)},
        believed=_believed_main(ZoneState(on=False, input="cd", level=LevelRange.at(-60))),
    )
    rig.want(MAIN, on=False, level=-60, playing=False)
    await rig.clock.settle()
    job = FixJob((MAIN,))
    rig.rec.request(job)
    await rig.settle()
    assert rig.sent() == [("MAIN_OFF", 1)]
    assert not rig.amp.zones[MAIN].on
    assert rig.jobs == [(job, "done")]


async def test_fix_retries_an_unknown_power_resend(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zones={MAIN: on(-60), ZONE2: truth()})
    rig.want(MAIN, level=-60)
    rig.transport.fail_next("unknown", after_presses=0)
    job = FixJob((MAIN,))
    rig.rec.request(job)
    await rig.settle()
    assert rig.sent()[:3] == [("MAIN_ON", 1), *RESYNC_CD]
    assert rig.jobs == [(job, "done")]


def _believed_main(main: ZoneState) -> Callable[[FakeDenonAmp], AmpState]:
    def build(amp: FakeDenonAmp) -> AmpState:
        return believed_from(amp).with_zone(MAIN, on=main.on, input=main.input, level=main.level)

    return build


async def test_fix_with_floor_anchor_while_playing(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zone_cfg={"main": FLOOR}, zones={MAIN: on(-150), ZONE2: truth()})
    rig.want(MAIN, level=-150)
    rig.rec.request(FixJob((MAIN,)))
    await rig.settle()
    assert rig.presses() == RESYNC_CD_PRESSES + [DOWN] * 13 + [UP] * 11


async def test_fix_while_playing_below_every_preset_floor_anchors(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zones={MAIN: on(-120), ZONE2: truth()})
    rig.want(MAIN, level=-120)
    job = FixJob((MAIN,))
    rig.rec.request(job)
    await rig.settle()
    # A jump up to the -40 dB preset mid-song is not allowed; the floor anchor is a drop.
    assert rig.presses() == RESYNC_CD_PRESSES + [DOWN] * 43 + [UP] * 41
    assert rig.amp.zones[MAIN].level == -120
    assert rig.jobs == [(job, "done")]


async def test_repair_of_a_playing_zone_is_dropped(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zones={MAIN: on(-60), ZONE2: truth()})
    rig.want(MAIN, level=-60)
    job = RepairJob(MAIN)
    rig.rec.request(job)
    await rig.settle()
    assert rig.jobs == [(job, "dropped")]
    assert rig.sent() == []


async def test_repair_without_desired_state_raises(make_rig: MakeRig) -> None:
    rig = make_rig()
    with pytest.raises(ValueError, match="desired"):
        rig.rec.request(RepairJob(MAIN))
    with pytest.raises(ValueError, match="desired"):
        rig.rec.request(NightlyJob((MAIN,)))


@pytest.mark.parametrize(
    ("zone_cfg", "presets_work", "anchor"),
    [({}, True, ["MAIN_PRESET_M20"]), ({"main": FLOOR}, False, [DOWN] * 133)],
)
async def test_repair(
    make_rig: MakeRig, zone_cfg: dict, presets_work: bool, anchor: list[str]
) -> None:
    rig = await started(
        make_rig,
        zone_cfg=zone_cfg,
        presets_work=presets_work,
        zones={MAIN: on(-30, input="phono"), ZONE2: truth()},
    )
    rig.want(MAIN, on=False, level=-50, playing=False)  # what the repair restores
    job = RepairJob(MAIN)
    rig.rec.request(job)
    await rig.settle()
    presses = rig.presses()
    assert presses[: len(anchor)] == anchor
    assert presses[-2:] == ["MAIN_INPUT_cd", "MAIN_OFF"]
    assert rig.believed(MAIN) == ZoneState(False, "cd", LevelRange.at(-50))
    assert rig.amp.zones[MAIN].level == -50
    assert rig.jobs == [(job, "done")]


async def test_repair_of_a_zone_that_is_off_powers_it_on(make_rig: MakeRig) -> None:
    rig = await started(make_rig)
    rig.want(MAIN, on=False, level=-60, playing=False)
    rig.rec.request(RepairJob(MAIN))
    await rig.settle()
    assert rig.sent() == [("MAIN_ON", 1), ("MAIN_PRESET_M40", 1)] + [(UP, 4)] * 5 + [
        ("MAIN_OFF", 1)
    ]
    assert all(r.outcome == "applied" for r in rig.amp.received)


async def test_repair_keeps_the_zone_on_when_desired_on(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zones={MAIN: on(-60), ZONE2: truth()})
    rig.want(MAIN, on=True, level=-60, playing=False)
    rig.rec.request(RepairJob(MAIN))
    await rig.settle()
    assert "MAIN_OFF" not in rig.presses()
    assert rig.amp.zones[MAIN].on
    assert rig.jobs[0][1] == "done"


async def test_playing_preempts_a_repair(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zone_cfg={"main": FLOOR}, zones={MAIN: on(-30), ZONE2: truth()})
    rig.want(MAIN, on=False, level=-30, playing=False)
    job = RepairJob(MAIN)
    rig.rec.request(job)
    await rig.advance(3.0)  # part-way down to the floor
    rig.want(MAIN, level=-30)
    await rig.settle()
    assert rig.jobs == [(job, "dropped")]
    assert "MAIN_OFF" not in rig.presses()
    assert count(rig, DOWN) == count(rig, UP) < 20
    assert rig.amp.zones[MAIN].on
    assert rig.amp.zones[MAIN].level == -30


async def test_nightly(make_rig: MakeRig) -> None:
    rig = await started(make_rig)
    rig.want(MAIN, on=False, level=-60, playing=False)
    rig.want(ZONE2, on=False, level=-90, playing=False)
    job = NightlyJob((MAIN, ZONE2))
    rig.rec.request(job)
    await rig.settle()
    sent = rig.sent()
    assert sent[:2] == [("MAIN_ON", 1), ("ZONE2_ON", 1)]
    assert {"MAIN_PRESET_M40", "ZONE2_PRESET_M40"} <= set(rig.presses())
    assert sent[-1] == ("POWER_OFF", 1)
    assert rig.jobs == [(job, "done")]
    assert rig.amp.standby
    assert rig.amp.zones[MAIN].level == -60
    assert rig.amp.zones[ZONE2].level == -90
    assert all(r.outcome == "applied" for r in rig.amp.received)


async def test_nightly_preempted_skips_power_off(make_rig: MakeRig) -> None:
    rig = await started(make_rig)
    rig.want(MAIN, on=False, level=-60, playing=False)
    rig.want(ZONE2, on=False, level=-90, playing=False)
    job = NightlyJob((MAIN, ZONE2))
    rig.rec.request(job)
    await rig.advance(8.0)
    rig.want(MAIN, level=-60)  # music starts
    await rig.settle()
    assert "POWER_OFF" not in rig.presses()
    assert rig.jobs == [(job, "dropped")]
    assert rig.amp.zones[MAIN].on
    assert not rig.amp.zones[ZONE2].on


async def test_nightly_power_off_skipped_when_a_zone_is_wanted_on(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zones={MAIN: truth(), ZONE2: on(-90)})
    rig.want(MAIN, on=False, level=-60, playing=False)
    rig.want(ZONE2, on=True, level=-90, playing=False)  # on but silent: no preemption
    job = NightlyJob((MAIN,))
    rig.rec.request(job)
    await rig.settle()
    assert "POWER_OFF" not in rig.presses()
    assert rig.jobs == [(job, "done")]
    assert rig.amp.zones[ZONE2].on


async def test_unknown_power_off_still_finishes_the_nightly(make_rig: MakeRig) -> None:
    rig = await started(make_rig)
    rig.want(MAIN, on=False, level=-60, playing=False)
    job = NightlyJob((MAIN,))
    rig.rec.request(job)
    await rig.clock.run(_until_sent(rig, "MAIN_OFF"))
    rig.transport.fail_next("unknown", after_presses=1)
    await rig.settle()
    assert rig.sent()[-1] == ("POWER_OFF", 1)
    assert rig.jobs == [(job, "done")]


async def _until_sent(rig: Rig, name: str) -> None:
    while name not in rig.presses():
        await rig.clock.sleep(0.1)


async def test_fix_on_a_zone_under_repair_is_done_at_once(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zones={MAIN: on(-60), ZONE2: truth()})
    rig.want(MAIN, on=False, level=-60, playing=False)
    repair, fix = RepairJob(MAIN), FixJob((MAIN,))
    rig.rec.request(repair)
    rig.rec.request(fix)
    await rig.settle()
    assert rig.jobs == [(fix, "done"), (repair, "done")]
    assert count(rig, "MAIN_PRESET_M40") == 1


async def test_repair_replaces_a_fix(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zones={MAIN: on(-60), ZONE2: truth()})
    rig.want(MAIN, on=False, level=-60, playing=False)
    repair, fix = RepairJob(MAIN), FixJob((MAIN,))
    rig.rec.request(fix)
    rig.rec.request(repair)
    await rig.settle()
    assert rig.jobs == [(fix, "dropped"), (repair, "done")]


async def test_empty_fix_is_done(make_rig: MakeRig) -> None:
    rig = await started(make_rig)
    job = FixJob(())
    rig.rec.request(job)
    await rig.settle()
    assert rig.jobs == [(job, "done")]
    assert rig.sent() == []
