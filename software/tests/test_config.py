import typing
from collections.abc import Callable
from datetime import time
from pathlib import Path
from typing import Any

import pytest
from irtx.backends.lirc import LircSettings
from irtx.model import Emitters

from stereo.amp.model import ZoneId
from stereo.config import (
    SOFTWARE_ROOT,
    ConfigError,
    Secrets,
    SurroundModeConfig,
    driver_inputs,
    load_config,
    load_environment,
    parse_env_file,
    read_config_data,
    resolve_config_path,
    validate_config,
)
from stereo.serial.protocol import ROOM_EQ

CONFIG_DIR = SOFTWARE_ROOT / "config"

type Data = dict[str, Any]


def _rejects(data: Data, *fragments: str) -> str:
    with pytest.raises(ConfigError) as exc:
        validate_config(data, source="test.toml")
    message = str(exc.value)
    for fragment in fragments:
        assert fragment in message
    return message


def _stereo(data: Data) -> Data:
    return data["targets"][0]


def _nics(data: Data) -> Data:
    data["network"] = {"layout": "nics"}
    for i, t in enumerate(data["targets"]):
        t |= {"address": f"192.168.1.{61 + i}", "interface": f"eth{i}", "port": 7000}
    return data


# --- shipped files ---------------------------------------------------------------------------


def test_all_denon_loads() -> None:
    config = load_config(CONFIG_DIR / "all_denon.toml")
    assert config.amp.driver == "serial"
    assert [t.key for t in config.targets] == ["stereo", "outdoor"]
    main, zone2 = config.amp.zones[ZoneId.MAIN], config.amp.zones[ZoneId.ZONE2]
    assert (main.airplay_input, main.cap_db) == ("dvd", -7.5)  # from common.toml
    assert (zone2.airplay_input, zone2.cap_db, zone2.min_db) == ("cd", -9.0, -47.0)
    stereo, outdoor = config.target("stereo"), config.target("outdoor")
    assert config.zone_owner(ZoneId.MAIN) == stereo and config.zone_owner(ZoneId.ZONE2) == outdoor
    assert (stereo.kind, stereo.output, stereo.port) == ("denon", "hw:CARD=HD,DEV=1", 7000)
    assert (outdoor.kind, outdoor.output, outdoor.port) == ("denon", "hw:CARD=HD,DEV=0", 7002)
    assert outdoor.device_id == "0x02A1B2C3D4E2"
    assert config.record_player.zones == (ZoneId.MAIN,)
    surround = config.amp.surround
    assert surround is not None
    assert (surround.kitchen_on, surround.kitchen_off) == ("7CH STEREO", "STEREO")
    kitchen_on, kitchen_off = surround.modes["7CH STEREO"], surround.modes["STEREO"]
    assert kitchen_on.levels == {"FL": 0, "FR": 0, "SL": -12, "SR": -12}
    assert kitchen_on.room_eq == "OFF"
    assert (kitchen_off.levels, kitchen_off.room_eq) == ({"FL": 0, "FR": 0}, None)


def test_zone2_volume_slider_needs_zone2s_own_target(
    option1_data: Data, per_zone_data: Data
) -> None:
    assert load_config(CONFIG_DIR / "all_denon.toml").zone2_volume_slider
    assert not validate_config(option1_data, "t").zone2_volume_slider  # Zone 2 follows main
    per_zone_data["targets"] = per_zone_data["targets"][:1]  # nothing drives Zone 2
    assert not validate_config(per_zone_data, "t").zone2_volume_slider


def test_surround_is_optional(option1_data: Data) -> None:
    assert validate_config(option1_data, "t").amp.surround is None


def test_surround_mode_settings_are_optional(all_denon_data: Data) -> None:
    all_denon_data["amp"]["surround"] = {"kitchen_on": "7CH STEREO", "kitchen_off": "DIRECT"}
    surround = validate_config(all_denon_data, "t").amp.surround
    assert surround is not None and surround.modes == {}


