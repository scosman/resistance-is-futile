"""`SerialAmp` scenarios on the model amp in virtual time."""

import itertools
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from serial_rig import MAIN, ZONE2, SerialRig, dbl, off, on, serial_config, zones

from stereo.amp.amp import AmpCallbacks, FixJob, NightlyJob
from stereo.amp.driver import SafetyError
from stereo.amp.factory import make_amp
from stereo.amp.model import LevelRange, ZoneDesired, ZoneId, ZoneState
from stereo.clock import FakeClock
from stereo.config import Secrets
from stereo.serial.amp import ABSENT_POLL_S, SerialAmp
from stereo.serial.fake import FakeLink
from stereo.serial.link import DenonLink

READ = ["PW?", "ZM?", "MV?", "SI?", "Z2?"]


@pytest.fixture
async def make_rig() -> AsyncIterator[Callable[..., SerialRig]]:
    rigs: list[SerialRig] = []

    def factory(*args: Any, **kwargs: Any) -> SerialRig:
        rig = SerialRig(*args, **kwargs)
        rigs.append(rig)
        return rig

    yield factory
    for rig in rigs:
        await rig.stop()


async def started(make_rig: Callable[..., SerialRig], **kwargs: Any) -> SerialRig:
    rig = await make_rig(**kwargs).start()
    await rig.settle()
    return rig


async def test_startup_reads_state_sends_nothing_else(make_rig: Callable[..., SerialRig]) -> None:
    rig = await started(
        make_rig, power=True, zones=zones((True, "DVD", -34.5), (True, "CD", -40.0))
    )
    assert rig.sent() == READ
    assert rig.reported(MAIN) == (True, "dvd", dbl(-34.5))
    assert rig.reported(ZONE2) == (True, "cd", dbl(-40.0))
    assert rig.connections == [True]
    assert rig.externals == []
    await rig.advance(20)
    assert rig.sent() == READ  # nothing until the Controller asks (and no keepalive yet)


async def test_startup_in_standby_reads_standby_and_connected(
    make_rig: Callable[..., SerialRig],
) -> None:
    rig = await started(make_rig)
    assert rig.sent() == ["PW?"]  # amp answers PWSTANDBY
    assert rig.reported(MAIN) == (False, None, None)
    assert rig.reported(ZONE2) == (False, None, None)
    assert rig.amp.state.standby
    assert rig.connections == [True]
    assert rig.amp.connected


async def test_power_on_from_standby_waits_settle_then_on_input_level(
    make_rig: Callable[..., SerialRig],
) -> None:
    rig = await started(make_rig, zones=zones((False, "DVD", -50.0), (False, "CD", -50.0)))
    rig.amp.set_desired(MAIN, on("cd", -40.0), playing=True)
    await rig.settle()
    assert rig.sent() == ["PW?", "PWON", *READ, "ZMON", "SICD", "MV40"]
    pwon_at = next(t for t, cmd in rig.link.sent if cmd == "PWON")
    settle_s = rig.cfg.amp.serial.settle_s
    early = [cmd for t, cmd in rig.link.sent if pwon_at <= t < pwon_at + settle_s]
    assert early == ["PWON"]
    assert rig.amp.state.ready_at == pwon_at + settle_s
    assert rig.model.on(MAIN) and not rig.model.on(ZONE2)
    assert (rig.model.zones[MAIN].input, rig.model.zones[MAIN].level) == ("CD", dbl(-40.0))
    assert rig.reported(MAIN) == (True, "cd", dbl(-40.0))
    assert rig.externals == []  # the wake burst and the read are the amp answering us


async def amp_on(make_rig: Callable[..., SerialRig], **kwargs: Any) -> SerialRig:
    """The amp on, main playing cd at -60 dB and Zone 2 cd at -50 dB, desired = reported."""
    kwargs.setdefault("zones", zones((True, "CD", -60.0), (True, "CD", -50.0)))
    rig = await started(make_rig, power=True, **kwargs)
    rig.amp.set_desired(MAIN, on("cd", -60.0), playing=True)
    rig.amp.set_desired(ZONE2, on("cd", -50.0), playing=True)
    await rig.settle()
    assert rig.sent() == READ
    return rig


