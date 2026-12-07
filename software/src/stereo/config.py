"""Configuration: TOML files (with `include`), pydantic validation, secrets from `.env`."""

import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import time
from ipaddress import IPv4Address
from pathlib import Path
from typing import Annotated, Any, Literal, Self

from irtx.backends.lirc import KERNEL_MAX_SEND_DURATION_US, KERNEL_MAX_TIMINGS, LircSettings
from irtx.model import Emitters
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from stereo.amp.model import Level, ZoneId, db_to_level
from stereo.ir.codes import INPUTS
from stereo.serial.protocol import CHANNEL_RANGE, CHANNELS, SETTABLE_MODES
from stereo.serial.protocol import INPUTS as SERIAL_INPUTS
from stereo.serial.protocol import LEVEL_RANGE as SERIAL_LEVEL_RANGE

SOFTWARE_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = Path("config/option1.toml")
MAX_PRESET_DB = -20.0
"""Presets above this are never usable anchors: an anchor must never jump loud."""

AUDIO_PATH_B_OUTPUT = "stereo_both"
"""ALSA multi PCM that `stereo` renders for Option 1 audio path B."""

_OUTPUT_PATTERN = re.compile(r"^[a-z0-9_]+:CARD=[A-Za-z0-9_]+(,DEV=\d+)?$")
_NIGHTLY_PATTERN = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

type Port = Annotated[int, Field(ge=1, le=65535)]
type NonEmptyStr = Annotated[str, Field(min_length=1)]


class ConfigError(Exception):
    """Config can't be loaded. The message names the file and the offending key."""


def _rule_errors(problems: list[tuple[str, str]]) -> None:
    """Raise all rule violations at once, each as (dotted key relative to the model, message)."""
    if problems:
        raise PydanticCustomError("config_rules", "config rules violated", {"problems": problems})


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class ZoneConfig(_Model):
    step: Annotated[int, Field(gt=0)]
    """Half-dB per press."""
    min_db: float
    cap_db: float
    anchor: Literal["preset", "floor"]
    presets_db: tuple[float, ...] = ()
    floor_db: float
    range_presses: Annotated[int, Field(gt=0)]
    airplay_input: NonEmptyStr

    @model_validator(mode="after")
    def _check_levels(self) -> Self:
        problems: list[tuple[str, str]] = []
        db_fields = [("min_db", self.min_db), ("cap_db", self.cap_db), ("floor_db", self.floor_db)]
        db_fields += [(f"presets_db[{i}]", p) for i, p in enumerate(self.presets_db)]
        # min/cap are checked too (not only presets/floor): the curve quantizes to the step, so
        # an off-step cap would be a level no sequence of presses can land on.
        step_db = self.step / 2
        for key, db in db_fields:
            if not _is_multiple(db, step_db):
                problems.append((key, f"{db} dB is not a multiple of the zone step ({step_db} dB)"))
        if self.cap_db <= self.min_db:
            problems.append(("cap_db", f"must be above min_db ({self.min_db})"))
        if self.floor_db > self.min_db:
            problems.append(("floor_db", f"must not be above min_db ({self.min_db})"))
        for i, p in enumerate(self.presets_db):
            if p > MAX_PRESET_DB:
                problems.append(
                    (f"presets_db[{i}]", f"presets above {MAX_PRESET_DB} dB not allowed")
                )
        _rule_errors(problems)
        return self

    @property
    def min_level(self) -> Level:
        return db_to_level(self.min_db)

    @property
    def cap_level(self) -> Level:
        return db_to_level(self.cap_db)

    @property
    def floor_level(self) -> Level:
        return db_to_level(self.floor_db)

    @property
    def preset_levels(self) -> tuple[Level, ...]:
        return tuple(db_to_level(p) for p in self.presets_db)


def _is_multiple(db: float, step_db: float) -> bool:
    ratio = db / step_db
    return abs(ratio - round(ratio)) < 1e-9


