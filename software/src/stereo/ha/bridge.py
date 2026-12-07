"""`HaBridge`: the Home Assistant entities over MQTT discovery (controller.md, HA entities).

One device "Stereo", available while `stereo/status` is `online`. State topics are published
retained, only when they change and all of them after every (re)connect. Commands go to the
Controller; a retained command (replayed by the broker on subscribe) is never acted on, so a
stale command can't fire at startup.
"""

import json
import logging
import math
from collections.abc import Callable
from typing import Any

from stereo.amp.model import ZoneId, ZoneState, level_to_db
from stereo.config import Config
from stereo.control.controller import ControllerStatus
from stereo.events import HaCommand
from stereo.ha.mqtt import OFFLINE, ONLINE, STATUS_TOPIC, MqttClient, MqttMessage

log = logging.getLogger("stereo.ha")

CMD_FIX = "stereo/cmd/fix"
CMD_RECORD = "stereo/cmd/record"
CMD_RECORD_VOLUME = "stereo/cmd/record_volume"
CMD_KITCHEN = "stereo/cmd/kitchen"
CMD_OUTDOOR_VOLUME = "stereo/cmd/outdoor_volume"
RECORD_TOPIC = "stereo/record"
KITCHEN_TOPIC = "stereo/kitchen"
RECORD_VOLUME_TOPIC = "stereo/main/pct"
OUTDOOR_VOLUME_TOPIC = "stereo/zone2/pct"
MAIN_SURROUND_TOPIC = "stereo/main/surround"
AMP_CONNECTED_TOPIC = "stereo/amp_connected"
OLD_IR_CONNECTED_TOPIC = "stereo/ir_connected"
"""The "IR connected" entity's state topic before the serial driver."""
ON, OFF = "ON", "OFF"
UNKNOWN = "None"
"""What HA's MQTT sensors and binary sensors read as "unknown"."""

ZONE_NAMES = {ZoneId.MAIN: "Main", ZoneId.ZONE2: "Zone 2"}
MODELS = {"ir": "AVR-888 over IR", "serial": "AVR-888 over serial"}


def device(cfg: Config) -> dict[str, Any]:
    return {"identifiers": ["stereo"], "name": "Stereo", "model": MODELS[cfg.amp.driver]}


def old_ir_connected_config(cfg: Config) -> str:
    return f"{cfg.ha.discovery_prefix}/binary_sensor/stereo/ir_connected/config"


def zone_db_topic(zone: ZoneId) -> str:
    return f"stereo/{zone}/db"


def zone_on_topic(zone: ZoneId) -> str:
    return f"stereo/{zone}/on"


def zone_input_topic(zone: ZoneId) -> str:
    return f"stereo/{zone}/input"


def playing_topic(key: str) -> str:
    return f"stereo/target/{key}/playing"


def _slider(name: str, command_topic: str, state_topic: str) -> dict[str, Any]:
    """A volume slider: 0..100 % on its zone's curve."""
    return {
        "name": name,
        "command_topic": command_topic,
        "state_topic": state_topic,
        "min": 0,
        "max": 100,
        "step": 1,
        "mode": "slider",
        "unit_of_measurement": "%",
    }