async def test_volume_jump_is_one_command(make_rig: Callable[..., SerialRig]) -> None:
    rig = await amp_on(make_rig)
    mark = rig.mark()
    rig.amp.set_desired(MAIN, on("cd", -20.0), playing=True)
    await rig.settle()
    assert rig.sent_since(mark) == ["MV60"]
    assert rig.model.zones[MAIN].level == dbl(-20.0)


async def test_slider_drag_coalesces(make_rig: Callable[..., SerialRig]) -> None:
    rig = await amp_on(make_rig)
    mark = rig.mark()
    for i in range(20):
        rig.amp.set_desired(MAIN, on("cd", -59.5 + i / 2), playing=True)
        await rig.advance(0.001)
    await rig.settle()
    sent = rig.sent_since(mark)
    assert len(sent) <= 2 and sent[-1] == "MV30"
    assert rig.model.zones[MAIN].level == dbl(-50.0)


async def test_zone2_whole_db(make_rig: Callable[..., SerialRig]) -> None:
    rig = await amp_on(make_rig)
    mark = rig.mark()
    rig.amp.set_desired(ZONE2, on("cd", -31.0), playing=True)
    await rig.settle()
    assert rig.sent_since(mark) == ["Z249"]
    assert rig.reported(ZONE2) == (True, "cd", dbl(-31.0))


async def test_knob_change_not_fought_and_reported_external(
    make_rig: Callable[..., SerialRig],
) -> None:
    rig = await amp_on(make_rig)
    mark = rig.mark()
    rig.model.knob(MAIN, dbl(-30.0))
    rig.model.knob(ZONE2, dbl(-20.0))
    await rig.settle()
    assert rig.sent_since(mark) == []
    assert [(zone, z.level.lo) for zone, z in rig.externals] == [
        (MAIN, dbl(-30.0)),
        (ZONE2, dbl(-20.0)),
    ]
    assert rig.reported(MAIN) == (True, "cd", dbl(-30.0))


async def test_remote_power_off_not_fought(make_rig: Callable[..., SerialRig]) -> None:
    rig = await amp_on(make_rig)
    mark = rig.mark()
    rig.model.remote_power(MAIN, False)
    await rig.settle()
    assert rig.externals == [(MAIN, rig.amp.state.zones[MAIN])]
    assert rig.reported(MAIN)[0] is False
    rig.amp.set_desired(MAIN, on("cd", -40.0), playing=True)  # a volume change: still off
    await rig.settle()
    assert rig.sent_since(mark) == []
    assert not rig.model.on(MAIN)
    # Released: already off, so only the chassis goes once Zone 2 is off too.
    rig.amp.set_desired(MAIN, off("cd", -45.0), playing=False)
    rig.amp.set_desired(ZONE2, off("cd", -50.0), playing=False)
    await rig.settle()
    assert rig.sent_since(mark) == ["Z2OFF", "PWSTANDBY"]


async def test_remote_input_change_not_fought(make_rig: Callable[..., SerialRig]) -> None:
    rig = await amp_on(make_rig)
    mark = rig.mark()
    rig.model.remote_input(MAIN, "tuner")
    await rig.settle()
    assert rig.reported(MAIN) == (True, "tuner", dbl(-60.0))
    rig.amp.set_desired(MAIN, on("cd", -55.0), playing=True)
    await rig.settle()
    assert rig.sent_since(mark) == ["MV25"]  # the level only: the input isn't re-sent


async def test_power_on_edge_reasserts_input_and_level(
    make_rig: Callable[..., SerialRig],
) -> None:
    rig = await amp_on(make_rig)
    rig.amp.set_desired(ZONE2, off("cd", -50.0), playing=False)
    rig.amp.set_desired(MAIN, off("cd", -60.0), playing=False)
    await rig.settle()
    assert rig.model.power is False
    rig.model.zones[MAIN].input = "DVD"  # changed while in standby, unseen
    mark = rig.mark()
    rig.amp.set_desired(MAIN, on("cd", -60.0), playing=True)
    await rig.settle()
    assert rig.sets_since(mark) == ["PWON", "ZMON", "SICD"]  # the level was already right
    assert rig.model.zones[MAIN].input == "CD"


