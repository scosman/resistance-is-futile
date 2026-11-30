"""Config: ``[ir]`` (transmitter, codes) and ``[ir.lirc]`` (device, emitters, limits) in TOML."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import cast

from irtx.backends import BACKENDS, BackendName
from irtx.backends.lirc import KERNEL_MAX_TIMINGS, LircSettings
from irtx.model import Emitters

CONFIG_ENV = "IRTX_CONFIG"
_IR_KEYS = {"transmitter", "codes", "lirc"}
_LIRC_KEYS = {
    "device",
    "emitters",
    "max_timings",
    "max_send_duration_us",
    "max_space_us",
    "carrier_min_hz",
    "carrier_max_hz",
}


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    transmitter: BackendName = "lirc"
    codes: Path | None = None
    """Code file; None = the bundled Denon codes."""
    lirc: LircSettings = field(default_factory=LircSettings)


def config_path(explicit: Path | None, env: Mapping[str, str]) -> Path | None:
    if explicit is not None:
        return explicit
    from_env = env.get(CONFIG_ENV)
    return Path(from_env) if from_env else None


def load_config(explicit: Path | None = None, env: Mapping[str, str] | None = None) -> Config:
    path = config_path(explicit, os.environ if env is None else env)
    if path is None:
        return Config()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(f"{path}: {error}") from error
    try:
        return parse_config(data.get("ir", {}), base_dir=path.parent)
    except ConfigError as error:
        raise ConfigError(f"{path}: {error}") from error


def parse_config(ir: object, base_dir: Path) -> Config:
    table = _table(ir, "ir", _IR_KEYS)
    transmitter = table.get("transmitter", "lirc")
    if transmitter not in BACKENDS:
        raise ConfigError(f"ir.transmitter must be one of {', '.join(BACKENDS)}")
    codes = table.get("codes")
    if codes is not None and not isinstance(codes, str):
        raise ConfigError("ir.codes must be a path string")
    return Config(
        transmitter=transmitter,
        codes=base_dir / codes if codes is not None else None,
        lirc=_parse_lirc(table.get("lirc", {})),
    )


def _parse_lirc(lirc: object) -> LircSettings:
    table = _table(lirc, "ir.lirc", _LIRC_KEYS)
    defaults = LircSettings()
    device = table.get("device")
    if device is not None and not isinstance(device, str):
        raise ConfigError("ir.lirc.device must be a path string")
    try:
        emitters = Emitters.parse(str(table.get("emitters", defaults.emitters.label)))
    except ValueError as error:
        raise ConfigError(f"ir.lirc.emitters: {error}") from error
    max_timings = _positive_int(table, "max_timings", defaults.max_timings)
    if max_timings > KERNEL_MAX_TIMINGS:
        raise ConfigError(
            f"ir.lirc.max_timings must be <= {KERNEL_MAX_TIMINGS} (kernel limit per write)"
        )
    if max_timings % 2 == 0:
        raise ConfigError(
            "ir.lirc.max_timings must be odd (LIRC buffers start and end with a pulse)"
        )
    low, high = defaults.carrier_range_hz
    carrier_range = (
        _positive_int(table, "carrier_min_hz", low),
        _positive_int(table, "carrier_max_hz", high),
    )
    if carrier_range[0] > carrier_range[1]:
        raise ConfigError("ir.lirc.carrier_min_hz must not exceed carrier_max_hz")
    return replace(
        defaults,
        device=device,
        emitters=emitters,
        max_timings=max_timings,
        max_send_duration_us=_optional_positive_int(
            table, "max_send_duration_us", defaults.max_send_duration_us
        ),
        max_space_us=_optional_positive_int(table, "max_space_us", defaults.max_space_us),
        carrier_range_hz=carrier_range,
    )


def _table(value: object, name: str, allowed: set[str]) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ConfigError(f"{name} must be a table")
    unknown = set(value) - allowed
    if unknown:
        raise ConfigError(f"unknown keys in {name}: {', '.join(sorted(unknown))}")
    return cast(dict[str, object], value)


def _positive_int(table: Mapping[str, object], key: str, default: int) -> int:
    value = table.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ConfigError(f"ir.lirc.{key} must be a positive integer")
    return value


def _optional_positive_int(
    table: Mapping[str, object], key: str, default: int | None
) -> int | None:
    """0 in the file means "no limit"."""
    if key not in table:
        return default
    value = table[key]
    if value == 0 and not isinstance(value, bool):
        return None
    return _positive_int(table, key, 0)
