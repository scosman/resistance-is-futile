import asyncio
import dataclasses
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from stereo.amp.driver import SafetyError
from stereo.amp.ir_driver import initial_state, zone_caps
from stereo.amp.model import LevelRange, ZoneId, ZoneState
from stereo.config import load_config
from stereo.ir.codec import decode
from stereo.ir.codes import ZONE2_INPUTS
from stereo.ir.transport import IrNotConnected, IrSendUnknown

from .rig import MAIN, ZONE2, Rig, believing, make_config, truth

type MakeRig = Callable[..., Rig]


async def driver_rig(make_rig: MakeRig, **kwargs: Any) -> Rig:
    rig = make_rig(**kwargs)
    await rig.transport.start()
    return rig


async def run(rig: Rig, aw: Awaitable[None]) -> None:
    await rig.clock.run(aw)


def test_caps_and_initial_state(software_root) -> None:
    cfg = load_config(software_root / "config" / "option1.toml").amp
    caps = zone_caps(cfg)
    assert caps[MAIN].step == 1
    assert (caps[MAIN].floor, caps[MAIN].top, caps[MAIN].cap) == (-161, 36, -15)
    assert caps[MAIN].presets == (-40, -80)
    assert caps[ZONE2].step == 2
    assert (caps[ZONE2].floor, caps[ZONE2].cap) == (-140, -38)
    assert caps[ZONE2].inputs == frozenset(ZONE2_INPUTS)
    assert caps[MAIN].unknown_range() == LevelRange(-161, 36)
    state = initial_state(cfg)
    assert state.standby
    for zone in (MAIN, ZONE2):
        assert state.zones[zone] == ZoneState(None, None, caps[zone].unknown_range())


def test_anchor_ceiling(software_root) -> None:
    caps = zone_caps(load_config(software_root / "config" / "option1.toml").amp)[MAIN]
    assert caps.anchor_ceiling(-120) == -80  # up to -40 dB from below
    assert caps.anchor_ceiling(-30) == -30  # a drop from above
    low = dataclasses.replace(caps, cap=-90)  # a zone capped below -40 dB
    assert low.anchor_ceiling(-120) == -90
    assert low.anchor_ceiling(-70) == -70


async def test_zone_on_from_standby_starts_settle(make_rig: MakeRig) -> None:
    rig = await driver_rig(make_rig)
    await run(rig, rig.driver.zone_power(MAIN, True))
    assert rig.amp.zones[MAIN].on
    assert rig.believed(MAIN).on
    ready_at = rig.driver.state.ready_at
    assert ready_at == pytest.approx(rig.clock.monotonic() + rig.cfg.amp.settle_s)
    assert ready_at >= rig.amp.ready_at  # never earlier than the real amp

    # Every later command waits for the settle; the amp never ignores one.
    await run(rig, rig.driver.zone_power(ZONE2, True))
    assert rig.driver.state.ready_at == ready_at  # amp was up: no new settle
    await run(rig, rig.driver.select_input(MAIN, "phono"))
    await run(rig, rig.driver.step(MAIN, 2))
    assert [r.outcome for r in rig.amp.received] == ["applied"] * 5
    assert rig.amp.zones[MAIN].input == "phono"
    assert rig.amp.zones[MAIN].level == -58
    assert rig.believed(MAIN) == ZoneState(True, "phono", LevelRange.at(-58))


async def test_zone_off(make_rig: MakeRig) -> None:
    rig = await driver_rig(make_rig, zones={MAIN: truth(on=True), ZONE2: truth()})
    await run(rig, rig.driver.zone_power(MAIN, False))
    assert rig.driver.state.standby
    assert rig.amp.standby


async def test_power_off(make_rig: MakeRig) -> None:
    rig = await driver_rig(make_rig, zones={MAIN: truth(on=True), ZONE2: truth(on=True)})
    await run(rig, rig.driver.power_off())
    assert rig.amp.standby
    assert all(z.on is False for z in rig.driver.state.zones.values())


async def test_step_moves_the_range_with_the_amp(make_rig: MakeRig) -> None:
    rig = await driver_rig(make_rig, zones={MAIN: truth(on=True), ZONE2: truth(on=True)})
    await run(rig, rig.driver.step(MAIN, -4))
    await run(rig, rig.driver.step(ZONE2, 3))
    assert rig.believed(MAIN).level == LevelRange.at(-64)
    assert rig.amp.zones[MAIN].level == -64
    assert rig.believed(ZONE2).level == LevelRange.at(-54)
    assert rig.amp.zones[ZONE2].level == -54
    send = rig.transport.sends[0]
    assert len(send.codes) == 4
    # The gap after each press is in the timings, as configured.
    assert -send.timings[-1] == rig.cfg.ir.press_gap_ms * 1000


