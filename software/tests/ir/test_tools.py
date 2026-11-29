"""IR bench tools against the fake transport and amp, in virtual time."""

import copy
import dataclasses
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from stereo.amp.ir_driver import initial_state
from stereo.amp.model import LevelRange, ZoneId, ZoneState
from stereo.clock import FakeClock
from stereo.config import Config, validate_config
from stereo.control.store import SavedState, from_json, to_json
from stereo.ir import tools
from stereo.ir.codec import chunk
from stereo.ir.codes import CODES, INPUTS, Cmd
from stereo.ir.fake import FakeAmpConfig, FakeDenonAmp, FakeIrTransport, FakeZoneState
from stereo.ir.tools import ToolError

MAIN, ZONE2 = ZoneId.MAIN, ZoneId.ZONE2
POWER_ON_PRONTO = (
    "0000 006D 0000 0020 000A 001E 000A 0046 000A 001E 000A 001E 000A 001E 000A 0046 000A "
    "001E 000A 001E 000A 001E 000A 001E 000A 0046 000A 0046 000A 0046 000A 001E 000A 001E "
    "000A 0679 000A 001E 000A 0046 000A 001E 000A 001E 000A 001E 000A 001E 000A 0046 000A "
    "0046 000A 0046 000A 0046 000A 001E 000A 001E 000A 001E 000A 0046 000A 0046 000A 0679"
)


class Bench:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.clock = FakeClock()
        start = {zone: FakeZoneState(level=-100) for zone in ZoneId}
        self.amp = FakeDenonAmp(FakeAmpConfig.from_amp_config(cfg.amp), start)
        self.transport = FakeIrTransport(self.amp, self.clock)
        self.lines: list[str] = []

    async def run(self, coro: Any) -> Any:
        await self.transport.start()
        return await self.clock.run(coro)

    def counts(self) -> list[int]:
        return [len(s.codes) for s in self.transport.sends]

    async def test_volume(self, zone: ZoneId = MAIN, **kwargs: Any) -> int:
        args = {"gap_ms": 300, "pattern": "up", "count": 20} | kwargs
        return await self.run(
            tools.test_volume(
                self.transport, self.clock, self.cfg, zone=zone, out=self.lines.append, **args
            )
        )


def config(data: dict[str, Any], **main: Any) -> Config:
    data = copy.deepcopy(data)
    data["amp"]["zones"]["main"].update(main)
    return validate_config(data, "test")


@pytest.fixture
def bench(option1_data: dict[str, Any]) -> Bench:
    return Bench(config(option1_data))


def test_resolve() -> None:
    assert tools.resolve("main_preset_m40", MAIN) == ("MAIN_PRESET_M40", CODES[Cmd.MAIN_PRESET_M40])
    assert tools.resolve("Phono", ZONE2) == ("zone2 input phono", INPUTS[ZONE2]["phono"])
    with pytest.raises(ToolError, match="unknown command 'nope'"):
        tools.resolve("nope", MAIN)


async def test_send_chunks_at_the_press_gap(bench: Bench) -> None:
    code = CODES[Cmd.MAIN_ON]
    await bench.run(tools.send(bench.transport, bench.cfg.ir, code, 10))
    assert bench.counts() == [4, 4, 2]
    assert bench.transport.sends[0].timings == tuple(chunk(code, 4, 300))
    await bench.run(tools.send(bench.transport, bench.cfg.ir, code, 1, gap_ms=150))
    assert bench.transport.sends[-1].timings == tuple(chunk(code, 1, 150))


@pytest.mark.parametrize(
    ("pattern", "count", "end"),
    [("up", 20, -60), ("down", 10, -90), ("reverse", 20, -70), ("reverse", 6, -78)],
)
async def test_volume_from_the_preset(bench: Bench, pattern: str, count: int, end: int) -> None:
    assert await bench.test_volume(pattern=pattern, count=count) == end
    assert bench.amp.zones[MAIN].level == end
    assert bench.amp.zones[MAIN].on
    assert bench.amp.received[1].code == CODES[Cmd.MAIN_PRESET_M40]
    assert any("expected end level: -30.0 dB" in line for line in bench.lines) == (end == -60)


async def test_volume_from_the_floor(option1_data: dict[str, Any]) -> None:
    bench = Bench(config(option1_data, anchor="floor"))
    assert await bench.test_volume(count=10) == -161 + 10
    assert bench.amp.zones[MAIN].level == -151


async def test_volume_refuses_what_could_pass_the_cap(bench: Bench) -> None:
    # Zone 2 from -40 dB: 20 x 1 dB up is -20 dB, doubled by a held key would pass -19 dB.
    with pytest.raises(ToolError, match="could pass the zone2 cap"):
        await bench.test_volume(ZONE2, count=20)
    assert bench.transport.sends == []
    assert await bench.test_volume(ZONE2, count=10) == -60