async def test_off_sets_resume_level_then_off_then_standby(
    make_rig: Callable[..., SerialRig],
) -> None:
    rig = await amp_on(make_rig)
    mark = rig.mark()
    rig.amp.set_desired(MAIN, off("cd", -45.0), playing=False)
    await rig.settle()
    assert rig.sent_since(mark) == ["MV35", "ZMOFF"]
    assert rig.model.power  # Zone 2 still plays
    mark = rig.mark()
    rig.amp.set_desired(ZONE2, off("cd", -50.0), playing=False)
    await rig.settle()
    assert rig.sent_since(mark) == ["Z2OFF", "PWSTANDBY"]
    assert rig.model.power is False
    assert rig.model.zones[MAIN].level == dbl(-45.0)  # Power On Level = Last: resumes here
    assert rig.amp.state.standby


async def test_a_zone_switched_on_at_the_amp_keeps_the_chassis_on(
    make_rig: Callable[..., SerialRig],
) -> None:
    rig = await amp_on(make_rig, zones=zones((True, "CD", -60.0), (True, "CD", -50.0)))
    rig.amp.set_desired(ZONE2, off("cd", -50.0), playing=False)
    await rig.settle()
    rig.amp.set_desired(MAIN, ZoneDesired(True, "cd", dbl(-60.0)), playing=True)
    await rig.settle()
    mark = rig.mark()
    rig.model.remote_power(ZONE2, True)  # someone switched Zone 2 back on
    rig.amp.set_desired(MAIN, off("cd", -60.0), playing=False)
    await rig.settle()
    assert rig.sent_since(mark) == ["ZMOFF"]
    assert rig.model.on(ZONE2)


async def test_unconfirmed_set_queries_then_retries_then_gives_up(
    make_rig: Callable[..., SerialRig], caplog: pytest.LogCaptureFixture
) -> None:
    rig = await amp_on(make_rig)
    rig.model.ignore = lambda cmd: cmd == "MV40"
    mark = rig.mark()
    rig.amp.set_desired(MAIN, on("cd", -40.0), playing=True)
    await rig.settle()
    assert rig.sent_since(mark) == ["MV40", "MV?"] * 3
    assert "set not confirmed" in caplog.text
    assert rig.amp.connected  # the amp answered the queries
    rig.model.ignore = lambda cmd: False
    mark = rig.mark()
    rig.amp.request(FixJob((MAIN,)))  # Fix tries again
    await rig.settle()
    assert rig.sent_since(mark) == [*READ, "MV40"]
    assert rig.model.zones[MAIN].level == dbl(-40.0)


async def test_lost_echo_is_confirmed_by_the_query(make_rig: Callable[..., SerialRig]) -> None:
    rig = await amp_on(make_rig, echo_sets=False)
    mark = rig.mark()
    rig.amp.set_desired(MAIN, on("cd", -40.0), playing=True)
    rig.amp.set_desired(ZONE2, on("cd", -30.0), playing=True)
    await rig.settle()
    assert rig.sent_since(mark) == ["MV40", "MV?", "Z250", "Z2?"]


async def test_value_differs_in_echo_accepted(make_rig: Callable[..., SerialRig]) -> None:
    rig = await amp_on(make_rig, limit={MAIN: dbl(-45.0)})
    mark = rig.mark()
    rig.amp.set_desired(MAIN, on("cd", -40.0), playing=True)
    await rig.settle()
    assert rig.sent_since(mark) == ["MV40"]
    assert rig.reported(MAIN) == (True, "cd", dbl(-45.0))
    assert rig.externals == []


async def test_fix_reads_and_reasserts(make_rig: Callable[..., SerialRig]) -> None:
    rig = await amp_on(make_rig)
    rig.model.remote_input(MAIN, "dvd")
    rig.model.knob(MAIN, dbl(-30.0))
    rig.model.knob(ZONE2, dbl(-45.0))
    await rig.settle()
    mark = rig.mark()
    job = FixJob((MAIN, ZONE2))
    rig.amp.request(job)
    assert rig.jobs == []
    await rig.settle()
    assert rig.sent_since(mark) == [*READ, "SICD", "MV20", "Z230"]
    assert rig.jobs == [(job, "done")]


async def test_fix_skips_a_zone_that_is_off(make_rig: Callable[..., SerialRig]) -> None:
    rig = await amp_on(make_rig)
    rig.model.remote_power(ZONE2, False)
    rig.model.knob(ZONE2, dbl(-45.0))
    await rig.settle()
    mark = rig.mark()
    rig.amp.request(FixJob((MAIN, ZONE2)))
    await rig.settle()
    assert rig.sent_since(mark) == READ
    assert len(rig.jobs) == 1 and rig.jobs[0][1] == "done"