class SerialConfig(_Model):
    """`[amp.serial]`: the UART link, for `amp.driver = "serial"` and the `stereo serial` tools."""

    device: NonEmptyStr = "/dev/stereo-serial/denon-serial"
    """The port, or "fake": an in-process model amp (dev, tests)."""
    settle_s: Annotated[float, Field(ge=0)] = 6.5
    """Hold after PWON before any other command (protocol rule K). Bench (2026-12-05,
    `l0.sh wake-set`, 5 runs): the amp answers queries at once but ignores sets until 6.1 s
    after PWON; a lost set has no echo, so the retry also catches a slow wake."""
    reply_timeout_s: Annotated[float, Field(gt=0)] = 1.0
    """Wait for a reply or echo (the document says within 200 ms)."""
    min_gap_ms: Annotated[int, Field(ge=0, le=1000)] = 50
    """Between sends."""
    retries: Annotated[int, Field(ge=0, le=5)] = 2
    """Extra attempts for an unconfirmed set."""
    keepalive_s: Annotated[float, Field(ge=5)] = 30.0
    """PW? after this much silence while the amp is on."""
    reopen_s: Annotated[float, Field(gt=0)] = 2.0
    """Port reopen interval."""
    z2_collect_ms: Annotated[int, Field(gt=0)] = 300
    """Window for the multi-line Z2? reply."""
    mode_timeout_s: Annotated[float, Field(gt=0)] = 3.0
    """Wait for the new mode's MS line after an MS set (the DSP reconfigures; tuned live)."""
    cv_collect_ms: Annotated[int, Field(gt=0)] = 300
    """Window for the multi-line CV? reply."""


class SurroundModeConfig(_Model):
    """`[amp.surround.modes."<MODE>"]`: amp settings the amp keeps per surround mode, sent by
    Fix only."""

    levels_db: dict[str, float] = {}
    """Channel (`FL`, `SL`, ...) -> level in dB, -12..+12 in 0.5 dB steps."""
    room_eq: Literal["AUDYSSEY", "BYP.LR", "FLAT", "MANUAL", "OFF"] | None = None

    @model_validator(mode="after")
    def _check_levels(self) -> Self:
        problems: list[tuple[str, str]] = []
        lo, hi = (level / 2 for level in CHANNEL_RANGE)
        for channel, db in self.levels_db.items():
            key = f"levels_db.{channel}"
            if channel not in CHANNELS:
                problems.append((key, f"unknown channel (one of: {', '.join(CHANNELS)})"))
            if not _is_multiple(db, 0.5):
                problems.append((key, f"{db} dB is not a multiple of 0.5 dB"))
            elif not lo <= db <= hi:
                problems.append((key, f"{db} dB is outside {lo}..{hi} dB"))
        _rule_errors(problems)
        return self

    @property
    def levels(self) -> dict[str, Level]:
        return {channel: db_to_level(db) for channel, db in self.levels_db.items()}


class SurroundConfig(_Model):
    """`[amp.surround]`: the Kitchen Speakers switch selects main's surround mode (the kitchen
    on the surround channels). Serial driver only."""

    kitchen_on: str
    """The mode with the kitchen playing, e.g. "7CH STEREO"."""
    kitchen_off: str
    """The mode without it, e.g. "STEREO"."""
    modes: dict[str, SurroundModeConfig] = {}
    """Mode name (`kitchen_on` or `kitchen_off`) -> its amp settings."""

    @model_validator(mode="after")
    def _check_modes(self) -> Self:
        problems: list[tuple[str, str]] = []
        names = ", ".join(sorted(SETTABLE_MODES))
        for key in ("kitchen_on", "kitchen_off"):
            if getattr(self, key) not in SETTABLE_MODES:
                problems.append((key, f"not a mode the amp sets (one of: {names})"))
        if self.kitchen_on == self.kitchen_off:
            problems.append(("kitchen_off", "must differ from kitchen_on"))
        for mode in self.modes:
            if mode not in (self.kitchen_on, self.kitchen_off):
                problems.append((f"modes.{mode}", "must be the kitchen_on or kitchen_off mode"))
        _rule_errors(problems)
        return self


SERIAL_STEPS = {ZoneId.MAIN: 1, ZoneId.ZONE2: 2}
"""Over serial main sets in 0.5 dB, Zone 2 in whole dB only."""


