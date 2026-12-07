"""End to end: the whole service in virtual time, with the fake IR transport and amp, real
`fake_shairport.py` children, the fake MQTT broker and the Homebridge REST API mocked."""

import asyncio
import contextlib
import json
import logging
import sys
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from stereo.amp.button import ir_transport
from stereo.amp.ir_driver import initial_state
from stereo.amp.model import ZoneId
from stereo.app import App, Paths, serve
from stereo.clock import FakeClock
from stereo.config import Config, Secrets, validate_config
from stereo.control.curve import VolumeCurve
from stereo.ha.mqtt import OFFLINE, ONLINE, STATE_TOPIC, STATUS_TOPIC, FakeBroker, FakeMqttClient
from stereo.homebridge import HomebridgeRest
from stereo.ir.codes import CODES, Cmd
from stereo.ir.fake import FakeDenonAmp, FakeIrTransport
from stereo.ir.lirc import LircTransport
from stereo.ir.transport import EsphomeTransport

MAIN, ZONE2 = ZoneId.MAIN, ZoneId.ZONE2
FAKE_SHAIRPORT = Path(__file__).parent / "fake_shairport.py"


def make_config(data: dict[str, Any], tmp: Path) -> Config:
    binary = tmp / "shairport-sync"
    binary.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_SHAIRPORT}" "$@"\n')
    binary.chmod(0o755)
    data["ir"]["transport"] = "fake"
    data["receivers"] = {"binary": str(binary)}
    return validate_config(data, "e2e")


class AppRig:
    def __init__(self, cfg: Config, tmp: Path, broker: FakeBroker, plug: Any = None) -> None:
        self.cfg = cfg
        self.paths = Paths(tmp / "state", tmp / "run")
        self.paths.run_dir.mkdir(parents=True, exist_ok=True)
        self.clock = FakeClock()
        self.broker = broker
        self.plug_calls: list[tuple[str, Any]] = []
        self.rest = HomebridgeRest(
            cfg.homebridge.url, "token", transport=httpx.MockTransport(self._homebridge)
        )
        self.app = App(
            cfg,
            Secrets(),
            self.paths,
            clock=self.clock,
            mqtt=FakeMqttClient(broker),
            plug=plug or self.rest,
        )
        self.task: asyncio.Task[Any] | None = None

    def _homebridge(self, request: httpx.Request) -> httpx.Response:
        self.plug_calls.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={})

    def script(self, key: str, text: str) -> None:
        (self.paths.run_dir / f"{key}.script").write_text(text)

    def touch(self, name: str) -> None:
        (self.paths.run_dir / name).touch()

    def start(self, runner: Callable[[App], Any] = App.run) -> AppRig:
        self.task = asyncio.create_task(runner(self.app))
        return self

    @property
    def amp(self) -> FakeDenonAmp:
        assert self.app.fake_amp is not None
        return self.app.fake_amp

    def retained(self, topic: str) -> str | None:
        return self.broker.retained.get(topic)

    async def until(self, predicate: Callable[[], bool], timeout_s: float = 10.0) -> None:
        """Virtual time moves in small steps while real child processes do their part."""
        async with asyncio.timeout(timeout_s):
            while not predicate():
                if self.task is not None and self.task.done():
                    self.task.result()
                    raise AssertionError("the app stopped")
                await self.clock.advance(0.1)
                await asyncio.sleep(0.002)

    async def stop(self) -> Any:
        self.app.stop()
        assert self.task is not None
        async with asyncio.timeout(10):
            while not self.task.done():
                await self.clock.advance(0.1)
                await asyncio.sleep(0.002)
        await self.rest.aclose()
        return self.task.result()


@pytest.fixture
async def rigs() -> AsyncIterator[list[AppRig]]:
    made: list[AppRig] = []
    yield made
    for rig in made:
        if rig.task is not None and not rig.task.done():
            rig.task.cancel()
            with contextlib.suppress(BaseException):
                await rig.task


def zone_is(rig: AppRig, zone: ZoneId, *, on: bool, input: str, level: int) -> Callable[[], bool]:
    def check() -> bool:
        if rig.app.fake_amp is None:
            return False
        z = rig.amp.zones[zone]
        return (z.on, z.input, z.level) == (on, input, level)

    return check