async def test_fix_is_dropped_while_the_link_stays_down(
    make_rig: Callable[..., SerialRig],
) -> None:
    rig = await amp_on(make_rig)
    rig.link.unplug()
    job = FixJob((MAIN,))
    rig.amp.request(job)
    await rig.advance(9)
    assert rig.jobs == []
    await rig.advance(2)
    assert rig.jobs == [(job, "dropped")]


async def test_nightly_done_immediately(make_rig: Callable[..., SerialRig]) -> None:
    rig = await amp_on(make_rig)
    mark = rig.mark()
    job = NightlyJob((MAIN, ZONE2))
    rig.amp.request(job)
    assert rig.jobs == []  # never from inside request()
    await rig.settle()
    assert rig.jobs == [(job, "done")]
    assert rig.sent_since(mark) == []
    assert rig.amp.maintaining is False


async def test_link_down_then_up_rereads_and_sends_pending(
    make_rig: Callable[..., SerialRig],
) -> None:
    rig = await amp_on(make_rig)
    rig.link.unplug()
    await rig.advance(1)
    assert rig.connections == [True, False]
    assert rig.reported(MAIN) == (None, None, None)
    rig.amp.set_desired(MAIN, on("cd", -40.0), playing=True)
    await rig.advance(5)
    mark = rig.mark()
    rig.link.replug()
    await rig.settle()
    assert rig.connections == [True, False, True]
    assert rig.sent_since(mark) == [*READ, "MV40"]  # Zone 2, unchanged, isn't re-sent


async def test_link_down_mid_set_resends_after_reconnect(
    make_rig: Callable[..., SerialRig],
) -> None:
    rig = await amp_on(make_rig, echo_sets=False)
    rig.amp.set_desired(MAIN, on("cd", -40.0), playing=True)
    await rig.advance(0.2)  # MV40 sent, waiting for the (lost) echo
    rig.link.unplug()
    await rig.advance(1)
    mark = rig.mark()
    rig.link.replug()
    await rig.settle()
    assert rig.sent_since(mark) == READ  # it landed before the drop: nothing to resend


async def test_amp_mains_off_marks_unknown_and_wakes_it_when_power_returns(
    make_rig: Callable[..., SerialRig],
) -> None:
    rig = await amp_on(make_rig)
    rig.model.mains(False)
    keepalive_s = rig.cfg.amp.serial.keepalive_s
    await rig.advance(keepalive_s + 2)
    assert rig.connections == [True, False]
    assert rig.reported(MAIN) == (None, None, None)
    mark = rig.mark()
    await rig.advance(30)
    polls = rig.sent_since(mark)
    assert len(polls) >= 3 and set(polls) == {"PWON"}  # zones want on: the poll is a wake

    # Back on, in standby (silent): the next wake brings the session back.
    rig.model.mains(True)
    await rig.settle()
    assert rig.connections == [True, False, True]
    assert rig.model.on(MAIN) and rig.model.zones[MAIN].level == dbl(-60.0)
    assert rig.model.on(ZONE2) and rig.model.zones[ZONE2].level == dbl(-50.0)


async def test_amp_not_answering_with_nothing_wanted_polls_pw(
    make_rig: Callable[..., SerialRig],
) -> None:
    rig = await started(make_rig, power=True)  # held: nothing asked
    rig.model.mains(False)
    await rig.advance(rig.cfg.amp.serial.keepalive_s + 2)
    assert rig.connections == [True, False]
    mark = rig.mark()
    await rig.advance(4 * ABSENT_POLL_S)
    assert rig.sent_since(mark) == ["PW?"] * 4
    rig.model.mains(True)  # in standby, this model answers PW?
    await rig.settle()
    assert rig.connections == [True, False, True]
    assert rig.amp.state.standby and rig.reported(MAIN)[0] is False
    assert not rig.model.power


async def test_keepalive_while_on(make_rig: Callable[..., SerialRig]) -> None:
    rig = await amp_on(make_rig)
    mark = rig.mark()
    await rig.advance(3 * rig.cfg.amp.serial.keepalive_s + 1)
    assert rig.sent_since(mark) == ["PW?"] * 3
    assert rig.connections == [True]


