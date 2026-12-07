import json
import logging
import os
from pathlib import Path
from typing import Any

import pytest

from stereo.amp.model import AmpState, LevelRange, ZoneId, ZoneState
from stereo.config import Config, validate_config
from stereo.control.controller import ControllerStatus
from stereo.events import HaCommand
from stereo.ha.bridge import HaBridge, discovery, state_payloads
from stereo.ha.mqtt import FakeBroker, FakeMqttClient

GOLDEN = Path(__file__).parent / "golden"
MAIN, ZONE2 = ZoneId.MAIN, ZoneId.ZONE2


@pytest.fixture
def cfg(option1_data: dict[str, Any]) -> Config:
    return validate_config(option1_data, "option1")


@pytest.fixture
def all_denon(all_denon_data: dict[str, Any]) -> Config:
    return validate_config(all_denon_data, "all_denon")


def status(
    main: ZoneState | None = None, *, record_on: bool = False, playing: bool = False
) -> ControllerStatus:
    return ControllerStatus(
        amp=AmpState(
            {
                MAIN: main or ZoneState(True, "cd", LevelRange.at(-75)),
                ZONE2: ZoneState(None, None, LevelRange(-140, 36)),
            }
        ),
        record_on=record_on,
        kitchen_on=True,
        volume_pct=50.0,
        zone2_volume_pct=25.0,
        playing={"stereo": playing, "outdoor": False},
    )


@pytest.mark.parametrize("name", ["option1", "all_denon"])
def test_discovery_golden(name: str, request: pytest.FixtureRequest) -> None:
    cfg = request.getfixturevalue({"option1": "cfg", "all_denon": "all_denon"}[name])
    text = json.dumps(discovery(cfg), indent=1, sort_keys=True) + "\n"
    path = GOLDEN / f"discovery_{name}.json"
    if os.environ.get("UPDATE_GOLDEN"):
        path.write_text(text)
    assert text == path.read_text(), "discovery differs (UPDATE_GOLDEN=1 rewrites it)"


def test_state_payloads(cfg: Config) -> None:
    assert state_payloads(cfg, None, amp_connected=False) == {"stereo/amp_connected": "OFF"}
    states = state_payloads(cfg, status(record_on=True, playing=True), amp_connected=True)
    assert states == {
        "stereo/amp_connected": "ON",
        "stereo/record": "ON",
        "stereo/kitchen": "ON",
        "stereo/main/pct": "50.0",
        "stereo/main/surround": "None",
        "stereo/main/db": '{"db": -37.5, "exact": true, "lo_db": -37.5, "hi_db": -37.5}',
        "stereo/main/on": "ON",
        "stereo/main/input": "cd",
        "stereo/zone2/db": '{"db": null, "exact": false, "lo_db": -70.0, "hi_db": 18.0}',
        "stereo/zone2/on": "None",
        "stereo/zone2/input": "None",
        "stereo/target/stereo/playing": "ON",
        "stereo/target/outdoor/playing": "OFF",
    }


def test_main_surround_mode_state(cfg: Config) -> None:
    main = ZoneState(True, "dvd", LevelRange.at(-75), surround="5CH STEREO")
    assert state_payloads(cfg, status(main), amp_connected=True)["stereo/main/surround"] == (
        "5CH STEREO"
    )
    config = discovery(cfg)["homeassistant/sensor/stereo/main_surround/config"]
    assert (config["name"], config["state_topic"]) == ("Main surround mode", "stereo/main/surround")


def test_outdoor_volume_slider_only_when_zone2_has_its_own_target(
    cfg: Config, all_denon: Config
) -> None:
    topic = "homeassistant/number/stereo/outdoor_volume/config"
    assert topic not in discovery(cfg)
    assert "stereo/zone2/pct" not in state_payloads(cfg, status(), amp_connected=True)
    slider = discovery(all_denon)[topic]
    indoor = discovery(all_denon)["homeassistant/number/stereo/record_volume/config"]
    assert slider["name"] == "Outdoor volume"
    assert slider["command_topic"] == "stereo/cmd/outdoor_volume"
    assert slider["state_topic"] == "stereo/zone2/pct"
    differs = {"name", "command_topic", "state_topic", "unique_id"}
    assert {k: v for k, v in slider.items() if k not in differs} == {
        k: v for k, v in indoor.items() if k not in differs
    }
    states = state_payloads(all_denon, status(), amp_connected=True)
    assert states["stereo/zone2/pct"] == "25.0"


class Rig:
    def __init__(self, cfg: Config) -> None:
        self.broker = FakeBroker()
        self.client = FakeMqttClient(self.broker)
        self.bridge = HaBridge(cfg, self.client)
        self.posted: list[HaCommand] = []
        self.bridge.start()

    def attach(self) -> Rig:
        self.bridge.attach(self.posted.append)
        return self

    def publishes(self) -> list[str]:
        return [m.topic for m in self.broker.log]


