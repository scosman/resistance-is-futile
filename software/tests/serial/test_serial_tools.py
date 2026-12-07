"""The `stereo serial` tools on the model amp: in-process (virtual time) and over a pty."""

import asyncio
import errno
import sys
from collections.abc import Awaitable
from pathlib import Path
from typing import Any

import pytest
from serial_rig import MAIN, ZONE2, dbl, serial_config, zones

from stereo.amp.model import LevelRange, ZoneState
from stereo.clock import FakeClock, RealClock
from stereo.config import Config, SerialConfig
from stereo.serial import tools
from stereo.serial.fake import FakeDenon, FakeLink, serve_pty
from stereo.serial.link import DenonLink
from stereo.serial.tools import Bench, PowerTest, ToolError

linux_only = pytest.mark.skipif(sys.platform != "linux", reason="pty: Linux")


class ToolRig:
    def __init__(
        self, cfg: Config | None = None, *, power: bool = True, raw: bool = False, **model: Any
    ) -> None:
        self.cfg = cfg or serial_config()
        self.clock = FakeClock()
        s = self.cfg.amp.serial
        model.setdefault("zones", zones(zone2=(True, "CD", -50.0)))
        self.model = FakeDenon(self.clock, settle_s=s.settle_s, power=power, **model)
        self.link = FakeLink(self.model, self.clock)
        self.out: list[str] = []
        self.bench = Bench(self.link, self.clock, self.out.append, min_gap_ms=s.min_gap_ms, raw=raw)

    async def run[T](self, aw: Awaitable[T]) -> T:
        return await self.clock.run(aw, limit_s=300)

    def sent(self) -> list[str]:
        return [cmd for _, cmd in self.link.sent]

    def sets(self) -> list[str]:
        return [cmd for cmd in self.sent() if not cmd.endswith("?")]

    def lines(self) -> list[str]:
        """Output without the timestamps."""
        return [line.split("  ", 1)[1] for line in self.out]


# --- listen and send -----------------------------------------------------------------------


async def test_listen_prints_lines_and_sends_nothing() -> None:
    rig = ToolRig(raw=True)
    task = asyncio.ensure_future(tools.listen(rig.bench, 10.0))
    await rig.clock.advance(1)
    rig.model.knob(MAIN, dbl(-60))
    rig.model.remote_input(MAIN, "phono")
    await rig.clock.advance(1)
    rig.link.unplug()
    rig.link.replug()
    await rig.clock.advance(9)
    await task
    assert rig.sent() == []
    assert rig.lines() == [
        "link up",
        "listening; sends nothing (10 s)",
        "rx  MV20  [4d 56 32 30]  main -60.0 dB",
        "rx  SIPHONO  [53 49 50 48 4f 4e 4f]  main input phono",
        "link down",
        "link up",
    ]
    assert rig.out[2].startswith("+1.020s  rx")


async def test_open_fails_with_the_link_problem() -> None:
    clock = FakeClock()

    async def refuse(device: str) -> Any:
        raise FileNotFoundError(errno.ENOENT, "No such file or directory", device)

    link = DenonLink("/dev/stereo-serial/denon-serial", clock, reopen_s=2.0, open_port=refuse)
    bench = Bench(link, clock, lambda line: None)
    with pytest.raises(ToolError, match="can't open the serial port: FileNotFoundError"):
        await clock.run(bench.open())
    await link.stop()


async def test_send_prints_the_replies() -> None:
    rig = ToolRig()
    replies = await rig.run(tools.send(rig.bench, rig.cfg, "ZMOFF", 500))
    assert [r.msg for r in replies] == [tools.protocol.parse("ZMOFF")]
    assert rig.lines()[1:] == ["tx  ZMOFF", "rx  ZMOFF  main off"]
    assert not rig.model.zones[MAIN].on


async def test_send_unparsed_lines_and_silence() -> None:
    rig = ToolRig(power=False)
    rig.model.mains_on = False  # no mains: no reply to PW?
    await rig.run(tools.send(rig.bench, rig.cfg, "PW?", 300))
    assert rig.lines()[-1] == "no reply within 300 ms"
    rig.model.mains_on = True
    await rig.run(tools.send(rig.bench, rig.cfg, "PWON", 300))
    assert "rx  PSFRONT A  (not parsed)" in rig.lines()