class AmpConfig(_Model):
    driver: Literal["ir", "serial"] = "ir"
    settle_s: Annotated[float, Field(ge=0)]
    """IR: wait after standby -> on."""
    power_on_level: Literal["last"] = "last"
    zones: dict[ZoneId, ZoneConfig]
    serial: SerialConfig = SerialConfig()
    surround: SurroundConfig | None = None
    """None: the Kitchen switch gates Zone 2 (the old wiring)."""

    @field_validator("zones")
    @classmethod
    def _all_zones(cls, zones: dict[ZoneId, ZoneConfig]) -> dict[ZoneId, ZoneConfig]:
        missing = [z.value for z in ZoneId if z not in zones]
        if missing:
            raise ValueError(f"missing zone(s): {', '.join(missing)}")
        return zones

    @model_validator(mode="after")
    def _check_driver(self) -> Self:
        problems = [
            (f"zones.{zone}.airplay_input", _input_problem(self, zone, z.airplay_input))
            for zone, z in self.zones.items()
            if z.airplay_input not in driver_inputs(self, zone)
        ]
        if self.driver == "serial":
            for zone, z in self.zones.items():
                if z.step != SERIAL_STEPS[zone]:
                    problems.append(
                        (
                            f"zones.{zone}.step",
                            f"must be {SERIAL_STEPS[zone]} with the serial driver",
                        )
                    )
                lo, hi = (level / 2 for level in SERIAL_LEVEL_RANGE[zone])
                if not lo <= z.min_db < z.cap_db <= hi:
                    problems.append(
                        (
                            f"zones.{zone}",
                            f"min_db and cap_db must be within {lo}..{hi} dB over serial",
                        )
                    )
        elif self.surround is not None:
            problems.append(("surround", 'requires driver = "serial" (IR has no mode control)'))
        _rule_errors(problems)
        return self


def driver_inputs(amp: AmpConfig, zone: ZoneId) -> frozenset[str]:
    """The input names the active driver can select on `zone`."""
    inputs = SERIAL_INPUTS if amp.driver == "serial" else INPUTS
    return frozenset(inputs[zone])


def _input_problem(amp: AmpConfig, zone: ZoneId, name: str) -> str:
    names = ", ".join(sorted(driver_inputs(amp, zone)))
    return f"{zone} has no input {name!r} (one of: {names})"


class LircConfig(_Model):
    """`[ir.lirc]`: the MCE USB transceiver, for `ir.transport = "lirc"`."""

    device: NonEmptyStr | None = None
    """None: /dev/lirc-mce (the udev symlink), else the first /dev/lircN that can send."""
    emitters: Literal["1", "2", "both"] = "both"
    """Emitter jack(s) to drive."""
    max_timings: Annotated[int, Field(ge=1, le=KERNEL_MAX_TIMINGS)] = KERNEL_MAX_TIMINGS
    """Timings per write (odd)."""
    max_send_duration_us: Annotated[int, Field(ge=0)] = KERNEL_MAX_SEND_DURATION_US
    """Air time per write; 0 = no limit."""
    max_space_us: Annotated[int, Field(ge=0)] = 0
    """Longer spaces are timed in software between writes; 0 = no limit."""

    @field_validator("emitters", mode="before")
    @classmethod
    def _emitter_number(cls, value: Any) -> Any:
        return str(value) if isinstance(value, int) and not isinstance(value, bool) else value

    @field_validator("max_timings")
    @classmethod
    def _odd(cls, value: int) -> int:
        if value % 2 == 0:
            raise ValueError("must be odd (a LIRC write starts and ends with a pulse)")
        return value

    def settings(self) -> LircSettings:
        return LircSettings(
            device=self.device,
            emitters=Emitters.parse(self.emitters),
            max_timings=self.max_timings,
            max_send_duration_us=self.max_send_duration_us or None,
            max_space_us=self.max_space_us or None,
        )


class IrConfig(_Model):
    transport: Literal["esphome", "lirc", "fake"]
    host: NonEmptyStr
    expected_name: NonEmptyStr
    press_gap_ms: Annotated[int, Field(gt=0)]
    chunk_presses: Annotated[int, Field(ge=1)]
    timeout_s: Annotated[float, Field(gt=0)]
    lirc: LircConfig = LircConfig()


class RecordPlayerConfig(_Model):
    input: NonEmptyStr
    zones: tuple[ZoneId, ...] = (ZoneId.MAIN,)
    auto_off_h: Annotated[float, Field(gt=0)]

    @field_validator("zones")
    @classmethod
    def _check_zones(cls, zones: tuple[ZoneId, ...]) -> tuple[ZoneId, ...]:
        if not zones:
            raise ValueError("at least one zone is required")
        if len(set(zones)) != len(zones):
            raise ValueError("duplicate zones")
        return zones