async def test_end_to_end(option1_data: dict[str, Any], tmp_path: Path, rigs: list[AppRig]) -> None:
    cfg = make_config(option1_data, tmp_path)
    broker = FakeBroker()
    broker.publish("stereo/cmd/record", "ON", retain=True)  # stale: must never fire
    rig = AppRig(cfg, tmp_path / "first", broker)
    rigs.append(rig)
    rig.script(
        "stereo",
        "item abeg\nitem pvol -15.00,0.00,0.00,0.00\nwait go_pause\nitem paus\nhold\n",
    )
    rig.script("outdoor", "item abeg\nhold\n")
    rig.start()

    # Nothing saved anywhere: state unknown, the AirPlay start anchors at -40 dB and steps to
    # the curve level (AirPlay -15 dB = main -37.5 dB, Zone 2 11.5 dB below on its 1 dB grid).
    await rig.until(zone_is(rig, MAIN, on=True, input="cd", level=-75))
    await rig.until(zone_is(rig, ZONE2, on=True, input="cd", level=-98))
    await rig.until(lambda: rig.retained("stereo/main/db") is not None)
    assert rig.retained(STATUS_TOPIC) == ONLINE
    assert rig.retained("homeassistant/switch/stereo/record_player/config") is not None
    assert rig.retained("stereo/amp_connected") == "ON"
    await rig.until(lambda: json.loads(rig.retained("stereo/main/db") or "{}").get("db") == -37.5)
    assert rig.retained("stereo/main/on") == "ON"
    assert rig.retained("stereo/target/stereo/playing") == "ON"
    await rig.until(lambda: rig.retained("stereo/target/outdoor/playing") == "ON")
    await rig.until(lambda: bool(rig.plug_calls))
    plug = cfg.target("outdoor").plug_accessory
    assert rig.plug_calls == [
        (f"/api/accessories/{plug}", {"characteristicType": "On", "value": True})
    ]
    assert rig.retained("stereo/record") == "OFF"

    # Record Player from HA: phono on main, then back to AirPlay (still playing).
    broker.publish("stereo/cmd/record", "ON")
    await rig.until(zone_is(rig, MAIN, on=True, input="phono", level=-75))
    assert rig.retained("stereo/record") == "ON"
    broker.publish("stereo/cmd/record", "OFF")
    await rig.until(zone_is(rig, MAIN, on=True, input="cd", level=-75))

    # Pause: after the 5 min standby delay both zones are repaired and switched off.
    rig.touch("go_pause")
    await rig.until(lambda: rig.retained("stereo/target/stereo/playing") == "OFF")
    await rig.clock.advance(cfg.schedule.standby_delay_s)
    await rig.until(zone_is(rig, MAIN, on=False, input="cd", level=-75), timeout_s=30)
    await rig.until(zone_is(rig, ZONE2, on=False, input="cd", level=-98), timeout_s=30)
    await rig.until(lambda: rig.retained("stereo/main/on") == "OFF")

    await rig.stop()
    assert rig.retained(STATUS_TOPIC) == OFFLINE
    saved = json.loads(rig.paths.state_file.read_text())
    assert saved["amp"]["main"] == {
        "on": False,
        "input": "cd",
        "level": [-75, -75],
        "last_level": -75,
    }
    assert json.loads(broker.retained[STATE_TOPIC])["amp"] == saved["amp"]

    # A rebuilt container (no state.json) seeds from the retained copy and sends nothing.
    second = AppRig(cfg, tmp_path / "second", broker)
    rigs.append(second)
    second.start()
    await second.until(lambda: second.app.fake_amp is not None)
    await second.until(lambda: second.retained(STATUS_TOPIC) == ONLINE)
    await second.clock.advance(5)
    assert second.amp.zones[MAIN].level == -75
    assert second.amp.received == []
    await second.stop()


def serial_is(rig: AppRig, zone: ZoneId, *, input: str, level: int) -> Callable[[], bool]:
    def check() -> bool:
        model = rig.app.fake_serial
        if model is None or not model.on(zone):
            return False
        return (model.zones[zone].input, model.zones[zone].level) == (input, level)

    return check