def test_zone_levels_in_half_db(option1_data: Data) -> None:
    zones = validate_config(option1_data, "t").amp.zones
    main = zones[ZoneId.MAIN]
    assert (main.min_level, main.cap_level, main.floor_level) == (-135, -15, -161)
    assert main.preset_levels == (-40, -80)
    assert zones[ZoneId.ZONE2].cap_level == -38


def test_lookups(per_zone_data: Data) -> None:
    per_zone_data["targets"] = per_zone_data["targets"][1:]
    config = validate_config(per_zone_data, "test.toml")
    assert config.zone_owner(ZoneId.MAIN) is None
    with pytest.raises(KeyError):
        config.target("stereo")


def test_nightly_reset_empty_disables(option1_data: Data) -> None:
    option1_data["schedule"]["nightly_reset"] = ""
    assert validate_config(option1_data, "t").schedule.nightly_reset is None


def test_nightly_reset_accepts_toml_local_time(tmp_path: Path) -> None:
    path = tmp_path / "t.toml"
    path.write_text(
        f'include = "{CONFIG_DIR / "all_denon.toml"}"\n[schedule]\nnightly_reset = 03:30:00\n'
    )
    assert load_config(path).schedule.nightly_reset == time(3, 30)


def test_layout_nics_allows_shared_ports(per_zone_data: Data) -> None:
    config = validate_config(_nics(per_zone_data), "t")
    assert {t.port for t in config.targets} == {7000}
    assert [t.interface for t in config.targets] == ["eth0", "eth1"]


def test_audio_path_b_output_allowed_on_denon(option1_data: Data) -> None:
    _stereo(option1_data)["output"] = "stereo_both"
    assert validate_config(option1_data, "t").target("stereo").output == "stereo_both"


def test_lirc_defaults_match_irtx(option1_data: Data) -> None:
    lirc = validate_config(option1_data, "t").ir.lirc
    # Limits are irtx's defaults; emitter 1 (the front-window LED) is the live-stage choice.
    assert lirc.settings() == LircSettings(emitters=Emitters.ONE)


def test_lirc_settings(option1_data: Data) -> None:
    option1_data["ir"] |= {"transport": "lirc"}
    option1_data["ir"]["lirc"] = {
        "device": "/dev/lirc1",
        "emitters": 2,
        "max_timings": 301,
        "max_send_duration_us": 0,
        "max_space_us": 30_000,
    }
    settings = validate_config(option1_data, "t").ir.lirc.settings()
    assert settings == LircSettings(
        device="/dev/lirc1",
        emitters=Emitters.TWO,
        max_timings=301,
        max_send_duration_us=None,
        max_space_us=30_000,
    )


def test_lirc_table_optional(option1_data: Data) -> None:
    del option1_data["ir"]["lirc"]
    assert validate_config(option1_data, "t").ir.lirc.emitters == "both"


def _serial(data: Data) -> Data:
    data["amp"]["driver"] = "serial"
    return data


def test_serial_section_defaults(option1_data: Data) -> None:
    serial = validate_config(option1_data, "t").amp.serial
    assert serial.model_dump() == {
        "device": "/dev/stereo-serial/denon-serial",
        "settle_s": 6.5,
        "reply_timeout_s": 1.0,
        "min_gap_ms": 50,
        "retries": 2,
        "keepalive_s": 30.0,
        "reopen_s": 2.0,
        "z2_collect_ms": 300,
        "mode_timeout_s": 3.0,
        "cv_collect_ms": 300,
    }


def test_serial_driver_without_ir_section(option1_data: Data) -> None:
    _serial(option1_data).pop("ir")
    option1_data["amp"]["serial"] = {"device": "fake", "settle_s": 3.0}
    cfg = validate_config(option1_data, "t")
    assert cfg.ir is None
    assert cfg.amp.driver == "serial"
    assert (cfg.amp.serial.device, cfg.amp.serial.settle_s) == ("fake", 3.0)