async def test_volume_reverse_needs_four(bench: Bench) -> None:
    with pytest.raises(ToolError, match="at least 4"):
        await bench.test_volume(pattern="reverse", count=3)


async def test_settle_table_matches_the_fake_amp(bench: Bench) -> None:
    table = await bench.run(
        tools.test_settle(
            bench.transport,
            bench.clock,
            bench.cfg,
            zone=MAIN,
            presses=20,
            interval_ms=600,
            out=bench.lines.append,
        )
    )
    # The fake amp ignores everything for 7 s after waking: ups at 0.6 .. 6.6 s are lost.
    assert bench.amp.zones[MAIN].level == table[11] == -80 + 9
    assert table[0] == -60 and table[20] == -80
    assert "  -35.5 dB = first 11 ignored = ~6.6 s settle" in bench.lines
    assert not bench.amp.standby


async def test_settle_refusals(option1_data: dict[str, Any], bench: Bench) -> None:
    def settle(b: Bench, **kwargs: Any) -> Any:
        args = {"zone": MAIN, "presses": 20, "interval_ms": 500} | kwargs
        return b.run(tools.test_settle(b.transport, b.clock, b.cfg, out=b.lines.append, **args))

    with pytest.raises(ToolError, match="interval-ms must be at least"):
        await settle(bench, interval_ms=300)
    with pytest.raises(ToolError, match="pass the zone2 cap"):
        await settle(bench, zone=ZONE2, presses=30)
    no_presets = Bench(config(option1_data, anchor="floor", presets_db=[]))
    with pytest.raises(ToolError, match="no -40 dB preset"):
        await settle(no_presets)


def test_decode_text() -> None:
    assert tools.decode_text(POWER_ON_PRONTO) == ["02-225  POWER_ON  at 0.0 ms"]
    timings = chunk(CODES[Cmd.MAIN_ON], 2, 300) + chunk(INPUTS[MAIN]["cd"], 1, 300)
    lines = tools.decode_text(", ".join(map(str, timings)))
    assert [line.split("  ")[1] for line in lines] == ["MAIN_ON", "MAIN_ON", "main input cd"]
    with pytest.raises(ToolError, match="no Denon presses"):
        tools.decode_text("1, -2, 3")
    with pytest.raises(ToolError, match="can't decode"):
        tools.decode_text("0000 006D 0001")


async def test_volume_refuses_a_tiny_gap(bench: Bench) -> None:
    with pytest.raises(ToolError, match="at least 50"):
        await bench.test_volume(gap_ms=10)


def test_zones_touched() -> None:
    assert tools.zones_touched(CODES[Cmd.ZONE2_PRESET_M40]) == (ZONE2,)
    assert tools.zones_touched(INPUTS[MAIN]["phono"]) == (MAIN,)
    assert tools.zones_touched(CODES[Cmd.MAIN_VOL_UP]) == (MAIN,)
    assert tools.zones_touched(CODES[Cmd.POWER_OFF]) == (MAIN, ZONE2)


NOW = datetime(2026, 11, 29, 21, 0, tzinfo=UTC)


def test_mark_unknown_keeps_the_other_zones(bench: Bench, tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    exact = {zone: ZoneState(True, "cd", LevelRange.at(-75)) for zone in ZoneId}
    saved = SavedState(exact, {MAIN: -75, ZONE2: -98}, {"stereo": -15.0}, last_nightly=NOW.date())
    path.write_text(to_json(saved, NOW))
    line = tools.mark_unknown(path, bench.cfg, [MAIN], NOW)
    assert line == f"main marked unknown in {path}: stereo re-anchors before stepping volume"
    after = from_json(path.read_text())
    unknown = initial_state(bench.cfg.amp).zones[MAIN]
    assert after == dataclasses.replace(saved, zones={MAIN: unknown, ZONE2: exact[ZONE2]})
    assert unknown.on is None and unknown.input is None and not unknown.level.exact


def test_mark_unknown_without_a_state_file_writes_an_unknown_one(
    bench: Bench, tmp_path: Path
) -> None:
    path = tmp_path / "new" / "state.json"
    tools.mark_unknown(path, bench.cfg, [ZONE2], NOW)
    assert from_json(path.read_text()).zones == initial_state(bench.cfg.amp).zones


def test_mark_unknown_leaves_a_corrupt_file(bench: Bench, tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    path.write_text("{")
    assert "corrupt" in tools.mark_unknown(path, bench.cfg, [MAIN], NOW)
    assert path.read_text() == "{"
    (tmp_path / "ro").mkdir(mode=0o500)
    if os.geteuid() != 0:  # root ignores the permission
        assert "can't update" in tools.mark_unknown(
            tmp_path / "ro" / "s.json", bench.cfg, [MAIN], NOW
        )
