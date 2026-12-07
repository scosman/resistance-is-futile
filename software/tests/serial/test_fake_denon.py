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


def test_auto_standby_when_the_last_zone_goes_off() -> None:
    amp, _ = model(power=True, zones=zones((True, "CD", -50.0), (False, "CD", -50.0)))
    # ZMOFF leaves no zone on: the amp sends the zone line, then PWSTANDBY.
    assert amp.feed("ZMOFF") == ["ZMOFF", "PWSTANDBY"]
    assert not amp.power
    # With both zones on, turning one off does not trigger standby.
    amp2, _ = model(power=True, zones=zones((True, "CD", -50.0), (True, "CD", -50.0)))
    assert amp2.feed("ZMOFF") == ["ZMOFF"]
    assert amp2.power
    assert amp2.feed("Z2OFF") == ["Z2OFF", "PWSTANDBY"]
    assert not amp2.power


def test_auto_standby_from_remote_power() -> None:
    amp, _ = model(power=True, zones=zones((True, "CD", -50.0), (False, "CD", -50.0)))
    lines: list[str] = []
    amp.listen(lines.append)
    amp.remote_power(MAIN, False)
    assert lines == ["ZMOFF", "PWSTANDBY"]
    assert not amp.power


def test_auto_standby_disabled() -> None:
    amp, _ = model(
        power=True, auto_standby=False, zones=zones((True, "CD", -50.0), (False, "CD", -50.0))
    )
    assert amp.feed("ZMOFF") == ["ZMOFF"]
    assert amp.power  # the chassis stays on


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


# --- surround mode (protocol rules B-G, v5.4.0 p.4) ------------------------------------------

STEREO_BURST = ["CVFL 50", "CVFR 50", "CVC 50", "CVSW 50", "CVSL 50", "CVSR 50"]
"""All channels at 0 dB: STEREO doesn't use C, SL, SR (rule C) and nothing is trimmed yet."""


def in_7ch(**kwargs: object) -> FakeDenon:
    """On, main on DVD in 7CH STEREO, Phono in STEREO (the default)."""
    amp, _ = model(power=True, **kwargs)
    amp.zones[MAIN].modes["DVD"] = "7CH STEREO"
    return amp


def test_mode_query_reports_5ch_with_the_sb_amps_on_zone2() -> None:
    amp = in_7ch()
    assert amp.feed("MS?") == ["MS5CH STEREO"]
    amp.zones[MAIN].sb_zone2 = False
    assert amp.feed("MS?") == ["MS7CH STEREO"]
    assert amp.feed("CV?")[-2:] == ["CVSBL 50", "CVSBR 50"]  # SB channels when not on Zone 2
    plain, _ = model(power=True)
    assert plain.feed("MS?") == ["MSSTEREO"]  # the default mode


def test_mode_change_sends_old_new_then_every_channel() -> None:
    amp = in_7ch()
    amp.feed("CVSL 44")
    assert amp.feed("MSSTEREO") == ["MS5CH STEREO", "MSSTEREO", *STEREO_BURST]  # rules G, B, C
    assert amp.mode == "STEREO" and amp.zones[MAIN].modes["DVD"] == "STEREO"
    burst = amp.feed("MS7CH STEREO")
    assert burst[:2] == ["MSSTEREO", "MS5CH STEREO"]
    assert burst[2:] == ["CVFL 50", "CVFR 50", "CVC 50", "CVSW 50", "CVSL 44", "CVSR 50"]


def test_same_mode_again_sends_only_the_mode() -> None:
    amp = in_7ch()
    assert amp.feed("MS7CH STEREO") == ["MS5CH STEREO"]  # rule F


def test_mode_sets_ignored_unless_settable_main_on_and_settled() -> None:
    amp = in_7ch()
    for cmd in ("MS5CH STEREO", "MSQUICK1", "MSstereo"):
        assert amp.feed(cmd) == []
    # Zone 2 on so the chassis stays on when main goes off (auto-standby).
    amp.feed("Z2ON")
    amp.feed("ZMOFF")
    assert amp.feed("MSSTEREO") == []
    assert amp.feed("CVSL 44") == []
    assert amp.feed("PSROOM EQ:OFF") == []
    assert amp.feed("MS?") == ["MS5CH STEREO"]  # queries are still answered
    assert amp.mode == "7CH STEREO" and amp.current_room_eq == "AUDYSSEY"