async def test_no_reply_to_pwon_is_amp_not_answering(make_rig: Callable[..., SerialRig]) -> None:
    rig = await started(make_rig)
    rig.model.mains(False)
    rig.amp.set_desired(MAIN, on("cd", -40.0), playing=True)
    await rig.advance(rig.cfg.amp.serial.settle_s + 3)
    assert rig.connections == [True, False]
    rig.model.mains(True)
    await rig.settle()  # the absent poll's PWON (a zone still wants on) wakes it
    assert rig.connections == [True, False, True]
    assert rig.model.on(MAIN) and rig.model.zones[MAIN].input == "CD"


async def test_unsolicited_pwon_holds_and_rereads(make_rig: Callable[..., SerialRig]) -> None:
    rig = await started(make_rig, zones=zones((True, "DVD", -50.0), (False, "CD", -50.0)))
    rig.amp.set_desired(MAIN, off("cd", -50.0), playing=False)
    await rig.settle()
    mark = rig.mark()
    rig.model.remote_power(None, True)
    await rig.advance(1)
    assert rig.sent_since(mark) == []  # settling
    await rig.settle()
    assert rig.sent_since(mark) == READ  # read, and left on: not fought
    first = next(t for t, cmd in rig.link.sent[mark:])
    assert first >= rig.cfg.amp.serial.settle_s
    assert rig.reported(MAIN) == (True, "dvd", dbl(-50.0))
    assert rig.model.on(MAIN)


async def test_pwon_turns_back_off_a_zone_desired_off(
    make_rig: Callable[..., SerialRig],
) -> None:
    rig = await started(make_rig, zones=zones((True, "CD", -50.0), (False, "CD", -50.0)))
    rig.amp.set_desired(MAIN, off("cd", -50.0), playing=False)
    rig.amp.set_desired(ZONE2, on("cd", -40.0), playing=True)
    await rig.settle()
    assert rig.sets_since(0) == ["PWON", "ZMOFF", "Z2ON", "Z240"]
    assert not rig.model.on(MAIN) and rig.model.on(ZONE2)


async def test_wake_sets_the_resume_level_before_switching_a_zone_back_off(
    make_rig: Callable[..., SerialRig],
) -> None:
    rig = await started(make_rig, power=True, zones=zones((True, "CD", -60.0), (True, "CD", -30.0)))
    rig.amp.set_desired(MAIN, on("cd", -60.0), playing=True)
    rig.amp.set_desired(ZONE2, on("cd", -30.0), playing=True)
    await rig.settle()
    rig.model.remote_power(None, False)  # standby from the remote: both zones stay remembered on
    await rig.settle()
    rig.amp.set_desired(MAIN, off("cd", -60.0), playing=False)
    rig.amp.set_desired(ZONE2, off("cd", -50.0), playing=False)
    await rig.settle()
    mark = rig.mark()
    rig.amp.set_desired(MAIN, on("cd", -60.0), playing=True)
    await rig.settle()
    assert rig.sets_since(mark) == ["PWON", "Z230", "Z2OFF"]  # Zone 2 counts from -80 dB
    assert rig.model.on(MAIN) and not rig.model.on(ZONE2)
    assert rig.model.zones[ZONE2].level == dbl(-50.0)


async def test_adopt_during_power_on_keeps_the_input_to_send(
    make_rig: Callable[..., SerialRig],
) -> None:
    rig = await started(make_rig, zones=zones((True, "DVD", -50.0), (False, "CD", -50.0)))
    rig.amp.set_desired(MAIN, on("cd", -40.0), playing=True)
    await rig.advance(1)  # PWON sent, settling
    rig.amp.adopt(MAIN, on("cd", -50.0), playing=True)
    await rig.settle()
    assert rig.sets_since(0) == ["PWON", "SICD"]
    assert rig.model.zones[MAIN].level == dbl(-50.0)


async def test_adopt_sends_nothing(make_rig: Callable[..., SerialRig]) -> None:
    rig = await amp_on(make_rig)
    mark = rig.mark()
    rig.model.knob(MAIN, dbl(-30.0))
    await rig.settle()
    rig.amp.adopt(MAIN, on("cd", -30.0), playing=True)
    await rig.settle()
    assert rig.sent_since(mark) == []
    assert rig.amp.desired(MAIN) == on("cd", -30.0)