class ScheduleConfig(_Model):
    standby_delay_s: Annotated[float, Field(gt=0)]
    nightly_reset: time | None
    """Local time; `""` in TOML disables it."""
    debounce_ms: Annotated[int, Field(ge=0)]

    @field_validator("nightly_reset", mode="before")
    @classmethod
    def _parse_hh_mm(cls, value: Any) -> time | None:
        if value == "" or value is None:
            return None
        if isinstance(value, time):
            return value
        match = _NIGHTLY_PATTERN.match(value) if isinstance(value, str) else None
        if not match:
            raise ValueError('must be "HH:MM" (24 h) or "" to disable')
        return time(int(match[1]), int(match[2]))


class NetworkConfig(_Model):
    layout: Literal["ports", "nics"]
    """"ports" (A): one IP, a port per target. "nics" (B): one NIC (own IP) per target."""
    address: IPv4Address | None = None
    """Container IP, shared by every target in layout A."""


class HaConfig(_Model):
    mqtt_host: NonEmptyStr
    mqtt_port: Port = 1883
    discovery_prefix: NonEmptyStr = "homeassistant"


class HomebridgeConfig(_Model):
    url: Annotated[str, Field(pattern=r"^https?://")]
    """Homebridge UI (homebridge-config-ui-x); its REST API switches the outdoor plug."""


class ReceiversConfig(_Model):
    binary: NonEmptyStr = "/usr/local/bin/shairport-sync"


class TargetConfig(_Model):
    key: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$")]
    """Used in file names and MQTT topics."""
    name: NonEmptyStr
    kind: Literal["denon", "outdoor"]
    zones: tuple[ZoneId, ...] = ()
    zone2_offset_db: float | None = None
    """Option 1 only: Zone 2 level = main level + offset."""
    port: Port
    device_id: Annotated[str, Field(pattern=r"^0x[0-9A-Fa-f]{12}$")]
    output: NonEmptyStr
    plug_accessory: NonEmptyStr | None = None
    """Homebridge `uniqueId` of the outdoor plug."""
    volume_max_db: int | None = None
    volume_range_db: Annotated[int, Field(gt=0)] | None = None
    address: IPv4Address | None = None
    interface: NonEmptyStr | None = None

    @model_validator(mode="after")
    def _check_kind(self) -> Self:
        problems: list[tuple[str, str]] = []
        if len(set(self.zones)) != len(self.zones):
            problems.append(("zones", "duplicate zones"))
        if self.kind == "denon":
            if not self.zones:
                problems.append(("zones", "a denon target must drive at least one zone"))
            for key in ("plug_accessory", "volume_max_db", "volume_range_db"):
                if getattr(self, key) is not None:
                    problems.append((key, "only allowed on outdoor targets"))
            drives_both = set(self.zones) == set(ZoneId)
            if self.zone2_offset_db is not None and not drives_both:
                problems.append(("zone2_offset_db", "only allowed on a target driving both zones"))
            # Not in the architecture's rule list, but implied: Zone 2 follows main by this offset
            # and there's no sensible implicit value.
            if drives_both and self.zone2_offset_db is None:
                problems.append(("zone2_offset_db", "required on a target driving both zones"))
        else:
            if self.zones:
                problems.append(("zones", "outdoor targets drive no amp zones"))
            if self.zone2_offset_db is not None:
                problems.append(("zone2_offset_db", "only allowed on a target driving both zones"))
            for key in ("plug_accessory", "volume_max_db", "volume_range_db"):
                if getattr(self, key) is None:
                    problems.append((key, "required on outdoor targets"))
        if self.output == AUDIO_PATH_B_OUTPUT:
            if self.kind != "denon":
                problems.append(("output", f'"{AUDIO_PATH_B_OUTPUT}" is only for denon targets'))
        elif not _OUTPUT_PATTERN.match(self.output):
            problems.append(
                (
                    "output",
                    'must name the card, e.g. "hw:CARD=HD,DEV=0" (never a bare index), '
                    f'or be "{AUDIO_PATH_B_OUTPUT}"',
                )
            )
        _rule_errors(problems)
        return self