def discovery(cfg: Config) -> dict[str, dict[str, Any]]:
    """Config topic → discovery payload, for every entity."""
    entities: list[tuple[str, str, dict[str, Any]]] = [
        (
            "button",
            "fix_volume",
            {"name": "Fix stereo volume", "command_topic": CMD_FIX, "payload_press": "PRESS"},
        ),
        (
            "switch",
            "record_player",
            {
                "name": "Record Player",
                "command_topic": CMD_RECORD,
                "state_topic": RECORD_TOPIC,
                "payload_on": ON,
                "payload_off": OFF,
            },
        ),
        (
            "switch",
            "kitchen_speakers",
            {
                "name": "Kitchen Speakers",
                "command_topic": CMD_KITCHEN,
                "state_topic": KITCHEN_TOPIC,
                "payload_on": ON,
                "payload_off": OFF,
            },
        ),
        ("number", "record_volume", _slider("Volume", CMD_RECORD_VOLUME, RECORD_VOLUME_TOPIC)),
    ]
    if cfg.zone2_volume_slider:
        entities.append(
            (
                "number",
                "outdoor_volume",
                _slider("Outdoor volume", CMD_OUTDOOR_VOLUME, OUTDOOR_VOLUME_TOPIC),
            )
        )
    for zone in ZoneId:
        name = ZONE_NAMES[zone]
        entities += [
            (
                "sensor",
                f"{zone}_volume",
                {
                    "name": f"{name} volume",
                    "state_topic": zone_db_topic(zone),
                    "value_template": "{{ value_json.db }}",
                    "json_attributes_topic": zone_db_topic(zone),
                    "unit_of_measurement": "dB",
                },
            ),
            (
                "binary_sensor",
                f"{zone}_power",
                {
                    "name": f"{name} power",
                    "state_topic": zone_on_topic(zone),
                    "device_class": "power",
                    "payload_on": ON,
                    "payload_off": OFF,
                },
            ),
            (
                "sensor",
                f"{zone}_input",
                {"name": f"{name} input", "state_topic": zone_input_topic(zone)},
            ),
        ]
    entities.append(
        (
            "sensor",
            "main_surround",
            {"name": "Main surround mode", "state_topic": MAIN_SURROUND_TOPIC},
        )
    )
    for t in cfg.targets:
        entities.append(
            (
                "binary_sensor",
                f"{t.key}_playing",
                {
                    "name": f"{t.name} playing",
                    "state_topic": playing_topic(t.key),
                    "payload_on": ON,
                    "payload_off": OFF,
                },
            )
        )
    entities.append(
        (
            "binary_sensor",
            "amp_connected",
            {
                "name": "Amp connected",
                "state_topic": AMP_CONNECTED_TOPIC,
                "device_class": "connectivity",
                "entity_category": "diagnostic",
                "payload_on": ON,
                "payload_off": OFF,
            },
        )
    )
    prefix = cfg.ha.discovery_prefix
    return {
        f"{prefix}/{component}/stereo/{object_id}/config": {
            **payload,
            "unique_id": f"stereo_{object_id}",
            "availability_topic": STATUS_TOPIC,
            "payload_available": ONLINE,
            "payload_not_available": OFFLINE,
            "device": device(cfg),
        }
        for component, object_id, payload in entities
    }


def state_payloads(
    cfg: Config, status: ControllerStatus | None, amp_connected: bool
) -> dict[str, str]:
    """State topic → payload. Nothing but the amp link before the Controller's first status."""
    states = {AMP_CONNECTED_TOPIC: _on_off(amp_connected)}
    if status is None:
        return states
    states[RECORD_TOPIC] = _on_off(status.record_on)
    states[KITCHEN_TOPIC] = _on_off(status.kitchen_on)
    states[RECORD_VOLUME_TOPIC] = f"{status.volume_pct:.1f}"
    if cfg.zone2_volume_slider:
        states[OUTDOOR_VOLUME_TOPIC] = f"{status.zone2_volume_pct:.1f}"
    states[MAIN_SURROUND_TOPIC] = status.amp.zones[ZoneId.MAIN].surround or UNKNOWN
    for zone, z in status.amp.zones.items():
        states[zone_db_topic(zone)] = _level_json(z)
        states[zone_on_topic(zone)] = UNKNOWN if z.on is None else _on_off(z.on)
        states[zone_input_topic(zone)] = z.input or UNKNOWN
    for t in cfg.targets:
        states[playing_topic(t.key)] = _on_off(status.playing.get(t.key, False))
    return states


def _on_off(value: bool) -> str:
    return ON if value else OFF


