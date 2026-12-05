"""`ButtonAmp`: the IR stack behind the `Amp` interface, and the standby-repair trigger."""

from collections.abc import Callable
from typing import Any

from stereo.amp.amp import AmpCallbacks, FixJob, NightlyJob
from stereo.amp.button import ButtonAmp
from stereo.amp.factory import make_amp
from stereo.amp.ir_driver import initial_state
from stereo.amp.model import LevelRange, ZoneDesired, ZoneState
from stereo.clock import FakeClock
from stereo.config import Secrets
from stereo.ir.codes import INPUTS
from stereo.ir.fake import FakeDenonAmp, FakeZoneState

from .rig import MAIN, ZONE2, Rig, make_config, truth

type MakeRig = Callable[..., Rig]

NO_CALLBACKS = AmpCallbacks(
    on_change=lambda state: None,
    on_external=lambda zone, z: None,
    on_job_done=lambda job, outcome: None,
    on_connection=lambda connected: None,
)


def on(level: int, input: str = "cd") -> FakeZoneState:
    return truth(on=True, input=input, level=level)


async def started(make_rig: MakeRig, **kwargs: Any) -> Rig:
    kwargs.setdefault("zones", {MAIN: on(-30, input="phono"), ZONE2: truth()})
    return await make_rig(button=True, **kwargs).start()


def amp(rig: Rig) -> ButtonAmp:
    assert rig.button is not None
    return rig.button


def assert_repaired_to(rig: Rig, level: int) -> None:
    """Anchored first, back at the desired level and input, then off."""
    presses = rig.presses()
    assert presses[0].startswith("MAIN_PRESET_")
    assert presses[-2:] == ["MAIN_INPUT_cd", "MAIN_OFF"]
    assert rig.believed(MAIN) == ZoneState(False, "cd", LevelRange.at(level))
    assert rig.amp.zones[MAIN].level == level


# --- the repair trigger --------------------------------------------------------------------


async def test_release_requests_repair(make_rig: MakeRig) -> None:
    rig = await started(make_rig)
    rig.want(MAIN, input="phono", level=-30, playing=True)
    await rig.settle()
    assert rig.sent() == []
    rig.want(MAIN, on=False, level=-50, playing=False)
    assert amp(rig).maintaining
    await rig.settle()
    assert_repaired_to(rig, -50)
    assert rig.jobs == []  # the repair's outcome stays inside ButtonAmp
    assert not amp(rig).maintaining


async def test_off_when_known_off_no_repair(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zones={MAIN: truth(), ZONE2: truth()})
    rig.want(MAIN, on=False, level=-50, playing=False)
    assert not amp(rig).maintaining
    await rig.settle()
    assert rig.sent() == []


async def test_held_zone_first_desired_off_repairs(make_rig: MakeRig) -> None:
    rig = await started(make_rig)
    rig.want(MAIN, on=False, level=-50, playing=False)  # no desired state before
    await rig.settle()
    assert_repaired_to(rig, -50)


async def test_playing_off_never_repairs(make_rig: MakeRig) -> None:
    rig = await started(make_rig)
    rig.want(MAIN, input="phono", level=-30, playing=True)
    rig.want(MAIN, on=False, input="phono", level=-30, playing=True)
    assert not amp(rig).maintaining
    await rig.settle()
    assert rig.sent() == [("MAIN_OFF", 1)]


async def test_off_to_off_does_not_repair_again(make_rig: MakeRig) -> None:
    rig = await started(make_rig)
    rig.want(MAIN, on=False, input="phono", level=-30, playing=True)
    rig.want(MAIN, on=False, input="phono", level=-40, playing=False)  # still believed on
    assert not amp(rig).maintaining
    await rig.settle()
    assert rig.sent() == [("MAIN_OFF", 1)]


async def test_adopt_never_repairs(make_rig: MakeRig) -> None:
    rig = await started(make_rig)
    amp(rig).adopt(MAIN, ZoneDesired(False, "phono", -30), playing=False)
    assert not amp(rig).maintaining
    assert amp(rig).desired(MAIN) == ZoneDesired(False, "phono", -30)
    await rig.settle()
    assert rig.sent() == [("MAIN_OFF", 1)]


# --- jobs ----------------------------------------------------------------------------------