async def test_step_clamps_at_the_floor(make_rig: MakeRig) -> None:
    rig = await driver_rig(make_rig, zones={MAIN: truth(on=True, level=-159), ZONE2: truth()})
    await run(rig, rig.driver.step(MAIN, -4))
    assert rig.believed(MAIN).level == LevelRange.at(-161)
    assert rig.amp.zones[MAIN].level == -161


@pytest.mark.parametrize("presses", [0, 5, -5])
async def test_step_size_is_checked(make_rig: MakeRig, presses: int) -> None:
    rig = await driver_rig(make_rig, zones={MAIN: truth(on=True), ZONE2: truth()})
    with pytest.raises(ValueError, match="presses"):
        await rig.driver.step(MAIN, presses)
    assert rig.transport.sends == []


async def test_commands_to_a_zone_not_known_on_raise(make_rig: MakeRig) -> None:
    rig = await driver_rig(make_rig)
    for call in (
        lambda: rig.driver.step(MAIN, 1),
        lambda: rig.driver.preset(MAIN, -80),
        lambda: rig.driver.select_input(MAIN, "cd"),
    ):
        with pytest.raises(RuntimeError, match="not known to be on"):
            await call()
    assert rig.transport.sends == []


async def test_up_step_past_the_cap_is_refused(make_rig: MakeRig) -> None:
    rig = await driver_rig(make_rig, zones={MAIN: truth(on=True, level=-17), ZONE2: truth()})
    await run(rig, rig.driver.step(MAIN, 2))  # exactly to the cap is fine
    with pytest.raises(SafetyError):
        await run(rig, rig.driver.step(MAIN, 1))
    assert len(rig.transport.sends) == 1
    assert rig.amp.zones[MAIN].level == -15


async def test_unknown_range_refuses_every_up_step(make_rig: MakeRig) -> None:
    rig = await driver_rig(
        make_rig,
        zones={MAIN: truth(on=True), ZONE2: truth()},
        believed=believing(main=LevelRange(-161, 36)),
    )
    with pytest.raises(SafetyError):
        await run(rig, rig.driver.step(MAIN, 1))
    await run(rig, rig.driver.step(MAIN, -1))  # down is always allowed
    assert rig.believed(MAIN).level == LevelRange(-161, 35)


async def test_preset(make_rig: MakeRig) -> None:
    rig = await driver_rig(make_rig, zones={MAIN: truth(on=True, level=-30), ZONE2: truth()})
    await run(rig, rig.driver.preset(MAIN, -40))
    assert rig.believed(MAIN).level == LevelRange.at(-40)
    assert rig.amp.zones[MAIN].level == -40


async def test_preset_must_be_configured(make_rig: MakeRig) -> None:
    rig = await driver_rig(make_rig, zones={MAIN: truth(on=True, level=10), ZONE2: truth()})
    with pytest.raises(ValueError, match="not a configured preset"):
        await rig.driver.preset(MAIN, 0)


async def test_preset_never_jumps_up_above_minus_40(make_rig: MakeRig) -> None:
    rig = await driver_rig(make_rig, zones={MAIN: truth(on=True, level=-100), ZONE2: truth()})
    with pytest.raises(SafetyError):
        await run(rig, rig.driver.preset(MAIN, -40))  # -50 dB → -20 dB would be a jump up
    await run(rig, rig.driver.preset(MAIN, -80))  # up to -40 dB is allowed
    assert rig.amp.zones[MAIN].level == -80


async def test_preset_never_jumps_above_a_low_cap(make_rig: MakeRig) -> None:
    rig = await driver_rig(
        make_rig,
        zone_cfg={"zone2": {"cap_db": -45.0}},
        zones={MAIN: truth(), ZONE2: truth(on=True, level=-120)},
    )
    with pytest.raises(SafetyError):
        await run(rig, rig.driver.preset(ZONE2, -80))  # -40 dB is above the -45 dB cap
    assert rig.transport.sends == []


async def test_unknown_input_raises(make_rig: MakeRig) -> None:
    rig = await driver_rig(make_rig, zones={MAIN: truth(on=True), ZONE2: truth(on=True)})
    with pytest.raises(ValueError, match="no input"):
        await rig.driver.select_input(ZONE2, "nope")


# --- failures --------------------------------------------------------------------------------


async def fail(rig: Rig, aw: Awaitable[None], after: int = 0) -> None:
    rig.transport.fail_next("unknown", after)
    with pytest.raises(IrSendUnknown):
        await run(rig, aw)


async def test_unknown_up_chunk_spreads_up(make_rig: MakeRig) -> None:
    rig = await driver_rig(make_rig, zones={MAIN: truth(on=True), ZONE2: truth()})
    await fail(rig, rig.driver.step(MAIN, 4), after=1)
    assert rig.believed(MAIN).level == LevelRange(-60, -56)
    assert rig.amp.zones[MAIN].level == -59