def test_driver_inputs(option1_data: Data) -> None:
    ir = validate_config(option1_data, "t").amp
    serial = validate_config(_serial(option1_data), "t").amp
    assert {"hdp", "sat", "tape"} <= driver_inputs(ir, ZoneId.MAIN)
    assert not {"hdp", "sat", "tape"} & driver_inputs(serial, ZoneId.MAIN)
    assert {"cd", "dvd", "phono"} <= driver_inputs(serial, ZoneId.ZONE2)


@pytest.mark.parametrize("name", ["all_denon.toml"])
def test_shipped_configs_validate_under_serial(name: str) -> None:
    data = _serial(read_config_data(CONFIG_DIR / name))
    assert validate_config(data, name).amp.driver == "serial"


def test_shipped_default_driver_is_serial() -> None:
    for name in ("all_denon.toml",):
        assert load_config(CONFIG_DIR / name).amp.driver == "serial"


# --- include and file errors -----------------------------------------------------------------


def test_include_merges_nested_tables_and_replaces_arrays(tmp_path: Path) -> None:
    (tmp_path / "base.toml").write_text(
        'top = 1\nlist = [1, 2]\n[a.b]\nx = 1\ny = 2\n[[items]]\nname = "base"\n'
    )
    (tmp_path / "mid.toml").write_text('include = "base.toml"\n[a.b]\ny = 3\n')
    (tmp_path / "top.toml").write_text(
        'include = "mid.toml"\nlist = [9]\n[[items]]\nname = "top"\n'
    )
    assert read_config_data(tmp_path / "top.toml") == {
        "top": 1,
        "list": [9],
        "a": {"b": {"x": 1, "y": 3}},
        "items": [{"name": "top"}],
    }


def test_include_cycle_rejected(tmp_path: Path) -> None:
    (tmp_path / "a.toml").write_text('include = "b.toml"\n')
    (tmp_path / "b.toml").write_text('include = "a.toml"\n')
    with pytest.raises(ConfigError, match="include cycle"):
        load_config(tmp_path / "a.toml")


def test_include_must_be_string(tmp_path: Path) -> None:
    (tmp_path / "a.toml").write_text('include = ["b.toml"]\n')
    with pytest.raises(ConfigError, match="include: must be"):
        load_config(tmp_path / "a.toml")


def test_include_missing_file(tmp_path: Path) -> None:
    (tmp_path / "a.toml").write_text('include = "nope.toml"\n')
    with pytest.raises(ConfigError, match=r"nope\.toml: can't read"):
        load_config(tmp_path / "a.toml")


def test_missing_config_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"missing\.toml: can't read"):
        load_config(tmp_path / "missing.toml")


def test_invalid_toml(tmp_path: Path) -> None:
    (tmp_path / "bad.toml").write_text("[amp\n")
    with pytest.raises(ConfigError, match=r"bad\.toml: invalid TOML"):
        load_config(tmp_path / "bad.toml")


def test_load_error_names_file_and_key(tmp_path: Path) -> None:
    path = tmp_path / "my.toml"
    path.write_text(
        f'include = "{CONFIG_DIR / "all_denon.toml"}"\n[amp.zones.main]\ncap_db = -80\n'
    )
    with pytest.raises(ConfigError) as exc:
        load_config(path)
    assert "amp.zones.main.cap_db: must be above min_db" in str(exc.value)


def test_all_problems_reported_at_once(option1_data: Data) -> None:
    option1_data["amp"]["zones"]["main"]["cap_db"] = -80.0
    option1_data["amp"]["zones"]["zone2"]["floor_db"] = -60.0
    message = _rejects(option1_data, "amp.zones.main.cap_db", "amp.zones.zone2.floor_db")
    assert len(message.splitlines()) == 2