async def test_maintaining_tracks_repair_and_nightly(make_rig: MakeRig) -> None:
    rig = await started(make_rig)
    rig.want(MAIN, input="phono", level=-30, playing=True)
    rig.want(MAIN, on=False, level=-50, playing=False)
    assert amp(rig).maintaining
    await rig.settle()
    assert not amp(rig).maintaining

    rig.want(ZONE2, on=False, level=-90, playing=False)  # known off: no repair
    assert not amp(rig).maintaining
    nightly = NightlyJob((MAIN, ZONE2))
    amp(rig).request(nightly)
    assert amp(rig).maintaining
    await rig.settle()
    assert not amp(rig).maintaining
    assert rig.jobs == [(nightly, "done")]
    assert rig.presses()[-1] == "POWER_OFF"


async def test_fix_and_nightly_forwarded_with_outcomes(make_rig: MakeRig) -> None:
    rig = await started(make_rig, zones={MAIN: on(-60), ZONE2: truth()})
    rig.want(MAIN, level=-60, playing=True)
    fix = FixJob((MAIN,))
    amp(rig).request(fix)
    assert not amp(rig).maintaining  # a Fix is not maintenance
    await rig.settle()
    assert rig.jobs == [(fix, "done")]

    nightly = NightlyJob((MAIN,))
    amp(rig).request(nightly)  # MAIN is playing: preempted before it starts
    await rig.settle()
    assert rig.jobs == [(fix, "done"), (nightly, "dropped")]
    assert not amp(rig).maintaining


# --- delegation ----------------------------------------------------------------------------


async def test_connection_forwarded(make_rig: MakeRig) -> None:
    rig = make_rig(button=True, zones={MAIN: truth(), ZONE2: truth()})
    await rig.start(connected=False)
    rig.want(MAIN, level=-60)
    await rig.advance(5)
    assert not amp(rig).connected and rig.sent() == []
    await amp(rig).start()
    assert rig.connections == [True]
    await rig.settle()
    assert rig.sent()[0] == ("MAIN_ON", 1)
    rig.transport.set_connected(False)
    assert rig.connections == [True, False]


async def test_delegates_state_inputs_and_stop_is_idempotent(make_rig: MakeRig) -> None:
    rig = await started(make_rig)
    button = amp(rig)
    assert button.state is rig.driver.state
    assert button.state.zones[MAIN] == ZoneState(True, "phono", LevelRange.at(-30))
    assert button.connected
    assert button.inputs(MAIN) == frozenset(INPUTS[MAIN])
    assert button.inputs(ZONE2) == frozenset(INPUTS[ZONE2])
    assert button.desired(MAIN) is None
    rig.want(MAIN, input="phono", level=-30)
    assert button.desired(MAIN) == ZoneDesired(True, "phono", -30)
    await rig.settle()
    assert button.idle
    await button.wait_idle()
    assert rig.changes == []  # nothing sent, nothing changed
    await button.stop()
    await button.stop()
    assert not button.connected


def test_fake_amp_exposed_only_for_the_fake_transport(option1_data: dict[str, Any]) -> None:
    option1_data["ir"]["transport"] = "fake"
    fake = make_amp(make_config(option1_data), Secrets(), FakeClock(), None, NO_CALLBACKS)
    assert isinstance(fake, ButtonAmp)
    assert isinstance(fake.fake_amp, FakeDenonAmp)

    option1_data["ir"]["transport"] = "lirc"
    cfg = make_config(option1_data)
    lirc = ButtonAmp(cfg, FakeClock(), initial_state(cfg.amp), NO_CALLBACKS)
    assert lirc.fake_amp is None


def test_make_amp_starts_from_the_saved_zones(option1_data: dict[str, Any]) -> None:
    option1_data["ir"]["transport"] = "fake"
    saved = {MAIN: ZoneState(True, "cd", LevelRange.at(-70))}
    button = make_amp(make_config(option1_data), Secrets(), FakeClock(), saved, NO_CALLBACKS)
    assert button.state.zones[MAIN] == saved[MAIN]
    assert button.state.zones[ZONE2].on is None
    assert isinstance(button, ButtonAmp) and button.fake_amp is not None
    assert button.fake_amp.zones[MAIN] == FakeZoneState(on=True, input="cd", level=-70)
