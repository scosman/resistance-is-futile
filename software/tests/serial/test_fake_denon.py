"""The model amp and its in-process link: the behaviour the driver tests rely on."""

import pytest
from serial_rig import MAIN, ZONE2, dbl, zones

from stereo.clock import FakeClock
from stereo.serial.fake import WAKE_BURST, FakeDenon, FakeLink
from stereo.serial.link import LinkDown


def model(**kwargs: object) -> tuple[FakeDenon, FakeClock]:
    clock = FakeClock()
    return FakeDenon(clock, **kwargs), clock  # type: ignore[arg-type]


def test_queries_answer_the_current_state() -> None:
    amp, _ = model(power=True, zones=zones((True, "DVD", -34.5), (False, "CD", -40.0)))
    assert amp.feed("PW?") == ["PWON"]
    assert amp.feed("ZM?") == ["ZMON"]
    assert amp.feed("MV?") == ["MV455"]
    assert amp.feed("SI?") == ["SIDVD"]
    assert amp.feed("MU?") == ["MUOFF"]
    assert amp.feed("Z2?") == ["Z2OFF", "Z2CD", "Z240"]


def test_sets_apply_and_echo() -> None:
    amp, _ = model(power=True)
    assert amp.feed("MV40") == ["MV40"]
    assert amp.feed("SITV/CBL") == ["SITV/CBL"]
    assert amp.feed("Z2ON") == ["Z2ON"]
    assert amp.feed("Z230") == ["Z230"]
    assert amp.feed("Z2PHONO") == ["Z2PHONO"]
    assert (amp.zones[MAIN].level, amp.zones[MAIN].input) == (dbl(-40.0), "TV/CBL")
    assert (amp.on(ZONE2), amp.zones[ZONE2].level, amp.zones[ZONE2].input) == (
        True,
        dbl(-50.0),
        "PHONO",
    )
    quiet, _ = model(power=True, echo_sets=False)
    assert quiet.feed("MV40") == []
    assert quiet.zones[MAIN].level == dbl(-40.0)


def test_bad_commands_are_ignored_silently() -> None:
    amp, _ = model(power=True)
    for cmd in ("MV99", "MVMAX 98", "Z205", "SIXYZ", "Z2SOURCE", "XX", ""):
        assert amp.feed(cmd) == []
    assert amp.zones[MAIN].level == dbl(-50.0)


def test_volume_limit_lands_on_the_limit() -> None:
    amp, _ = model(power=True, limit={MAIN: dbl(-45.0)})
    assert amp.feed("MV40") == ["MV35"]


def test_ignore_drops_chosen_commands() -> None:
    amp, _ = model(power=True, ignore=lambda cmd: cmd == "MV40")
    assert amp.feed("MV40") == []
    assert amp.feed("MV?") == ["MV30"]
    assert amp.received == ["MV40", "MV?"]


async def test_pwon_wakes_with_a_burst_then_ignores_sets_for_the_settle() -> None:
    amp, clock = model(settle_s=4.0, zones=zones((True, "CD", -50.0), (True, "CD", -50.0)))
    assert amp.feed("PW?") == ["PWSTANDBY"]  # standby: answers PW?
    assert amp.feed("PWON") == ["PWON", "ZMON", "Z2ON", *WAKE_BURST]
    await clock.advance(3.9)
    assert amp.feed("MV?") == ["MV30"]  # queries answered during settle
    assert amp.feed("MV40") == []  # sets ignored during settle
    await clock.advance(0.1)
    assert amp.feed("MV40") == ["MV40"]  # settle done: sets accepted
    assert amp.feed("PWSTANDBY") == ["PWSTANDBY"]
    assert not amp.on(MAIN) and amp.zones[MAIN].on  # the switch is remembered


def test_standby_answers_pw() -> None:
    amp, _ = model()
    assert amp.feed("PW?") == ["PWSTANDBY"]  # the default: answers PW? in standby
    assert amp.feed("MV?") == []  # only PW? is answered in standby


def test_standby_silent_suppresses_pw_answer() -> None:
    amp, _ = model(standby_silent=True)
    assert amp.feed("PW?") == []  # silent: no answer (simulates no mains)


def test_changes_at_the_amp_are_emitted() -> None:
    amp, _ = model(power=True)
    lines: list[str] = []
    amp.listen(lines.append)
    amp.knob(MAIN, dbl(-30.0))
    amp.knob(ZONE2, dbl(-30.0))  # Zone 2 is off: nothing happens
    amp.remote_input(MAIN, "phono")
    amp.remote_power(ZONE2, True)
    amp.remote_power(None, False)
    amp.remote_power(MAIN, True)  # from standby: wakes with main alone
    assert lines == ["MV50", "SIPHONO", "Z2ON", "PWSTANDBY", "PWON", "ZMON"]
    assert amp.on(MAIN) and not amp.on(ZONE2)
    assert amp.zones[ZONE2].level == dbl(-50.0)


def test_mains_off_is_silent_and_returns_in_standby() -> None:
    amp, _ = model(power=True)
    lines: list[str] = []
    amp.listen(lines.append)
    amp.mains(False)
    assert amp.feed("PWON") == []
    amp.remote_power(None, True)
    assert lines == []
    amp.mains(True)
    assert not amp.power
    amp.mains(True)  # no change
    assert amp.feed("PWON")[0] == "PWON"


async def test_fake_link_delivers_in_order_after_the_latency() -> None:
    clock = FakeClock()
    amp = FakeDenon(clock, power=True)
    link = FakeLink(amp, clock, latency_s=0.02)
    lines: list[str] = []
    states: list[bool] = []
    link.subscribe(lines.append, states.append)
    with pytest.raises(LinkDown):
        await link.send("PW?")
    await link.start()
    await link.send("Z2?")
    await clock.advance(0.03)
    assert lines == ["Z2OFF"]
    await clock.advance(0.1)
    assert lines == ["Z2OFF", "Z2CD", "Z230"]
    await link.send("PW?")
    link.unplug()  # lines on their way are lost
    await clock.advance(1)
    assert lines == ["Z2OFF", "Z2CD", "Z230"]
    assert states == [True, False]
    amp.knob(MAIN, dbl(-30.0))
    link.replug()
    await clock.advance(1)
    assert states == [True, False, True] and lines[-1:] == ["Z230"]
    await link.stop()
    assert states == [True, False, True, False]
    assert [cmd for _, cmd in link.sent] == ["Z2?", "PW?"]