async def test_end_to_end_over_serial(
    option1_data: dict[str, Any], tmp_path: Path, rigs: list[AppRig]
) -> None:
    option1_data["amp"]["driver"] = "serial"
    option1_data["amp"]["serial"] = {"device": "fake"}
    cfg = make_config(option1_data, tmp_path)
    broker = FakeBroker()
    rig = AppRig(cfg, tmp_path, broker)
    rigs.append(rig)
    rig.script(
        "stereo",
        "item abeg\nitem pvol -15.00,0.00,0.00,0.00\nwait go_louder\n"
        "item pvol -5.00,0.00,0.00,0.00\nwait go_pause\nitem paus\nhold\n",
    )
    rig.start()
    await rig.until(lambda: rig.app.fake_serial is not None)
    model = rig.app.fake_serial
    assert model is not None and rig.app.fake_amp is None
    assert rig.retained("homeassistant/binary_sensor/stereo/amp_connected/config") is not None

    # From standby: PWON, the settle, then input and the exact level in both zones (AirPlay
    # -15 dB = main -37.5 dB, Zone 2 11.5 dB below on its 1 dB grid).
    await rig.until(serial_is(rig, MAIN, input="CD", level=-75))
    await rig.until(serial_is(rig, ZONE2, input="CD", level=-98))
    assert model.received[:2] == ["PW?", "PWON"]
    assert rig.retained("stereo/amp_connected") == "ON"
    await rig.until(lambda: json.loads(rig.retained("stereo/main/db") or "{}").get("db") == -37.5)

    # A volume change: one exact set per zone, paced by min_gap, not stepped.
    mark = len(model.received)
    rig.touch("go_louder")
    await rig.until(serial_is(rig, ZONE2, input="CD", level=-58))
    assert serial_is(rig, MAIN, input="CD", level=-35)()
    assert model.received[mark:] == ["MV625", "Z251"]

    # The record player from HA, then the knob: Volume slider follows; nothing is sent.
    broker.publish("stereo/cmd/record", "ON")
    await rig.until(serial_is(rig, MAIN, input="PHONO", level=-35))
    mark = len(model.received)
    model.knob(MAIN, -90)  # -45 dB
    curve = VolumeCurve.for_zone(cfg.amp.zones[MAIN])
    await rig.until(lambda: rig.retained("stereo/main/pct") == f"{curve.to_pct(-90):.1f}")
    await rig.clock.advance(5)
    assert model.received[mark:] == []
    broker.publish("stereo/cmd/record", "OFF")
    await rig.until(serial_is(rig, MAIN, input="CD", level=-35))

    # Pause: after the standby delay, the resume level, off, then standby.
    rig.touch("go_pause")
    await rig.until(lambda: rig.retained("stereo/target/stereo/playing") == "OFF")
    await rig.clock.advance(cfg.schedule.standby_delay_s)
    await rig.until(lambda: not model.power, timeout_s=30)
    # The amp's auto-standby fires after Z2OFF (the last zone off), so the service
    # does not need to send PWSTANDBY itself.
    assert "ZMOFF" in model.received and "Z2OFF" in model.received
    await rig.until(lambda: rig.retained("stereo/main/on") == "OFF")
    await rig.stop()


async def test_end_to_end_all_denon(
    all_denon_data: dict[str, Any], tmp_path: Path, rigs: list[AppRig]
) -> None:
    all_denon_data["amp"]["serial"] = {"device": "fake"}
    cfg = make_config(all_denon_data, tmp_path)
    broker = FakeBroker()
    rig = AppRig(cfg, tmp_path, broker)
    rigs.append(rig)
    rig.script("stereo", "item abeg\nitem pvol -15.00,0.00,0.00,0.00\nhold\n")
    rig.script("outdoor", "item abeg\nitem pvol -15.00,0.00,0.00,0.00\nhold\n")
    rig.start()
    await rig.until(lambda: rig.app.fake_serial is not None)
    model = rig.app.fake_serial
    assert model is not None

    # Both receivers, each on its X-Fi output.
    confs = {key: (rig.paths.run_dir / f"{key}.conf").read_text() for key in ("stereo", "outdoor")}
    assert 'output_device = "hw:CARD=HD,DEV=1";' in confs["stereo"]
    assert 'output_device = "hw:CARD=HD,DEV=0";' in confs["outdoor"]

    # "Stereo" -> main on DVD in 7CH STEREO (the kitchen on); "Outdoor Speakers" -> Zone 2 on CD.
    main = VolumeCurve.for_zone(cfg.amp.zones[MAIN]).from_airplay(-15.0)
    zone2 = VolumeCurve.for_zone(cfg.amp.zones[ZONE2])
    await rig.until(serial_is(rig, MAIN, input="DVD", level=main))
    await rig.until(serial_is(rig, ZONE2, input="CD", level=zone2.from_airplay(-15.0)))
    await rig.until(lambda: rig.retained("stereo/main/surround") == "5CH STEREO")
    for entity in ("sensor/stereo/main_surround", "number/stereo/outdoor_volume"):
        assert rig.retained(f"homeassistant/{entity}/config") is not None

    # The Kitchen switch: main's mode; the Outdoor volume slider: Zone 2 only.
    broker.publish("stereo/cmd/kitchen", "OFF")
    await rig.until(lambda: rig.retained("stereo/main/surround") == "STEREO")
    broker.publish("stereo/cmd/outdoor_volume", "25")
    await rig.until(serial_is(rig, ZONE2, input="CD", level=zone2.from_pct(25.0)))
    await rig.until(
        lambda: rig.retained("stereo/zone2/pct") == f"{zone2.to_pct(zone2.from_pct(25.0)):.1f}"
    )
    assert serial_is(rig, MAIN, input="DVD", level=main)()
    await rig.stop()