# --- validation rules ------------------------------------------------------------------------


def _zone(name: str, **fields: Any) -> Callable[[Data], Any]:
    return lambda d: d["amp"]["zones"][name].update(fields)


def _target(index: int, **fields: Any) -> Callable[[Data], Any]:
    return lambda d: d["targets"][index].update(fields)


def _drop(index: int, *keys: str) -> Callable[[Data], Any]:
    return lambda d: [d["targets"][index].pop(k) for k in keys]


def _split_targets(d: Data) -> None:
    """Split a single both-zones target into two single-zone targets (for rules that need two)."""
    t = d["targets"][0]
    t.update(zones=["main"], zone2_offset_db=None)
    d["targets"].append(
        {
            **t,
            "key": "aux",
            "zones": ["zone2"],
            "port": 7005,
            "device_id": "0x02A1B2C3D4E9",
            "output": "hw:CARD=HD,DEV=0",
            "zone2_offset_db": None,
        }
    )


RULES: dict[str, tuple[Callable[[Data], Any], str]] = {
    "zone driven twice": (
        lambda d: d["targets"].append(
            {**_stereo(d), "key": "dup", "zones": ["main"], "port": 7005}
            | {"device_id": "0x02A1B2C3D4E9", "zone2_offset_db": None}
        ),
        "targets[1].zones: main is already driven by stereo",
    ),
    "cap not above min": (_zone("main", cap_db=-67.5), "amp.zones.main.cap_db: must be above"),
    "preset off step": (_zone("zone2", presets_db=[-20.0, -40.5]), "zone2.presets_db[1]: -40.5"),
    "floor off step": (_zone("zone2", floor_db=-70.5), "amp.zones.zone2.floor_db: -70.5 dB"),
    "min off step": (_zone("zone2", min_db=-69.5), "amp.zones.zone2.min_db: -69.5 dB"),
    "cap off step": (_zone("zone2", cap_db=-19.5), "amp.zones.zone2.cap_db: -19.5 dB"),
    "not a half dB": (_zone("main", cap_db=-7.25), "amp.zones.main.cap_db: -7.25 dB"),
    "infinite dB": (
        _zone("main", cap_db=float("inf")),
        "amp.zones.main.cap_db: Input should be a finite",
    ),
    "nan offset": (
        _target(0, zone2_offset_db=float("nan")),
        "targets[0].zone2_offset_db: Input should be a finite",
    ),
    "preset above -20": (
        _zone("main", presets_db=[0.0, -40.0]),
        "main.presets_db[0]: presets above",
    ),
    "floor above min": (
        _zone("main", floor_db=-60.0),
        "amp.zones.main.floor_db: must not be above",
    ),
    "bad anchor": (_zone("main", anchor="jump"), "amp.zones.main.anchor"),
    "zero step": (_zone("main", step=0), "amp.zones.main.step"),
    "missing zone": (lambda d: d["amp"]["zones"].pop("zone2"), "amp.zones: missing zone(s): zone2"),
    "unknown zone": (
        lambda d: d["amp"]["zones"].update(zone3=d["amp"]["zones"]["main"]),
        "amp.zones.zone3",
    ),
    "offset on single-zone target": (
        _target(0, zones=["main"]),
        "targets[0].zone2_offset_db: only allowed on a target driving both zones",
    ),
    "both zones without offset": (
        _drop(0, "zone2_offset_db"),
        "targets[0].zone2_offset_db: required",
    ),
    "bare index output": (_target(0, output="hw:0,0"), "targets[0].output: must name the card"),
    "denon without zones": (_target(0, zones=[]), "targets[0].zones: a target must drive"),
    "duplicate zones on target": (
        _target(0, zones=["main", "main"]),
        "targets[0].zones: duplicate zones",
    ),
    "duplicate key": (
        lambda d: (
            d["targets"][0].update(zones=["main"], zone2_offset_db=None),
            d["targets"].append(
                {
                    **d["targets"][0],
                    "key": "aux",
                    "zones": ["zone2"],
                    "port": 7005,
                    "device_id": "0x02A1B2C3D4E9",
                    "output": "hw:CARD=HD,DEV=0",
                    "zone2_offset_db": None,
                }
            ),
            d["targets"][1].update(key="stereo"),
        )[-1],
        "targets[1].key: stereo duplicates targets[0].key",
    ),
    "duplicate device id": (
        lambda d: (
            d["targets"][0].update(zones=["main"], zone2_offset_db=None),
            d["targets"].append(
                {
                    **d["targets"][0],
                    "key": "aux",
                    "zones": ["zone2"],
                    "port": 7005,
                    "device_id": "0x02A1B2C3D4E9",
                    "output": "hw:CARD=HD,DEV=0",
                    "zone2_offset_db": None,
                }
            ),
            d["targets"][1].update(device_id="0x02A1B2C3D4E0"),
        )[-1],
        "targets[1].device_id: 0x02",
    ),
    "bad key pattern": (
        lambda d: (
            d["targets"][0].update(zones=["main"], zone2_offset_db=None),
            d["targets"].append(
                {
                    **d["targets"][0],
                    "key": "aux",
                    "zones": ["zone2"],
                    "port": 7005,
                    "device_id": "0x02A1B2C3D4E9",
                    "output": "hw:CARD=HD,DEV=0",
                    "zone2_offset_db": None,
                }
            ),
            d["targets"][1].update(key="Out door"),
        )[-1],
        "targets[1].key",
    ),
    "bad device id": (
        lambda d: (
            d["targets"][0].update(zones=["main"], zone2_offset_db=None),
            d["targets"].append(
                {
                    **d["targets"][0],
                    "key": "aux",
                    "zones": ["zone2"],
                    "port": 7005,
                    "device_id": "0x02A1B2C3D4E9",
                    "output": "hw:CARD=HD,DEV=0",
                    "zone2_offset_db": None,
                }
            ),
            d["targets"][1].update(device_id="02A1B2C3D4E2"),
        )[-1],
        "targets[1].device_id",
    ),
    "ports: duplicate port": (
        lambda d: (
            d["targets"][0].update(zones=["main"], zone2_offset_db=None),
            d["targets"].append(
                {
                    **d["targets"][0],
                    "key": "aux",
                    "zones": ["zone2"],
                    "port": 7005,
                    "device_id": "0x02A1B2C3D4E9",
                    "output": "hw:CARD=HD,DEV=0",
                    "zone2_offset_db": None,
                }
            ),
            d["targets"][1].update(port=7000),
        )[-1],
        "targets[1].port: 7000 duplicates",
    ),
    "ports: missing address": (
        lambda d: d["network"].pop("address"),
        'network.address: required for layout "ports"',
    ),
    "ports: target address": (_target(0, address="192.168.1.61"), "targets[0].address: only for"),
    "ports: target interface": (_target(0, interface="eth1"), "targets[0].interface: only for"),
    "nics: missing address": (
        lambda d: (_split_targets(d), _nics(d)["targets"][1].pop("address"))[-1],
        'targets[1].address: required for layout "nics"',
    ),
    "nics: missing interface": (
        lambda d: (_split_targets(d), _nics(d)["targets"][0].pop("interface"))[-1],
        'targets[0].interface: required for layout "nics"',
    ),
    "nics: duplicate address": (
        lambda d: (_split_targets(d), _nics(d)["targets"][1].update(address="192.168.1.61"))[-1],
        "targets[1].address: 192.168.1.61 duplicates",
    ),
    "nics: duplicate interface": (
        lambda d: (_split_targets(d), _nics(d)["targets"][1].update(interface="eth0"))[-1],
        "targets[1].interface: eth0 duplicates",
    ),
    "bad layout": (lambda d: d["network"].update(layout="vlan"), "network.layout"),
    "bad address": (lambda d: d["network"].update(address="300.1.1.1"), "network.address"),
    "empty targets": (lambda d: d.update(targets=[]), "targets: at least one [[targets]]"),
    "unknown key": (lambda d: d["ir"].update(gap=1), "ir.gap: Extra inputs are not permitted"),
    "unknown section": (lambda d: d.update(extra={}), "extra: Extra inputs"),
    "missing section": (lambda d: d.pop("ha"), "ha: Field required"),
    "nightly malformed": (lambda d: d["schedule"].update(nightly_reset="4:00"), "nightly_reset"),
    "nightly not a string": (lambda d: d["schedule"].update(nightly_reset=400), "nightly_reset"),
    "nightly hour 24": (lambda d: d["schedule"].update(nightly_reset="24:00"), "nightly_reset"),
    "bad transport": (lambda d: d["ir"].update(transport="serial"), "ir.transport"),
    "lirc bad emitter": (lambda d: d["ir"]["lirc"].update(emitters=3), "ir.lirc.emitters"),
    "lirc even max_timings": (
        lambda d: d["ir"]["lirc"].update(max_timings=512),
        "ir.lirc.max_timings: must be odd",
    ),
    "lirc max_timings over kernel limit": (
        lambda d: d["ir"]["lirc"].update(max_timings=1025),
        "ir.lirc.max_timings",
    ),
    "lirc negative space": (lambda d: d["ir"]["lirc"].update(max_space_us=-1), "ir.lirc"),
    "lirc unknown key": (
        lambda d: d["ir"]["lirc"].update(mask=3),
        "ir.lirc.mask: Extra inputs are not permitted",
    ),
    "zero chunk": (lambda d: d["ir"].update(chunk_presses=0), "ir.chunk_presses"),
    "record zones empty": (
        lambda d: d["record_player"].update(zones=[]),
        "record_player.zones: at least one zone",
    ),
    "record zones duplicate": (
        lambda d: d["record_player"].update(zones=["main", "main"]),
        "record_player.zones: duplicate zones",
    ),
    "airplay input not in zone": (
        _zone("main", airplay_input="optical"),
        "amp.zones.main.airplay_input: main has no input 'optical'",
    ),
    "record input not in zone": (
        lambda d: d["record_player"].update(input="usb", zones=["main", "zone2"]),
        "record_player.input: zone2 has no input 'usb'",
    ),
    "unknown driver": (lambda d: d["amp"].update(driver="rs232"), "amp.driver"),
    "ir section required for ir": (lambda d: d.pop("ir"), 'ir: required with amp.driver = "ir"'),
    "serial unknown key": (
        lambda d: d["amp"].update(serial={"baud": 9600}),
        "amp.serial.baud: Extra inputs are not permitted",
    ),
    "serial negative settle": (
        lambda d: d["amp"].update(serial={"settle_s": -1}),
        "amp.serial.settle_s",
    ),
    "serial zero reply timeout": (
        lambda d: d["amp"].update(serial={"reply_timeout_s": 0}),
        "amp.serial.reply_timeout_s",
    ),
    "serial gap too long": (
        lambda d: d["amp"].update(serial={"min_gap_ms": 1001}),
        "amp.serial.min_gap_ms",
    ),
    "serial too many retries": (
        lambda d: d["amp"].update(serial={"retries": 6}),
        "amp.serial.retries",
    ),
    "serial keepalive too short": (
        lambda d: d["amp"].update(serial={"keepalive_s": 4}),
        "amp.serial.keepalive_s",
    ),
    "serial zero reopen": (
        lambda d: d["amp"].update(serial={"reopen_s": 0}),
        "amp.serial.reopen_s",
    ),
    "serial zero z2 collect": (
        lambda d: d["amp"].update(serial={"z2_collect_ms": 0}),
        "amp.serial.z2_collect_ms",
    ),
    "serial empty device": (
        lambda d: d["amp"].update(serial={"device": ""}),
        "amp.serial.device",
    ),
    "serial: main step": (
        lambda d: _serial(_zone("main", step=2, min_db=-68.0, cap_db=-8.0, floor_db=-81.0)(d) or d),
        "amp.zones.main.step: must be 1 with the serial driver",
    ),
    "serial: zone2 step": (
        lambda d: _serial(_zone("zone2", step=1)(d) or d),
        "amp.zones.zone2.step: must be 2 with the serial driver",
    ),
    "serial: zone2 below its range": (
        lambda d: _serial(_zone("zone2", min_db=-72.0, floor_db=-72.0)(d) or d),
        "amp.zones.zone2: min_db and cap_db must be within -70.0..18.0 dB over serial",
    ),
    "serial: input with no serial code": (
        lambda d: _serial(_zone("main", airplay_input="hdp")(d) or d),
        "amp.zones.main.airplay_input: main has no input 'hdp'",
    ),
    "serial: record input with no serial code": (
        lambda d: _serial(d)["record_player"].update(input="tape"),
        "record_player.input: main has no input 'tape'",
    ),
    "mqtt port range": (lambda d: d["ha"].update(mqtt_port=70000), "ha.mqtt_port"),
}