async def test_unknown_down_chunk_spreads_down(make_rig: MakeRig) -> None:
    rig = await driver_rig(make_rig, zones={MAIN: truth(on=True), ZONE2: truth(on=True, level=-90)})
    await fail(rig, rig.driver.step(ZONE2, -3), after=3)
    assert rig.believed(ZONE2).level == LevelRange(-96, -90)
    assert rig.amp.zones[ZONE2].level == -96


async def test_unknown_preset_includes_it(make_rig: MakeRig) -> None:
    rig = await driver_rig(make_rig, zones={MAIN: truth(on=True, level=-30), ZONE2: truth()})
    await fail(rig, rig.driver.preset(MAIN, -40))
    assert rig.believed(MAIN).level == LevelRange(-40, -30)


async def test_unknown_input_is_none(make_rig: MakeRig) -> None:
    rig = await driver_rig(make_rig, zones={MAIN: truth(on=True), ZONE2: truth()})
    await fail(rig, rig.driver.select_input(MAIN, "phono"))
    assert rig.believed(MAIN).input is None


async def test_unknown_zone_on_is_none_and_waits_settle(make_rig: MakeRig) -> None:
    rig = await driver_rig(make_rig)
    await fail(rig, rig.driver.zone_power(MAIN, True), after=1)
    assert rig.believed(MAIN).on is None
    assert rig.amp.zones[MAIN].on  # it did land
    assert rig.driver.state.ready_at >= rig.amp.ready_at
    assert rig.driver.state.standby


async def test_unknown_power_off_marks_zones_that_were_on(make_rig: MakeRig) -> None:
    rig = await driver_rig(make_rig, zones={MAIN: truth(on=True), ZONE2: truth()})
    await fail(rig, rig.driver.power_off())
    assert rig.believed(MAIN).on is None
    assert rig.believed(ZONE2).on is False


async def test_cancelled_mid_chunk_covers_the_whole_chunk(make_rig: MakeRig) -> None:
    # Stopping the service cancels the send, but the transmitter plays the chunk it has.
    rig = await driver_rig(make_rig, zones={MAIN: truth(on=True), ZONE2: truth()})
    send = asyncio.create_task(rig.driver.step(MAIN, 4))
    while not rig.amp.received:
        await rig.clock.advance(0.05)
    send.cancel()
    with pytest.raises(asyncio.CancelledError):
        await send
    assert rig.believed(MAIN).level == LevelRange(-60, -56)
    assert rig.amp.zones[MAIN].level == -59


async def test_not_connected_changes_nothing(make_rig: MakeRig) -> None:
    rig = await driver_rig(make_rig, zones={MAIN: truth(on=True), ZONE2: truth()})
    before = rig.driver.state
    rig.transport.fail_next("not_connected")
    with pytest.raises(IrNotConnected):
        await run(rig, rig.driver.step(MAIN, 2))
    await rig.transport.stop()
    assert not rig.driver.connected
    with pytest.raises(IrNotConnected):
        await rig.driver.zone_power(ZONE2, True)
    assert rig.driver.state is before
    assert rig.changes == []


async def test_on_change_after_every_update(make_rig: MakeRig) -> None:
    rig = await driver_rig(make_rig)
    await run(rig, rig.driver.zone_power(MAIN, True))
    await fail(rig, rig.driver.step(MAIN, -1))
    assert len(rig.changes) == 2
    assert rig.changes[-1] is rig.driver.state


async def test_sends_decode_to_the_named_codes(make_rig: MakeRig) -> None:
    rig = await driver_rig(make_rig, zones={MAIN: truth(on=True), ZONE2: truth(on=True)})
    await run(rig, rig.driver.select_input(ZONE2, "tv"))
    await run(rig, rig.driver.preset(ZONE2, -80))
    assert decode(rig.transport.sends[0].timings) == [ZONE2_INPUTS["tv"]]
    assert rig.sent() == [("ZONE2_INPUT_tv", 1), ("ZONE2_PRESET_M40", 1)]


def test_initial_state_uses_saved_zones_that_fit(option1_data: dict) -> None:
    cfg = make_config(option1_data)
    saved = {
        ZoneId.MAIN: ZoneState(True, "cd", LevelRange(-80, -70)),
        ZoneId.ZONE2: ZoneState(False, None, LevelRange.at(-90)),
    }
    assert initial_state(cfg.amp, saved).zones == saved


@pytest.mark.parametrize(
    "zone",
    [
        ZoneState(True, "cd", LevelRange(-400, -70)),  # below the floor (config changed)
        ZoneState(True, "cd", LevelRange(-70, 100)),  # above the top
        ZoneState(True, "optical", LevelRange.at(-70)),  # not an input of the zone
    ],
)
def test_initial_state_drops_saved_zones_that_do_not_fit(
    option1_data: dict, zone: ZoneState
) -> None:
    cfg = make_config(option1_data)
    state = initial_state(cfg.amp, {ZoneId.MAIN: zone})
    unknown = initial_state(cfg.amp)
    assert state.zones == unknown.zones
