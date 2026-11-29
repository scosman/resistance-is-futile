from pathlib import Path

import pytest

from irtx.backends.lirc import LircSettings
from irtx.config import Config, ConfigError, load_config
from irtx.model import Emitters

FULL = """
[ir]
transmitter = "fake"
codes = "codes/mine.toml"

[ir.lirc]
device = "/dev/lirc1"
emitters = "2"
max_timings = 511
max_send_duration_us = 0
max_space_us = 60000
carrier_min_hz = 30000
carrier_max_hz = 40000
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "irtx.toml"
    path.write_text(text)
    return path


def test_defaults_without_a_file() -> None:
    assert load_config(None, env={}) == Config()
    assert Config().transmitter == "lirc"
    assert Config().lirc == LircSettings()


def test_full_file(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, FULL), env={})
    assert config.transmitter == "fake"
    assert config.codes == tmp_path / "codes/mine.toml"
    assert config.lirc == LircSettings(
        device="/dev/lirc1",
        emitters=Emitters.TWO,
        max_timings=511,
        max_send_duration_us=None,
        max_space_us=60_000,
        carrier_range_hz=(30_000, 40_000),
    )


def test_path_from_environment(tmp_path: Path) -> None:
    path = write(tmp_path, '[ir]\ntransmitter = "fake"\n')
    assert load_config(None, env={"IRTX_CONFIG": str(path)}).transmitter == "fake"


def test_explicit_path_wins_over_environment(tmp_path: Path) -> None:
    path = write(tmp_path, '[ir]\ntransmitter = "fake"\n')
    assert load_config(path, env={"IRTX_CONFIG": "/nonexistent"}).transmitter == "fake"


def test_file_without_ir_table_gives_defaults(tmp_path: Path) -> None:
    assert load_config(write(tmp_path, "[other]\nx = 1\n"), env={}) == Config()


def test_uses_process_environment_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("IRTX_CONFIG", str(write(tmp_path, '[ir]\ntransmitter = "esphome"\n')))
    assert load_config().transmitter == "esphome"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('[ir]\ntransmitter = "pico"', "must be one of lirc, esphome, fake"),
        ("[ir]\ncodes = 1", "ir.codes"),
        ("[ir]\nbogus = 1", "unknown keys in ir: bogus"),
        ("ir = 1", "ir must be a table"),
        ("[ir.lirc]\nfoo = 1", "unknown keys in ir.lirc: foo"),
        ("[ir.lirc]\ndevice = 3", "ir.lirc.device"),
        ('[ir.lirc]\nemitters = "3"', "ir.lirc.emitters"),
        ("[ir.lirc]\nmax_timings = 1022", "must be odd"),
        ("[ir.lirc]\nmax_timings = 1025", "must be <= 1023"),
        ("[ir.lirc]\nmax_timings = 0", "max_timings must be a positive integer"),
        ("[ir.lirc]\nmax_space_us = -5", "max_space_us must be a positive integer"),
        ("[ir.lirc]\nmax_space_us = false", "max_space_us must be a positive integer"),
        ("[ir.lirc]\ncarrier_min_hz = 50000\ncarrier_max_hz = 40000", "must not exceed"),
        ("[ir", "irtx.toml"),
    ],
)
def test_rejects_bad_values(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        load_config(write(tmp_path, text), env={})


def test_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"missing\.toml"):
        load_config(tmp_path / "missing.toml", env={})