class Config(_Model):
    amp: AmpConfig
    ir: IrConfig | None = None
    """Required with `amp.driver = "ir"`."""
    record_player: RecordPlayerConfig
    schedule: ScheduleConfig
    network: NetworkConfig
    ha: HaConfig
    homebridge: HomebridgeConfig
    receivers: ReceiversConfig = ReceiversConfig()
    targets: tuple[TargetConfig, ...]

    @field_validator("targets")
    @classmethod
    def _some_targets(cls, targets: tuple[TargetConfig, ...]) -> tuple[TargetConfig, ...]:
        # A validator rather than Field(min_length=1): pydantic also reports min_length
        # when items fail, which would add a misleading "0 items" error.
        if not targets:
            raise ValueError("at least one [[targets]] entry is required")
        return targets

    @model_validator(mode="after")
    def _check_targets(self) -> Self:
        problems: list[tuple[str, str]] = []
        if self.amp.driver == "ir" and self.ir is None:
            problems.append(("ir", 'required with amp.driver = "ir"'))
        for zone in self.record_player.zones:
            if self.record_player.input not in driver_inputs(self.amp, zone):
                problems.append(
                    (
                        "record_player.input",
                        _input_problem(self.amp, zone, self.record_player.input),
                    )
                )
        _check_unique(problems, self.targets, "key")
        _check_unique(problems, self.targets, "device_id")
        driven_by: dict[ZoneId, str] = {}
        for i, t in enumerate(self.targets):
            for zone in t.zones:
                if zone in driven_by:
                    problems.append(
                        (f"targets[{i}].zones", f"{zone} is already driven by {driven_by[zone]}")
                    )
                driven_by.setdefault(zone, t.key)
        if self.amp.surround is not None:
            # The kitchen is main's surround channels; Zone 2 is a separate area (outdoor).
            for i, t in enumerate(self.targets):
                if set(t.zones) == set(ZoneId):
                    problems.append(
                        (f"targets[{i}].zones", "must not drive both zones with [amp.surround]")
                    )
            if ZoneId.ZONE2 in self.record_player.zones:
                problems.append(
                    ("record_player.zones", "must not include zone2 with [amp.surround]")
                )
        if self.network.layout == "ports":
            if self.network.address is None:
                problems.append(("network.address", 'required for layout "ports"'))
            for i, t in enumerate(self.targets):
                for key in ("address", "interface"):
                    if getattr(t, key) is not None:
                        problems.append(
                            (f"targets[{i}].{key}", 'only for layout "nics"; use network.address')
                        )
            _check_unique(problems, self.targets, "port")
        else:
            for i, t in enumerate(self.targets):
                for key in ("address", "interface"):
                    if getattr(t, key) is None:
                        problems.append((f"targets[{i}].{key}", 'required for layout "nics"'))
            _check_unique(problems, self.targets, "address")
            _check_unique(problems, self.targets, "interface")
        _rule_errors(problems)
        return self

    def require_ir(self) -> IrConfig:
        """`[ir]`, for code that only runs on the IR driver or the IR tools."""
        if self.ir is None:
            raise ValueError("no [ir] section in the config")
        return self.ir

    def target(self, key: str) -> TargetConfig:
        for t in self.targets:
            if t.key == key:
                return t
        raise KeyError(key)

    def zone_owner(self, zone: ZoneId) -> TargetConfig | None:
        """The target that drives `zone`, if any."""
        return next((t for t in self.targets if zone in t.zones), None)

    @property
    def zone2_volume_slider(self) -> bool:
        """HA's "Outdoor volume" slider sets Zone 2's level: only when Zone 2 has a target of its
        own (all_denon.toml: "Outdoor Speakers"). Not when a target drives both zones (Option 1:
        Zone 2 is the kitchen and follows main at an offset)."""
        owner = self.zone_owner(ZoneId.ZONE2)
        return owner is not None and tuple(owner.zones) == (ZoneId.ZONE2,)


def _check_unique(
    problems: list[tuple[str, str]], targets: tuple[TargetConfig, ...], field: str
) -> None:
    seen: dict[object, int] = {}
    for i, t in enumerate(targets):
        value = getattr(t, field)
        if value is None:
            continue
        if value in seen:
            problems.append(
                (f"targets[{i}].{field}", f"{value} duplicates targets[{seen[value]}].{field}")
            )
        seen.setdefault(value, i)