async def test_send_describes_mode_channel_and_room_eq_lines() -> None:
    """The live kitchen trim (D6) runs on `stereo serial send`."""
    rig = ToolRig()
    await rig.run(tools.send(rig.bench, rig.cfg, "MS7CH STEREO", 500))
    await rig.run(tools.send(rig.bench, rig.cfg, "CVSL 445", 500))
    await rig.run(tools.send(rig.bench, rig.cfg, "CVSW 00", 500))
    await rig.run(tools.send(rig.bench, rig.cfg, "PSROOM EQ:OFF", 500))
    rx = [line for line in rig.lines() if line.startswith("rx")]
    assert rx[:3] == [
        "rx  MSSTEREO  mode STEREO",
        "rx  MS5CH STEREO  mode 5CH STEREO",
        "rx  CVFL 50  channel FL 0.0 dB",
    ]
    assert rx[-3:] == [
        "rx  CVSL 445  channel SL -5.5 dB",
        "rx  CVSW 00  channel SW off",
        "rx  PSROOM EQ:OFF  room eq OFF",
    ]


@pytest.mark.parametrize(
    ("cmd", "error"),
    [
        ("", "empty"),
        ("PW?\rPWON", "CR or LF"),
        ("MV40\n", "CR or LF"),
        ("MV4\x000", "printable ASCII"),
        ("SIDVDé", "printable ASCII"),
        ("MV80", r"main: 0.0 dB is above the cap \(-7.5 dB\)"),
        ("mv80", "above the cap"),
        ("MV 80", "above the cap"),
        (" MV80", "above the cap"),
        ("Z262", r"zone2: -18.0 dB is above the cap \(-19.0 dB\)"),
        ("MV999", "not a level"),
        ("MV99", "not a level"),
    ],
)
async def test_check_command_refusals(cmd: str, error: str) -> None:
    rig = ToolRig()
    with pytest.raises(ToolError, match=error):
        await rig.run(tools.send(rig.bench, rig.cfg, cmd, 100))
    assert rig.sent() == [] and rig.out == []  # refused before the port opens


@pytest.mark.parametrize(
    "cmd",
    ["MV40", "MV725", "Z261", "MVUP", "PW?", "SICD", "Z2CD", "MS7CH STEREO", "CVSL 38", "MS?"],
)
def test_check_command_accepts(cmd: str) -> None:
    tools.check_command(cmd, serial_config().amp)


# --- query ---------------------------------------------------------------------------------


async def test_query_reads_the_state_and_sends_only_queries() -> None:
    rig = ToolRig(zones=zones(main=(True, "CD", -40.0), zone2=(False, "DVD", -50.0)))
    state = await rig.run(tools.query(rig.bench, rig.cfg))
    assert rig.sent() == ["PW?", "ZM?", "MV?", "SI?", "MS?", "Z2?"]
    assert state.zones[MAIN].on and state.zones[MAIN].level.lo == dbl(-40)
    assert rig.lines()[-3:] == [
        "amp: on",
        "main: on, input cd, -40.0 dB, mode STEREO",
        "zone2: off, input dvd, -50.0 dB",
    ]
    assert "tx  PW?" in rig.lines() and "rx  Z2DVD  zone2 input dvd" in rig.lines()


def test_describe_zone_and_fake_show_the_mode() -> None:
    z = ZoneState(True, "dvd", LevelRange.at(dbl(-40.0)), surround="5CH STEREO")
    assert tools.describe_zone(MAIN, z) == "main: on, input dvd, -40.0 dB, mode 5CH STEREO"
    model = FakeDenon(FakeClock(), power=True, zones=zones())
    model.zones[MAIN].modes["DVD"] = "7CH STEREO"
    assert tools.describe_fake(model) == [
        "fake amp: on",
        "fake amp main: on, input DVD, -50.0 dB, mode 5CH STEREO",
        "fake amp zone2: off, input CD, -50.0 dB",
    ]


async def test_query_in_standby() -> None:
    rig = ToolRig(power=False)
    await rig.run(tools.query(rig.bench, rig.cfg))
    assert rig.sent() == ["PW?"]  # amp answers PWSTANDBY
    assert rig.lines()[-3:] == [
        "amp: standby",
        "main: off, input unknown, level unknown",
        "zone2: off, input unknown, level unknown",
    ]


async def test_query_with_no_power() -> None:
    rig = ToolRig(power=False)
    rig.model.mains_on = False
    await rig.run(tools.query(rig.bench, rig.cfg))
    assert rig.lines()[-3:] == [
        "amp: no reply to PW? (no power, or a link problem)",
        "main: unknown, input unknown, level unknown",
        "zone2: unknown, input unknown, level unknown",
    ]