def _level_json(z: ZoneState) -> str:
    """`db` only when the level is exact: a range is shown as unknown, not as a guess."""
    lo, hi = level_to_db(z.level.lo), level_to_db(z.level.hi)
    exact = z.level.exact
    return json.dumps(
        {"db": lo if exact else None, "exact": exact, "lo_db": lo, "hi_db": hi}, ensure_ascii=False
    )


def parse_command(message: MqttMessage) -> HaCommand | None:
    """The command a message carries, or None (logged) if it is malformed."""
    payload = message.payload.strip()
    match message.topic:
        case "stereo/cmd/fix":
            return HaCommand("fix_volume")
        case "stereo/cmd/record":
            if payload.upper() in (ON, OFF):
                return HaCommand("record_player", on=payload.upper() == ON)
        case "stereo/cmd/kitchen":
            if payload.upper() in (ON, OFF):
                return HaCommand("kitchen_speakers", on=payload.upper() == ON)
        case "stereo/cmd/record_volume":
            pct = _pct(payload)
            if pct is not None:
                return HaCommand("volume", pct=pct)
        case "stereo/cmd/outdoor_volume":
            pct = _pct(payload)
            if pct is not None:
                return HaCommand("zone2_volume", pct=pct)
    log.warning("bad HA command dropped", extra={"topic": message.topic, "payload": payload[:40]})
    return None


def _pct(payload: str) -> float | None:
    """A slider value, 0..100; None if it isn't one."""
    try:
        pct = float(payload)
    except ValueError:
        return None
    return pct if math.isfinite(pct) and 0 <= pct <= 100 else None


class HaBridge:
    def __init__(self, cfg: Config, mqtt: MqttClient) -> None:
        self._cfg = cfg
        self._mqtt = mqtt
        self._post: Callable[[HaCommand], None] | None = None
        self._status: ControllerStatus | None = None
        self._amp_connected = False
        self._published: dict[str, str] = {}
        """State payloads published on the current connection."""

    def start(self) -> None:
        topics = [CMD_FIX, CMD_RECORD, CMD_KITCHEN, CMD_RECORD_VOLUME]
        if self._cfg.zone2_volume_slider:
            topics.append(CMD_OUTDOOR_VOLUME)
        for topic in topics:
            self._mqtt.subscribe(topic, self._on_command)
        self._mqtt.add_on_connect(self._on_connect)

    def attach(self, post: Callable[[HaCommand], None]) -> None:
        """Commands go to `post` from now on (the Controller exists once state is loaded)."""
        self._post = post

    def on_status(self, status: ControllerStatus) -> None:
        self._status = status
        self._publish_state()

    def on_amp_connection(self, connected: bool) -> None:
        """The active driver's link: the IR transmitter, or the serial amp."""
        self._amp_connected = connected
        self._publish_state()

    def _on_connect(self) -> None:
        self._published.clear()
        # "IR connected" became "Amp connected": empty retained payloads make HA drop the old
        # entity and the broker forget its state. On every connect rather than once at
        # start(): nothing can be published before the first connect.
        for topic in (old_ir_connected_config(self._cfg), OLD_IR_CONNECTED_TOPIC):
            self._mqtt.publish(topic, "", retain=True)
        for topic, payload in discovery(self._cfg).items():
            self._mqtt.publish(topic, json.dumps(payload, ensure_ascii=False), retain=True)
        self._publish_state()

    def _publish_state(self) -> None:
        if not self._mqtt.connected:
            return  # everything is published on the next connect
        for topic, payload in state_payloads(self._cfg, self._status, self._amp_connected).items():
            if self._published.get(topic) != payload:
                self._mqtt.publish(topic, payload, retain=True)
                self._published[topic] = payload

    def _on_command(self, message: MqttMessage) -> None:
        if message.retain:
            log.info("retained HA command ignored", extra={"topic": message.topic})
            return
        cmd = parse_command(message)
        if cmd is None:
            return
        if self._post is None:
            log.info("HA command before startup dropped", extra={"topic": message.topic})
            return
        self._post(cmd)
