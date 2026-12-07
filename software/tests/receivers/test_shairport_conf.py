import os
from pathlib import Path
from typing import Any

import pytest

from stereo.config import Config, validate_config
from stereo.receivers import shairport_conf
from stereo.receivers.shairport_conf import render, render_asound

GOLDEN = Path(__file__).parent / "golden"
RUN_DIR = Path("/run/stereo")


def check_golden(name: str, text: str) -> None:
    path = GOLDEN / name
    if os.environ.get("UPDATE_GOLDEN"):
        path.write_text(text)
    assert text == path.read_text(), f"{name} differs (UPDATE_GOLDEN=1 rewrites it)"


def per_zone_nics(data: dict[str, Any]) -> Config:
    data["network"] = {"layout": "nics"}
    for i, target in enumerate(data["targets"]):
        target["address"] = f"192.168.1.{51 + i}"
        target["interface"] = f"eth{1 + i}"
        target["port"] = 7000
    return validate_config(data, "per zone nics")


def test_option1_stereo_layout_a(option1_data: dict[str, Any]) -> None:
    cfg = validate_config(option1_data, "option1")
    text = render(cfg.target("stereo"), cfg.network, RUN_DIR, -12.5)
    check_golden("option1_stereo_ports.conf", text)


def test_option1_outdoor_software_volume(option1_data: dict[str, Any]) -> None:
    cfg = validate_config(option1_data, "option1")
    text = render(cfg.target("outdoor"), cfg.network, RUN_DIR, -20.25)
    check_golden("option1_outdoor_ports.conf", text)


def test_all_denon_stereo_layout_b(all_denon_data: dict[str, Any]) -> None:
    cfg = per_zone_nics(all_denon_data)
    text = render(cfg.target("stereo"), cfg.network, RUN_DIR, None)
    check_golden("all_denon_stereo_nics.conf", text)


def test_all_denon_outdoor_on_zone2(all_denon_data: dict[str, Any]) -> None:
    """The outdoor receiver is a Denon target now: hardware volume, the X-Fi analog out."""
    cfg = validate_config(all_denon_data, "all_denon")
    text = render(cfg.target("outdoor"), cfg.network, RUN_DIR, -20.0)
    check_golden("all_denon_outdoor_ports.conf", text)


def test_audio_path_b(option1_data: dict[str, Any]) -> None:
    option1_data["targets"][0]["output"] = "stereo_both"
    cfg = validate_config(option1_data, "option1 path B")
    target = cfg.target("stereo")
    assert shairport_conf.uses_audio_path_b(target)
    assert not shairport_conf.uses_audio_path_b(cfg.target("outdoor"))
    assert 'output_device = "stereo_both";' in render(target, cfg.network, RUN_DIR, None)
    check_golden("asound.conf", render_asound())


@pytest.mark.parametrize(
    ("saved", "expected"),
    [
        (None, "-30.00"),
        (-144.0, "-30.00"),
        (-30.5, "-30.00"),
        (0.5, "-30.00"),
        (-30.0, "-30.00"),
        (0.0, "0.00"),
        (-7.33, "-7.33"),
    ],
)
def test_default_airplay_volume_is_saved_level_or_safe_fallback(
    option1_data: dict[str, Any], saved: float | None, expected: str
) -> None:
    cfg = validate_config(option1_data, "option1")
    text = render(cfg.target("stereo"), cfg.network, RUN_DIR, saved)
    assert f"  default_airplay_volume = {expected};\n" in text


def test_dev_raises_log_verbosity(option1_data: dict[str, Any]) -> None:
    cfg = validate_config(option1_data, "option1")
    target = cfg.target("stereo")
    assert "log_verbosity = 0;" in render(target, cfg.network, RUN_DIR, None)
    assert "log_verbosity = 1;" in render(target, cfg.network, RUN_DIR, None, dev=True)


def test_strings_are_escaped(option1_data: dict[str, Any]) -> None:
    option1_data["targets"][0]["name"] = 'Den "Hi\\Fi"'
    cfg = validate_config(option1_data, "option1")
    text = render(cfg.target("stereo"), cfg.network, RUN_DIR, None)
    assert r'name = "Den \"Hi\\Fi\"";' in text


def test_paths() -> None:
    run = Path("/run/stereo")
    assert shairport_conf.conf_path(run, "stereo") == run / "stereo.conf"
    assert shairport_conf.pipe_path(run, "stereo") == run / "stereo.metadata"
    assert shairport_conf.asound_path(run) == run / "asound.conf"
    assert (
        shairport_conf.alsa_config_path(run) == "/usr/share/alsa/alsa.conf:/run/stereo/asound.conf"
    )