# --- set -----------------------------------------------------------------------------------


async def test_set_confirms_with_latency() -> None:
    rig = ToolRig()
    after = await rig.run(tools.set_level(rig.bench, rig.cfg, MAIN, -40.5))
    assert after == pytest.approx(0.02)
    assert rig.sent() == ["MV395"]
    assert rig.lines()[-1] == "main -40.5 dB (MV395): confirmed in 20 ms"
    assert rig.model.zones[MAIN].level == dbl(-40.5)


@pytest.mark.parametrize(
    ("zone", "db", "error"),
    [
        (MAIN, -7.0, "above the cap"),
        (ZONE2, -18.0, "above the cap"),
        (ZONE2, -40.5, "not a whole dB"),
        (MAIN, -40.25, "not a multiple of 0.5 dB"),
        (ZONE2, -71.0, "outside"),
        (MAIN, float("-inf"), "infinity"),
    ],
)
async def test_set_refusals(zone: Any, db: float, error: str) -> None:
    rig = ToolRig()
    with pytest.raises(ToolError, match=error):
        await rig.run(tools.set_level(rig.bench, rig.cfg, zone, db))
    assert rig.sent() == []


async def test_set_above_minus_30_is_allowed_up_to_the_cap() -> None:
    rig = ToolRig()
    await rig.run(tools.set_level(rig.bench, rig.cfg, MAIN, -7.5))
    assert rig.sent() == ["MV725"]


async def test_set_not_confirmed_reports_the_query() -> None:
    rig = ToolRig(ignore=lambda cmd: cmd == "Z240")
    after = await rig.run(tools.set_level(rig.bench, rig.cfg, ZONE2, -40))
    assert after is None
    assert rig.sent() == ["Z240", "Z2?"]
    assert rig.lines()[-1] == "zone2 -40.0 dB (Z240): not confirmed (queried: zone2 -50.0 dB)"


async def test_set_reports_a_limited_level() -> None:
    rig = ToolRig(limit={MAIN: dbl(-45)})
    await rig.run(tools.set_level(rig.bench, rig.cfg, MAIN, -40))
    assert rig.lines()[-1] == (
        "main -40.0 dB (MV40): confirmed in 20 ms, but the amp reports main -45.0 dB "
        "(its Volume Limit?)"
    )


# --- test-volume ---------------------------------------------------------------------------


async def test_test_volume_jumps_both_zones_then_queries() -> None:
    rig = ToolRig()
    pattern = tools.parse_pattern("-50,-40,-60,-45")
    results = await rig.run(
        tools.test_volume(rig.bench, rig.cfg, [MAIN, ZONE2], pattern, allow_above=False, hold_s=2)
    )
    assert rig.sets() == ["MV30", "MV40", "MV20", "MV35", "Z230", "Z240", "Z220", "Z235"]
    assert rig.sent()[:3] == ["PW?", "ZM?", "Z2?"]
    assert rig.sent()[-6:] == ["PW?", "ZM?", "MV?", "SI?", "MS?", "Z2?"]  # the final query
    assert results == {
        MAIN: [pytest.approx(0.02)] * 4,
        ZONE2: [pytest.approx(0.02)] * 4,
    }
    assert rig.model.zones[MAIN].level == rig.model.zones[ZONE2].level == dbl(-45)
    assert "zone2 -60.0 dB (Z220): confirmed in 20 ms" in rig.lines()
    assert rig.lines()[-2:] == [
        "main: on, input dvd, -45.0 dB, mode STEREO",
        "zone2: on, input cd, -45.0 dB",
    ]


@pytest.mark.parametrize(
    ("zones_", "pattern", "allow_above", "error"),
    [
        ([MAIN], [-50, -25], False, r"main: -25.0 dB is above -30 dB; pass --allow-above"),
        ([MAIN], [-5], True, "above the cap"),
        ([ZONE2], [-45.5], False, "not a whole dB"),
        ([MAIN, ZONE2], [-45.5], False, "zone2: -45.5 dB is not a whole dB"),
        ([MAIN], [], False, "at least one level"),
    ],
)
async def test_test_volume_refusals(
    zones_: list[Any], pattern: list[float], allow_above: bool, error: str
) -> None:
    rig = ToolRig()
    with pytest.raises(ToolError, match=error):
        await rig.run(
            tools.test_volume(
                rig.bench, rig.cfg, zones_, pattern, allow_above=allow_above, hold_s=0
            )
        )
    assert rig.sent() == []


