"""The thin ESP32 config agrees with the Python side (esphome/stereo-ir-thin.yaml).

`esphome config` is the real validation (run by hand, it needs the ESPHome toolchain); these
checks catch the two sides drifting apart.
"""

import re
from pathlib import Path

from aioesphomeapi import UserServiceArgType

from stereo.config import SOFTWARE_ROOT, load_config
from stereo.ir.transport import SEND_RAW_ACTION, SEND_RAW_ARGS

FIRMWARE = SOFTWARE_ROOT.parents[1] / "esphome" / "stereo-ir-thin.yaml"
PRONTO_FIXTURE = Path(__file__).parent / "fixtures" / "stereo_ir_pronto.yaml"

ESPHOME_TYPES = {"int[]": UserServiceArgType.INT_ARRAY, "int": UserServiceArgType.INT}


def _text() -> str:
    return FIRMWARE.read_text()


def _action_block() -> str:
    match = re.search(rf"- action: {SEND_RAW_ACTION}\n(.*?)\n\S", _text(), re.DOTALL)
    assert match, f"no {SEND_RAW_ACTION} action"
    return match[1]


def _pronto(text: str) -> list[str]:
    return re.findall(r'data: "([0-9a-f ]+)"', text)


def test_send_raw_action_matches_transport() -> None:
    variables = re.search(r"variables:\n(.*?)\n\s*then:", _action_block(), re.DOTALL)
    assert variables
    declared = dict(re.findall(r"^\s*(\w+): (\S+)$", variables[1], re.MULTILINE))
    assert {name: ESPHOME_TYPES[kind] for name, kind in declared.items()} == SEND_RAW_ARGS


def test_send_raw_answers_after_transmitting() -> None:
    block = _action_block()
    assert block.index("remote_transmitter.transmit_raw:") < block.index("api.respond:")
    transmitter = re.search(r"^remote_transmitter:\n((?:  .*\n)+)", _text(), re.MULTILINE)
    assert transmitter
    assert "non_blocking: false" in transmitter[1]


def test_no_web_server() -> None:
    assert not re.search(r"^web_server:", _text(), re.MULTILINE)


def test_device_name_matches_config() -> None:
    name = re.search(r"^esphome:\n  name: (\S+)", _text(), re.MULTILINE)
    assert name
    cfg = load_config(SOFTWARE_ROOT / "config" / "option1.toml")
    assert name[1] == cfg.ir.expected_name


def test_legacy_captures_kept() -> None:
    assert _pronto(_text()) == _pronto(PRONTO_FIXTURE.read_text())