async def test_mode_set_ignored_during_the_settle() -> None:
    amp, clock = model(settle_s=4.0, zones=zones((True, "DVD", -50.0)))
    amp.feed("PWON")
    assert amp.feed("MS7CH STEREO") == []
    assert amp.feed("MS?") == ["MSSTEREO"]
    await clock.advance(4.0)
    assert amp.feed("MS7CH STEREO")[:2] == ["MSSTEREO", "MS5CH STEREO"]


def test_input_change_recalls_the_inputs_mode() -> None:
    amp = in_7ch()
    assert amp.feed("SIPHONO") == ["SIPHONO", "MSSTEREO", *STEREO_BURST]  # rule D
    assert amp.feed("SICD") == ["SICD"]  # both STEREO: no mode event (rule E)
    assert amp.feed("SIDVD")[:2] == ["SIDVD", "MS5CH STEREO"]
    quiet = in_7ch(echo_sets=False)
    assert quiet.feed("SIPHONO")[:1] == ["MSSTEREO"]  # an event, not an echo
    assert amp.feed("Z2PHONO") == ["Z2PHONO"]  # Zone 2 has no surround mode


def test_input_change_with_main_off_sends_no_mode_lines() -> None:
    # Chassis on for Zone 2, main off: assumed like the mode sets (ignored with main off).
    amp = in_7ch()
    amp.feed("Z2ON")  # Zone 2 on so the chassis stays on when main goes off
    amp.feed("ZMOFF")
    assert amp.feed("SIPHONO") == ["SIPHONO"]
    lines: list[str] = []
    amp.listen(lines.append)
    amp.remote_input(MAIN, "dvd")
    assert lines == ["SIDVD"]
    amp.feed("ZMON")
    assert amp.feed("MS?") == ["MS5CH STEREO"]  # DVD's own mode, recalled


def test_channel_levels_are_kept_per_mode() -> None:
    amp = in_7ch()
    assert amp.feed("CVSL 44") == ["CVSL 44"]
    assert amp.feed("CVSL 44") == []  # the current value: no echo (as MV)
    assert amp.feed("CVSW 00") == ["CVSW 00"]
    assert amp.channel_level("SL") == dbl(-6.0) and amp.channel_level("SW") is None
    assert amp.feed("CV?") == ["CVFL 50", "CVFR 50", "CVC 50", "CVSW 00", "CVSL 44", "CVSR 50"]
    amp.feed("MSSTEREO")
    assert amp.feed("CVSL 40") == []  # STEREO doesn't use the surround channels
    assert amp.feed("CVFL 485") == ["CVFL 485"]
    assert amp.feed("CVFL UP") == []
    assert amp.channel_level("SL") == 0
    amp.feed("MS7CH STEREO")
    assert amp.channel_level("SL") == dbl(-6.0) and amp.channel_level("FL") == 0
    assert amp.zones[MAIN].levels == {
        "5CH STEREO": {"SL": dbl(-6.0), "SW": None},
        "STEREO": {"FL": dbl(-1.5)},
    }
    quiet = in_7ch(echo_sets=False)
    assert quiet.feed("CVSL 44") == [] and quiet.channel_level("SL") == dbl(-6.0)


def test_room_eq_is_kept_per_mode() -> None:
    amp = in_7ch()
    assert amp.feed("PSROOM EQ: ?") == ["PSROOM EQ:AUDYSSEY"]
    assert amp.feed("PSROOM EQ:OFF") == ["PSROOM EQ:OFF"]
    assert amp.feed("PSROOM EQ: ?") == ["PSROOM EQ:OFF"]
    assert amp.feed("PSROOM EQ:LOUD") == []
    amp.feed("MSSTEREO")
    assert amp.feed("PSROOM EQ: ?") == ["PSROOM EQ:AUDYSSEY"]
    assert amp.zones[MAIN].room_eq == {"5CH STEREO": "OFF"}


def test_mode_changes_at_the_amp_are_emitted() -> None:
    amp = in_7ch()
    lines: list[str] = []
    amp.listen(lines.append)
    amp.remote_mode("STEREO")
    assert lines == ["MS5CH STEREO", "MSSTEREO", *STEREO_BURST]
    lines.clear()
    amp.remote_input(MAIN, "dvd")  # the same input: same mode, no event (rule E)
    amp.zones[MAIN].modes["PHONO"] = "7CH STEREO"
    amp.remote_input(MAIN, "phono")
    assert lines[:2] == ["SIDVD", "SIPHONO"] and lines[2] == "MS5CH STEREO"
    lines.clear()
    amp.feed("ZMOFF")
    amp.remote_mode("STEREO")
    assert lines == [] and amp.mode == "7CH STEREO"  # main off: nothing happens