def test_publishes_discovery_and_state_on_connect_and_only_changes_after(cfg: Config) -> None:
    rig = Rig(cfg)
    rig.bridge.on_status(status())  # while down: kept for the connect
    assert rig.broker.log == []
    rig.client.set_connected(True)
    configs = [m for m in rig.broker.log if m.topic in discovery(cfg)]
    assert len(configs) == len(discovery(cfg)) and all(m.retain for m in configs)
    assert rig.broker.retained["stereo/main/on"] == "ON"
    assert rig.broker.retained["stereo/amp_connected"] == "OFF"

    before = len(rig.broker.log)
    rig.bridge.on_status(status())
    assert len(rig.broker.log) == before
    rig.bridge.on_status(status(ZoneState(False, "cd", LevelRange.at(-75))))
    rig.bridge.on_amp_connection(True)
    assert rig.publishes()[before:] == ["stereo/main/on", "stereo/amp_connected"]

    rig.client.set_connected(False)
    rig.client.set_connected(True)
    assert rig.broker.published("stereo/main/db")[-1].startswith('{"db": -37.5')
    assert len(rig.broker.published("stereo/main/db")) == 2  # republished on reconnect


def test_the_old_ir_connected_entity_is_removed_on_every_connect(cfg: Config) -> None:
    rig = Rig(cfg)
    old_config = "homeassistant/binary_sensor/stereo/ir_connected/config"
    rig.broker.publish(old_config, "{}", retain=True)
    rig.broker.publish("stereo/ir_connected", "ON", retain=True)
    for _ in range(2):
        rig.client.set_connected(True)
        assert old_config not in rig.broker.retained
        assert "stereo/ir_connected" not in rig.broker.retained
        rig.client.set_connected(False)
    assert rig.broker.published(old_config) == ["{}", "", ""]


@pytest.mark.parametrize(
    ("driver", "model"), [("ir", "AVR-888 over IR"), ("serial", "AVR-888 over serial")]
)
def test_device_model_names_the_driver(
    option1_data: dict[str, Any], driver: str, model: str
) -> None:
    option1_data["amp"]["driver"] = driver
    payloads = discovery(validate_config(option1_data, "test")).values()
    assert {p["device"]["model"] for p in payloads} == {model}


def test_commands_go_to_the_controller(cfg: Config) -> None:
    rig = Rig(cfg).attach()
    rig.client.set_connected(True)
    rig.broker.publish("stereo/cmd/fix", "PRESS")
    rig.broker.publish("stereo/cmd/record", "ON")
    rig.broker.publish("stereo/cmd/record", "off")
    rig.broker.publish("stereo/cmd/record_volume", "42.5")
    rig.broker.publish("stereo/cmd/kitchen", "OFF")
    rig.broker.publish("stereo/cmd/kitchen", "on")
    assert rig.posted == [
        HaCommand("fix_volume"),
        HaCommand("record_player", on=True),
        HaCommand("record_player", on=False),
        HaCommand("volume", pct=42.5),
        HaCommand("kitchen_speakers", on=False),
        HaCommand("kitchen_speakers", on=True),
    ]


def test_outdoor_volume_command_goes_to_the_controller(all_denon: Config) -> None:
    rig = Rig(all_denon).attach()
    rig.client.set_connected(True)
    rig.broker.publish("stereo/cmd/outdoor_volume", "42.5")
    rig.broker.publish("stereo/cmd/outdoor_volume", "0")
    rig.broker.publish("stereo/cmd/outdoor_volume", "100")
    assert rig.posted == [
        HaCommand("zone2_volume", pct=42.5),
        HaCommand("zone2_volume", pct=0.0),
        HaCommand("zone2_volume", pct=100.0),
    ]


def test_outdoor_volume_command_not_subscribed_without_the_slider(cfg: Config) -> None:
    rig = Rig(cfg).attach()
    rig.client.set_connected(True)
    rig.broker.publish("stereo/cmd/outdoor_volume", "42.5")
    assert rig.posted == []


@pytest.mark.parametrize(
    ("topic", "payload"),
    [
        ("stereo/cmd/record", "maybe"),
        ("stereo/cmd/kitchen", "1"),
        ("stereo/cmd/record_volume", "abc"),
        ("stereo/cmd/record_volume", "nan"),
        ("stereo/cmd/record_volume", "150"),
        ("stereo/cmd/record_volume", "-1"),
        ("stereo/cmd/record_volume", ""),
        ("stereo/cmd/outdoor_volume", "abc"),
        ("stereo/cmd/outdoor_volume", "inf"),
        ("stereo/cmd/outdoor_volume", "100.5"),
        ("stereo/cmd/outdoor_volume", "-1"),
        ("stereo/cmd/outdoor_volume", ""),
    ],
)
def test_bad_commands_are_dropped(
    all_denon: Config, topic: str, payload: str, caplog: pytest.LogCaptureFixture
) -> None:
    rig = Rig(all_denon).attach()
    rig.client.set_connected(True)
    with caplog.at_level(logging.WARNING):
        rig.broker.publish(topic, payload)
    assert rig.posted == []
    assert "bad HA command dropped" in caplog.text


def test_retained_commands_never_replay(cfg: Config) -> None:
    rig = Rig(cfg).attach()
    rig.broker.publish("stereo/cmd/record", "ON", retain=True)
    rig.broker.publish("stereo/cmd/fix", "PRESS", retain=True)
    rig.client.set_connected(True)
    assert rig.posted == []


def test_commands_before_attach_are_dropped(cfg: Config) -> None:
    rig = Rig(cfg)
    rig.client.set_connected(True)
    rig.broker.publish("stereo/cmd/fix", "PRESS")
    rig.attach()
    assert rig.posted == []