async def test_above_cap_raises_safety_error(make_rig: Callable[..., SerialRig]) -> None:
    rig = await amp_on(make_rig)
    rig.amp.set_desired(MAIN, on("cd", -5.0), playing=True)  # cap -7.5 dB
    await rig.clock.advance(1)
    assert rig.task is not None and rig.task.done()
    with pytest.raises(SafetyError):
        rig.task.result()
    assert not any(cmd.startswith("MV") and not cmd.endswith("?") for cmd in rig.sent())
    rig.task = None


async def test_an_input_the_zone_lacks_is_refused(make_rig: Callable[..., SerialRig]) -> None:
    rig = make_rig()
    assert "hdp" not in rig.amp.inputs(MAIN)
    with pytest.raises(ValueError, match="hdp"):
        rig.amp.set_desired(MAIN, on("hdp", -40.0), playing=True)


async def test_config_timings_are_used(make_rig: Callable[..., SerialRig]) -> None:
    cfg = serial_config(settle_s=1.5, min_gap_ms=200)
    rig = await started(make_rig, cfg=cfg)
    rig.amp.set_desired(MAIN, on("cd", -40.0), playing=True)
    await rig.settle()
    times = [t for t, _ in rig.link.sent]
    assert all(b - a >= 0.2 - 1e-9 for a, b in itertools.pairwise(times))
    pwon_at = next(t for t, cmd in rig.link.sent if cmd == "PWON")
    assert next(t for t, cmd in rig.link.sent if cmd == "ZM?") >= pwon_at + 1.5


def test_make_amp_builds_the_serial_driver_and_ignores_saved_zones() -> None:
    callbacks = AmpCallbacks(lambda s: None, lambda z, s: None, lambda j, o: None, lambda c: None)
    saved = {zone: ZoneState(True, "cd", LevelRange.at(dbl(-40.0))) for zone in ZoneId}
    fake = make_amp(serial_config(), Secrets(), FakeClock(), saved, callbacks)
    assert isinstance(fake, SerialAmp) and isinstance(fake.link, FakeLink)
    assert fake.state.zones[MAIN].on is None  # the amp is read at startup instead
    real = make_amp(serial_config(device="/dev/ttyUSB9"), Secrets(), FakeClock(), None, callbacks)
    assert isinstance(real, SerialAmp) and isinstance(real.link, DenonLink)


async def test_pwon_switches_back_off_a_held_zone_it_brought_back(
    make_rig: Callable[..., SerialRig],
) -> None:
    # Standby with both zones remembered on; the Controller has asked nothing for Zone 2.
    rig = await started(make_rig, zones=zones((True, "CD", -50.0), (True, "CD", -50.0)))
    rig.amp.set_desired(MAIN, on("phono", -40.0), playing=True)
    await rig.settle()
    assert rig.sets_since(0) == ["PWON", "SIPHONO", "MV40", "Z2OFF"]
    assert rig.amp.desired(ZONE2) is None and not rig.model.on(ZONE2)
    rig.amp.set_desired(MAIN, off("cd", -40.0), playing=False)
    await rig.settle()
    assert rig.sets_since(0)[-2:] == ["ZMOFF", "PWSTANDBY"]
    assert not rig.model.power


async def test_pwon_leaves_a_zone_last_known_on(make_rig: Callable[..., SerialRig]) -> None:
    rig = await amp_on(make_rig)
    rig.amp.set_desired(ZONE2, off("cd", -50.0), playing=False)
    await rig.settle()
    rig.model.remote_power(ZONE2, True)  # back on at the amp: left alone
    await rig.settle()
    mark = rig.mark()
    rig.model.ignore = lambda cmd: cmd == "PW?"  # one missed keepalive, then the wake
    await rig.advance(rig.cfg.amp.serial.keepalive_s + 2)
    rig.model.ignore = lambda cmd: False
    await rig.settle()
    assert rig.connections == [True, False, True]
    assert rig.sets_since(mark) == ["PWON"]  # nothing else: Zone 2 isn't switched off
    assert rig.model.on(ZONE2)