@pytest.mark.parametrize("rule", RULES)
def test_rule_rejects(option1_data: Data, rule: str) -> None:
    mutate, fragment = RULES[rule]
    mutate(option1_data)
    _rejects(option1_data, "test.toml: ", fragment)


def test_per_zone_outdoor_cannot_also_drive_main(per_zone_data: Data) -> None:
    per_zone_data["targets"][1]["zones"] = ["main", "zone2"]
    per_zone_data["targets"][1]["zone2_offset_db"] = -3.0
    _rejects(per_zone_data, "targets[1].zones: main is already driven by stereo")


def _surround(**fields: Any) -> Callable[[Data], Any]:
    return lambda d: d["amp"]["surround"].update(fields)


def _mode(name: str, **fields: Any) -> Callable[[Data], Any]:
    return lambda d: d["amp"]["surround"]["modes"][name].update(fields)


SURROUND_RULES: dict[str, tuple[Callable[[Data], Any], str]] = {
    "surround with ir": (
        lambda d: d["amp"].update(driver="ir"),
        'amp.surround: requires driver = "serial"',
    ),
    "unknown mode": (
        _surround(kitchen_on="5CH STEREO"),
        "amp.surround.kitchen_on: not a mode the amp sets",
    ),
    "same on and off": (
        _surround(kitchen_off="7CH STEREO"),
        "amp.surround.kitchen_off: must differ from kitchen_on",
    ),
    "bad mode key": (
        lambda d: d["amp"]["surround"]["modes"].update({"DIRECT": {}}),
        "amp.surround.modes.DIRECT: must be the kitchen_on or kitchen_off mode",
    ),
    "bad channel": (
        _mode("7CH STEREO", levels_db={"SB": -6.0}),
        "amp.surround.modes.7CH STEREO.levels_db.SB: unknown channel",
    ),
    "channel off step": (
        _mode("STEREO", levels_db={"FL": -6.25}),
        "amp.surround.modes.STEREO.levels_db.FL: -6.25 dB is not a multiple of 0.5 dB",
    ),
    "channel too low": (
        _mode("7CH STEREO", levels_db={"SL": -12.5}),
        "levels_db.SL: -12.5 dB is outside -12.0..12.0 dB",
    ),
    "channel too high": (
        _mode("7CH STEREO", levels_db={"SR": 12.5}),
        "levels_db.SR: 12.5 dB is outside -12.0..12.0 dB",
    ),
    "channel not finite": (
        _mode("7CH STEREO", levels_db={"SR": float("nan")}),
        "levels_db.SR: Input should be a finite",
    ),
    "bad room eq": (
        _mode("7CH STEREO", room_eq="ON"),
        "amp.surround.modes.7CH STEREO.room_eq",
    ),
    "surround unknown key": (
        _surround(mode="STEREO"),
        "amp.surround.mode: Extra inputs are not permitted",
    ),
    "a target drives both zones": (
        lambda d: (
            _stereo(d).update(zones=["main", "zone2"], zone2_offset_db=-11.5) or d["targets"].pop(1)
        ),
        "targets[0].zones: must not drive both zones with [amp.surround]",
    ),
    "record player on zone2": (
        lambda d: d["record_player"].update(zones=["main", "zone2"]),
        "record_player.zones: must not include zone2 with [amp.surround]",
    ),
    "serial zero mode timeout": (
        lambda d: d["amp"].update(serial={"mode_timeout_s": 0}),
        "amp.serial.mode_timeout_s",
    ),
    "serial zero cv collect": (
        lambda d: d["amp"].update(serial={"cv_collect_ms": 0}),
        "amp.serial.cv_collect_ms",
    ),
}