async def test_test_volume_above_minus_30_with_allow_above() -> None:
    rig = ToolRig()
    await rig.run(tools.test_volume(rig.bench, rig.cfg, [MAIN], [-20], allow_above=True, hold_s=0))
    assert "MV60" in rig.sets()


@pytest.mark.parametrize("text", ["", " , ", "-50,loud"])
def test_parse_pattern_refusals(text: str) -> None:
    with pytest.raises(ToolError):
        tools.parse_pattern(text)


async def test_test_volume_needs_the_amp_and_the_zone_on() -> None:
    rig = ToolRig(zones=zones(zone2=(False, "CD", -50.0)))
    with pytest.raises(ToolError, match=r"zone2 is off: switch it on first \(.* Z2ON\)"):
        await rig.run(
            tools.test_volume(rig.bench, rig.cfg, [MAIN, ZONE2], [-50], allow_above=False, hold_s=0)
        )
    assert rig.sets() == []
    standby = ToolRig(power=False)
    with pytest.raises(ToolError, match="standby"):
        await standby.run(
            tools.test_volume(
                standby.bench, standby.cfg, [MAIN], [-50], allow_above=False, hold_s=0
            )
        )
    assert standby.sets() == []


# --- test-power ----------------------------------------------------------------------------


async def test_test_power_measures_the_settle() -> None:
    rig = ToolRig(power=False, zones=zones(main=(True, "CD", -44.0)))
    result = await rig.run(tools.test_power(rig.bench, rig.cfg))
    assert isinstance(result, PowerTest)
    assert result.pwon_s == pytest.approx(0.02)
    settle = rig.cfg.amp.serial.settle_s
    assert result.settle_s is not None and settle <= result.settle_s < settle + 0.35
    sent = rig.sent()
    assert sent[:2] == ["PW?", "PWON"]
    # MV? once (answered quickly during settle), then MV35 (probe: 1 dB below -44.0)
    # repeated until accepted, then PWSTANDBY.
    assert "MV?" in sent and "MV35" in sent and sent[-1] == "PWSTANDBY"
    probe_count = sum(1 for cmd in sent if cmd == "MV35")
    assert probe_count >= 15  # every 250 ms through the settle
    assert not rig.model.power
    assert any("settle: first set accepted 6." in line for line in rig.lines())


async def test_test_power_needs_standby() -> None:
    rig = ToolRig()
    with pytest.raises(ToolError, match="the amp is on"):
        await rig.run(tools.test_power(rig.bench, rig.cfg))
    assert rig.sent() == ["PW?"]


async def test_test_power_without_a_wake() -> None:
    rig = ToolRig(power=False)
    rig.model.mains(False)
    result = await rig.run(tools.test_power(rig.bench, rig.cfg))
    assert result == PowerTest(None, None)
    assert "no PWON line within 10 s" in rig.lines()
    assert rig.sent()[-1] == "PWSTANDBY"


# --- over a pty (Linux) --------------------------------------------------------------------


@linux_only
async def test_probe_power_on_a_pty(tmp_path: Path) -> None:
    s = SerialConfig(device=str(tmp_path / "denon"), reply_timeout_s=0.3)
    pty = await serve_pty(FakeDenon(RealClock(), power=True), tmp_path / "denon")
    try:
        assert await tools.probe_power(s) == "PWON"
        pty.model.power = False
        assert await tools.probe_power(s) == "PWSTANDBY"  # answers PW? in standby
    finally:
        pty.close()
    with pytest.raises(FileNotFoundError):
        await tools.probe_power(s)


@linux_only
async def test_query_over_a_pty(tmp_path: Path) -> None:
    cfg = serial_config(device=str(tmp_path / "denon"))
    pty = await serve_pty(FakeDenon(RealClock(), power=True), tmp_path / "denon")
    clock = RealClock()
    link = DenonLink(str(pty.path), clock, reopen_s=0.05)
    out: list[str] = []
    try:
        state = await tools.query(Bench(link, clock, out.append), cfg)
    finally:
        await link.stop()
        pty.close()
    assert state.zones[MAIN].on and state.zones[MAIN].input == "dvd"
    assert out[-3].endswith("main: on, input dvd, -50.0 dB, mode STEREO")