async def test_a_missed_reply_doesnt_undo_a_change_made_at_the_amp(
    make_rig: Callable[..., SerialRig],
) -> None:
    rig = await amp_on(make_rig)
    rig.model.remote_input(MAIN, "tuner")
    rig.model.knob(ZONE2, dbl(-30.0))
    await rig.settle()
    mark = rig.mark()
    rig.model.ignore = lambda cmd: cmd == "PW?"  # one missed keepalive, then the wake
    await rig.advance(rig.cfg.amp.serial.keepalive_s + 2)
    rig.model.ignore = lambda cmd: False
    await rig.settle()
    assert rig.connections == [True, False, True]
    assert rig.sets_since(mark) == ["PWON"]
    assert rig.model.zones[MAIN].input == "TUNER"
    assert rig.model.zones[ZONE2].level == dbl(-30.0)


async def test_a_line_during_the_pacing_is_not_the_reply(
    make_rig: Callable[..., SerialRig],
) -> None:
    rig = await amp_on(make_rig, cfg=serial_config(min_gap_ms=1000))
    rig.amp.set_desired(MAIN, on("cd", -40.0), playing=True)
    rig.amp.set_desired(ZONE2, on("cd", -40.0), playing=True)
    await rig.advance(0.5)  # MV40 sent and echoed; Z240 waits out the gap
    rig.model.knob(ZONE2, dbl(-30.0))
    await rig.settle()
    assert [(zone, z.level.lo) for zone, z in rig.externals] == [(ZONE2, dbl(-30.0))]
    assert rig.sent()[-1] == "Z240"
    assert rig.model.zones[ZONE2].level == dbl(-40.0)


# --- replug defect (backlog item 1) -------------------------------------------------------


async def test_replug_with_first_pw_lost_recovers(
    make_rig: Callable[..., SerialRig],
) -> None:
    """After a replug the first PW? can be lost (a partial line from the plug). The retry
    brings the state back without an extended outage."""
    rig = await amp_on(make_rig)
    rig.link.unplug()
    await rig.advance(1)
    assert rig.connections == [True, False]
    # Replug: the first command after link up is lost.
    first_after = True

    def lose_first(cmd: str) -> bool:
        nonlocal first_after
        if first_after:
            first_after = False
            return True
        return False

    rig.model.ignore = lose_first
    mark = rig.mark()
    rig.link.replug()
    await rig.settle()
    assert rig.connections[-1] is True
    assert rig.amp.connected
    assert rig.reported(MAIN) == (True, "cd", dbl(-60.0))
    # Two PW? sent: the first lost, the retry answered.
    pw_sent = [cmd for cmd in rig.sent_since(mark) if cmd == "PW?"]
    assert len(pw_sent) == 2


# --- standby keepalive (backlog item 2) ----------------------------------------------------


async def test_standby_keepalive_detects_power_loss(
    make_rig: Callable[..., SerialRig],
) -> None:
    """In standby the keepalive PW? runs; a lost reply marks the amp absent."""
    rig = await started(make_rig)  # starts in standby, PW? → PWSTANDBY
    assert rig.amp.connected and rig.amp.state.standby
    keepalive_s = rig.cfg.amp.serial.keepalive_s
    # Keepalive in standby: PW? answered with PWSTANDBY.
    mark = rig.mark()
    await rig.advance(keepalive_s + 1)
    assert "PW?" in rig.sent_since(mark)
    assert rig.amp.connected
    # Mains off: the next keepalive PW? gets no reply → absent.
    rig.model.mains(False)
    await rig.advance(keepalive_s + 2)
    assert not rig.amp.connected


async def test_startup_with_no_power_polls_then_recovers(
    make_rig: Callable[..., SerialRig],
) -> None:
    """No reply at startup marks the amp absent (not standby). When power returns and the
    amp answers, the connection comes back."""
    rig = make_rig()
    rig.model.mains_on = False
    await rig.start()
    await rig.advance(2)  # initial read: PW? x2 (retry), both no reply -> absent
    assert not rig.amp.connected
    assert rig.reported(MAIN) == (None, None, None)
    # Absent poll runs PW? every 5 s.
    mark = rig.mark()
    await rig.advance(ABSENT_POLL_S + 1)
    assert "PW?" in rig.sent_since(mark)
    # Mains returns: the absent poll's PW? gets PWSTANDBY → connected, standby.
    rig.model.mains_on = True
    await rig.settle()
    assert rig.amp.connected
    assert rig.amp.state.standby