# --- loading -------------------------------------------------------------------------------


def load_config(path: Path) -> Config:
    return validate_config(read_config_data(path), source=str(path))


def read_config_data(path: Path) -> dict[str, Any]:
    """The raw TOML data of `path` with its `include` chain merged in."""
    return _read_with_includes(path, chain=())


def validate_config(data: Mapping[str, Any], source: str) -> Config:
    try:
        return Config.model_validate(data)
    except ValidationError as e:
        raise ConfigError("\n".join(f"{source}: {line}" for line in _error_lines(e))) from None


def _read_with_includes(path: Path, chain: tuple[Path, ...]) -> dict[str, Any]:
    resolved = path.resolve()
    if resolved in chain:
        cycle = " -> ".join(str(p) for p in (*chain, resolved))
        raise ConfigError(f"{path}: include cycle: {cycle}")
    try:
        data = tomllib.loads(path.read_text())
    except OSError as e:
        raise ConfigError(f"{path}: can't read: {e.strerror or e}") from None
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: invalid TOML: {e}") from None
    include = data.pop("include", None)
    if include is None:
        return data
    if not isinstance(include, str):
        raise ConfigError(f"{path}: include: must be a file name string")
    base = _read_with_includes(path.parent / include, (*chain, resolved))
    return _deep_merge(base, data)


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Tables merge recursively (override wins); every other value, arrays included, replaces."""
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _error_lines(error: ValidationError) -> list[str]:
    lines = []
    for err in error.errors():
        loc = _dotted(err["loc"])
        if err["type"] == "config_rules":
            for key, msg in err["ctx"]["problems"]:
                lines.append(f"{_join(loc, key)}: {msg}")
        else:
            msg = err["msg"].removeprefix("Value error, ")
            lines.append(f"{loc}: {msg}" if loc else msg)
    return lines


def _dotted(loc: tuple[int | str, ...]) -> str:
    out = ""
    for part in loc:
        out += f"[{part}]" if isinstance(part, int) else (f".{part}" if out else str(part))
    return out


def _join(prefix: str, key: str) -> str:
    return f"{prefix}.{key}" if prefix else key


# --- environment and secrets ---------------------------------------------------------------

_ENV_LINE = re.compile(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")
_QUOTED_VALUE = re.compile(r"""^(['"])(.*?)\1(?:\s+#.*)?$""")


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse a `.env` file: KEY=VALUE lines, `#` comments, optional quotes and `export`."""
    env: dict[str, str] = {}
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = _ENV_LINE.match(line)
        if not match:
            continue
        key, value = match[1], match[2].strip()
        if quoted := _QUOTED_VALUE.match(value):
            value = quoted[2]
        else:
            value = value.split(" #", 1)[0].rstrip()
        env[key] = value
    return env


def load_environment(env_file: Path, base: Mapping[str, str] = os.environ) -> dict[str, str]:
    """`.env` values (if the file exists) overlaid by the process environment."""
    file_env = parse_env_file(env_file) if env_file.exists() else {}
    return {**file_env, **base}


@dataclass(frozen=True)
class Secrets:
    mqtt_username: str | None = None
    mqtt_password: str | None = None
    homebridge_token: str | None = None
    esphome_noise_psk: str | None = None

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Self:
        def get(name: str) -> str | None:
            return env.get(name) or None

        return cls(
            mqtt_username=get("MQTT_USERNAME"),
            mqtt_password=get("MQTT_PASSWORD"),
            homebridge_token=get("HOMEBRIDGE_TOKEN"),
            esphome_noise_psk=get("ESPHOME_NOISE_PSK"),
        )


def resolve_config_path(
    cli_path: Path | None, env: Mapping[str, str], root: Path = SOFTWARE_ROOT
) -> Path:
    """`--config` wins (relative to the working directory, like any CLI path), then
    `STEREO_CONFIG`, then the default (both relative to `root`, the software directory)."""
    if cli_path is not None:
        return cli_path.absolute()
    path = Path(env["STEREO_CONFIG"]) if env.get("STEREO_CONFIG") else DEFAULT_CONFIG
    return path if path.is_absolute() else root / path