async def test_stop_mid_chunk_saves_a_range_covering_the_chunk(
    option1_data: dict[str, Any], tmp_path: Path, rigs: list[AppRig]
) -> None:
    cfg = make_config(option1_data, tmp_path)
    rig = AppRig(cfg, tmp_path, FakeBroker())
    rigs.append(rig)
    rig.paths.state_dir.mkdir(parents=True)
    zones = {
        "main": {"on": True, "input": "cd", "level": [-75, -75], "last_level": -75},
        "zone2": {"on": True, "input": "cd", "level": [-98, -98], "last_level": -98},
    }
    rig.paths.state_file.write_text(
        json.dumps(
            {
                "version": 1,
                "updated": "2026-11-29T21:03:11Z",
                "amp": zones,
                "targets": {"stereo": {"airplay_db": -15.0}},
                "record_player": {"on": False, "since": None},
                "last_nightly": None,
            }
        )
    )
    rig.script("stereo", "item abeg\nitem pvol -15.00,0.00,0.00,0.00\nhold\n")
    rig.start()
    await rig.until(lambda: rig.retained("stereo/target/stereo/playing") == "ON")
    rig.broker.publish("stereo/cmd/record_volume", "100")  # a long climb on main
    up = CODES[Cmd.MAIN_VOL_UP]
    await rig.until(lambda: any(r.code == up for r in rig.amp.received))

    rig.app.stop()  # in real time only: the rest of the chunk stays on the air
    assert rig.task is not None
    async with asyncio.timeout(10):
        await rig.task
    await rig.rest.aclose()
    lo, hi = json.loads(rig.paths.state_file.read_text())["amp"]["main"]["level"]
    assert hi - lo == cfg.ir.chunk_presses * cfg.amp.zones["main"].step
    assert lo <= rig.amp.zones[MAIN].level <= hi


class BrokenPlug:
    async def switch(self, entity_id: str, on: bool) -> None:
        raise RuntimeError("a bug in the plug code")


async def test_a_crashed_task_stops_the_service_loudly(
    option1_data: dict[str, Any],
    tmp_path: Path,
    rigs: list[AppRig],
    caplog: pytest.LogCaptureFixture,
) -> None:
    cfg = make_config(option1_data, tmp_path)
    rig = AppRig(cfg, tmp_path, FakeBroker(), plug=BrokenPlug())
    rigs.append(rig)
    rig.script("outdoor", "item abeg\nhold\n")
    with caplog.at_level(logging.ERROR, logger="stereo"):
        rig.start(serve)
        async with asyncio.timeout(10):
            while not rig.task.done():  # type: ignore[union-attr]
                await rig.clock.advance(0.1)
                await asyncio.sleep(0.002)
    assert rig.task is not None and rig.task.result() == 1
    crash = next(r for r in caplog.records if r.getMessage() == "task crashed, stopping")
    assert crash.task == "outdoor"  # type: ignore[attr-defined]
    assert crash.exc_info is not None
    await rig.rest.aclose()


def test_paths() -> None:
    root = Path("/repo/software")
    assert Paths.for_mode(True, {}, root) == Paths(root / ".state", root / ".run")
    assert Paths.for_mode(False, {}) == Paths(Path("/var/lib/stereo"), Path("/run/stereo"))
    env = {"STATE_DIRECTORY": "/var/lib/stereo:/other", "RUNTIME_DIRECTORY": "/run/x"}
    assert Paths.for_mode(False, env) == Paths(Path("/var/lib/stereo"), Path("/run/x"))
    assert Paths(Path("/s"), Path("/r")).state_file == Path("/s/state.json")


@pytest.mark.parametrize(
    ("transport", "kind"),
    [("esphome", EsphomeTransport), ("lirc", LircTransport), ("fake", FakeIrTransport)],
)
async def test_transport_chosen_by_config(
    option1_data: dict[str, Any], tmp_path: Path, transport: str, kind: type
) -> None:
    rig = AppRig(make_config(option1_data, tmp_path), tmp_path, FakeBroker())
    cfg = rig.cfg.model_copy(update={"ir": rig.cfg.ir.model_copy(update={"transport": transport})})
    make = ir_transport(cfg, None, FakeClock(), initial_state(cfg.amp))
    assert isinstance(make(lambda up: None), kind)
    await rig.rest.aclose()