@pytest.mark.parametrize("rule", SURROUND_RULES)
def test_surround_rule_rejects(all_denon_data: Data, rule: str) -> None:
    mutate, fragment = SURROUND_RULES[rule]
    mutate(all_denon_data)
    _rejects(all_denon_data, "test.toml: ", fragment)


def test_room_eq_values_match_protocol() -> None:
    literal, _none = typing.get_args(SurroundModeConfig.model_fields["room_eq"].annotation)
    assert typing.get_args(literal) == ROOM_EQ


# --- environment and secrets -----------------------------------------------------------------


def test_parse_env_file(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text(
        "# comment\n\n"
        "A=plain\n"
        "export B = spaced  # trailing comment\n"
        'C="double # not a comment"\n'
        "D='single'\n"
        "E=\n"
        "not a valid line\n"
        "F=x=y\n"
        'G="quoted"  # comment\n'
    )
    assert parse_env_file(env) == {
        "A": "plain",
        "B": "spaced",
        "C": "double # not a comment",
        "D": "single",
        "E": "",
        "F": "x=y",
        "G": "quoted",
    }


def test_load_environment_prefers_process_env(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("A=file\nB=file\n")
    assert load_environment(env, {"B": "process"}) == {"A": "file", "B": "process"}
    assert load_environment(tmp_path / "missing", {"B": "p"}) == {"B": "p"}


def test_secrets_from_env_treats_empty_as_missing() -> None:
    secrets = Secrets.from_env({"MQTT_USERNAME": "stereo", "MQTT_PASSWORD": ""})
    assert secrets == Secrets(mqtt_username="stereo")


def test_env_example_lists_every_key(software_root: Path) -> None:
    env = parse_env_file(software_root / ".env.example")
    assert set(env) == {
        "STEREO_CONFIG",
        "MQTT_USERNAME",
        "MQTT_PASSWORD",
        "ESPHOME_NOISE_PSK",
    }
    assert load_config(software_root / env["STEREO_CONFIG"]).targets


def test_resolve_config_path_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = Path("/srv/software")
    env = {"STEREO_CONFIG": "config/all_denon.toml"}
    monkeypatch.chdir(tmp_path)
    assert resolve_config_path(Path("mine.toml"), env, root) == tmp_path / "mine.toml"
    assert resolve_config_path(Path("/abs/x.toml"), env, root) == Path("/abs/x.toml")
    assert resolve_config_path(None, env, root) == root / "config/all_denon.toml"
    assert resolve_config_path(None, {"STEREO_CONFIG": "/etc/s.toml"}, root) == Path("/etc/s.toml")
    assert resolve_config_path(None, {"STEREO_CONFIG": ""}, root) == root / "config/all_denon.toml"
    assert resolve_config_path(None, {}, root) == root / "config/all_denon.toml"
