---
status: complete
---

# Phase 1: Scaffold and config

## Overview

Lays the foundation every later phase builds on: the uv project (Python 3.14, ruff, pytest, pytest-asyncio, hypothesis), the TOML config with all validation rules from the architecture, the secrets template and loader, logging setup, the injectable clock (real and virtual-time fake) and the event dataclasses that flow into the Controller. No hardware, network or asyncio service code yet. Runtime dependencies beyond pydantic (aioesphomeapi, aiomqtt, httpx, typer) are added by the phases that first use them, and so is the `stereo` console script (Phase 6, with `cli.py`).

## Steps

1. **`pyproject.toml`** (in `stereo_v2/software/`): project `stereo`, `requires-python = ">=3.14"`, src layout, `uv_build` backend, dependency `pydantic>=2`. Dev group: `pytest`, `pytest-asyncio`, `hypothesis`, `ruff`. Tool config: pytest `asyncio_mode = "auto"`, `testpaths = ["tests"]`; ruff `target-version = "py314"`, `line-length = 100`, lint rules `E, F, W, I, UP, B, SIM, RUF`. `.python-version` = `3.14`. `uv lock` produces `uv.lock`.

2. **`.gitignore`**: add `.state/`, `.run/`, `.env`, `.venv/`, `.pytest_cache/`, `.ruff_cache/`.

3. **`src/stereo/amp/model.py`** (start of the Phase 3 module; only what config needs):
   ```python
   class ZoneId(StrEnum): MAIN = "main"; ZONE2 = "zone2"
   Level = int                                  # half-dB
   def db_to_level(db: float) -> Level          # round(db * 2); raises ValueError if not a 0.5 dB multiple
   def level_to_db(level: Level) -> float
   ```

4. **`src/stereo/config.py`**: pydantic v2 models, all `extra="forbid"` and frozen:
   - `ZoneConfig`: `step: int (>0)`, `min_db`, `cap_db`, `anchor: Literal["preset","floor"]`, `presets_db: tuple[float, ...]`, `floor_db`, `range_presses: int (>0)`, `airplay_input: str`. Properties `min_level`, `cap_level`, `floor_level`, `preset_levels`.
   - `AmpConfig`: `driver: Literal["ir"]`, `settle_s >= 0`, `power_on_level: Literal["last"]`, `zones: dict[ZoneId, ZoneConfig]` (both zones required).
   - `IrConfig`: `transport: Literal["esphome","fake"]`, `host`, `expected_name`, `press_gap_ms > 0`, `chunk_presses >= 1`, `timeout_s > 0`.
   - `RecordPlayerConfig`: `input`, `zones: tuple[ZoneId, ...] = (MAIN,)` (non-empty, unique), `auto_off_h > 0`.
   - `ScheduleConfig`: `standby_delay_s > 0`, `nightly_reset: time | None` (parsed from `"HH:MM"`; `""` → None), `debounce_ms >= 0`.
   - `NetworkConfig`: `layout: Literal["ports","nics"]`, `address: IPv4Address | None`.
   - `HaConfig`: `url`, `mqtt_host`, `mqtt_port (1..65535)`, `discovery_prefix`.
   - `ReceiversConfig`: `binary = "/usr/local/bin/shairport-sync"` (the supervisor's binary, receivers.md).
   - `TargetConfig`: `key` (`^[a-z][a-z0-9_]*$`, used in file names and MQTT topics), `name`, `kind: Literal["denon","outdoor"]`, `zones: tuple[ZoneId, ...] = ()`, `zone2_offset_db: float | None`, `port (1..65535)`, `device_id` (`^0x[0-9A-Fa-f]{12}$`), `output`, `plug_entity: str | None`, `volume_max_db: int | None`, `volume_range_db: int | None`, `address: IPv4Address | None`, `interface: str | None`. Per-target validators: denon has non-empty unique zones, no `plug_entity`/`volume_*`; outdoor has `plug_entity`, no zones, no offset, and both `volume_*`; `zone2_offset_db` only when the target drives both zones; `output` contains `CARD=` (never a bare index) or is `"stereo_both"` (audio path B, denon only).
   - `Config`: `amp`, `ir`, `record_player`, `schedule`, `network`, `ha`, `receivers` (default), `targets: tuple[TargetConfig, ...]` (non-empty). Cross validators: target keys and device ids unique; every zone driven by at most one target; per zone `cap_db > min_db`, `floor_db <= min_db`, every dB value (min, cap, floor, presets) a multiple of the zone step, no preset above -20 dB; layout `ports` → `network.address` set, no target `address`/`interface`, ports unique; layout `nics` → every target has `address` and `interface`, addresses and interfaces unique. Helpers `target(key)`, `zone_owner(zone)`.
   - Loading: `load_config(path: Path) -> Config`. Reads TOML, resolves `include` (string, relative to the including file; recursive, cycle detected), deep-merges tables (the including file wins; arrays replace), validates. Any failure raises `ConfigError` whose message names the file and the dotted key (`amp.zones.main.cap_db: ...`).
   - Secrets/env: `parse_env_file(path) -> dict[str, str]` (`KEY=VALUE`, `#` comments, blank lines, optional `export`, single/double quotes); `Secrets` dataclass (`mqtt_username`, `mqtt_password`, `ha_token`, `esphome_noise_psk`, all `str | None`) with `Secrets.from_env(mapping)`; `resolve_config_path(cli_path, env, root) -> Path` (`--config` > `STEREO_CONFIG` > `config/option1.toml`, relative paths against the software root).

5. **`config/common.toml`, `config/option1.toml`, `config/option2.toml`**: exactly the values in architecture.md (Option 2: `front_room` → main on `hw:CARD=HD,DEV=1`, `kitchen` → zone2 on `hw:CARD=HD,DEV=0`, `outdoor`; ports 7000/7001/7002).

6. **`.env.example`**: `STEREO_CONFIG`, `MQTT_USERNAME`, `MQTT_PASSWORD`, `HA_TOKEN`, `ESPHOME_NOISE_PSK`, each with a one-line comment.

7. **`src/stereo/logs.py`**: `setup_logging(dev: bool, stream: TextIO | None = None) -> None`.
   - Journal (default): `LEVEL logger message key=value…` to stdout, no timestamp; root level INFO.
   - Dev: `HH:MM:SS.mmm LEVEL logger message key=value…`, level coloured when the stream is a TTY; `stereo` logger at DEBUG.
   - `key=value` fields come from `extra={...}`: the formatter appends every record attribute not in a standard `LogRecord`. Values with spaces are quoted. Exceptions append the traceback. Idempotent (replaces its own handler).

8. **`src/stereo/clock.py`**:
   ```python
   class TimerHandle(Protocol):
       def cancel(self) -> None: ...
   class Clock(Protocol):
       def monotonic(self) -> float: ...
       def now(self) -> datetime: ...                       # timezone-aware local time
       async def sleep(self, seconds: float) -> None: ...
       def call_at(self, when: float, callback: Callable[[], None]) -> TimerHandle: ...
       def call_later(self, delay: float, callback: Callable[[], None]) -> TimerHandle: ...
   class RealClock: ...      # loop.time(), datetime.now().astimezone(), asyncio.sleep, loop.call_at
   class FakeClock:          # virtual time
       def __init__(self, start: datetime = 2026-01-01 12:00 UTC) -> None
       async def settle(self) -> None                       # yield to the loop until runnable work stops
       async def advance(self, seconds: float) -> None      # fire due timers/sleeps in time order, settling after each
       async def run(self, aw: Awaitable[T], limit_s: float = 86_400) -> T   # jump timer to timer until aw completes
       @property
       def pending(self) -> int                             # live timers + sleepers
   ```
   Timers kept in a heap ordered by `(when, seq)`; cancelled timers and cancelled sleepers are skipped. `now()` = start + elapsed virtual seconds.

9. **`src/stereo/events.py`**: frozen dataclasses `ReceiverEvent(target, kind, airplay_db=None)`, `HaCommand(kind, on=None, pct=None)`, `TimerEvent(kind: Literal["standby","record_auto_off","nightly"], zone: ZoneId | None = None)`, and `Event = ReceiverEvent | HaCommand | TimerEvent`. `__post_init__` checks shape: `airplay_db` present iff kind is `volume`; `on` required for `record_player`; `pct` required (finite, 0..100) for `record_volume`/`zone2_volume`; `zone` required iff kind is `standby`.

10. **Package files**: `src/stereo/__init__.py`, `src/stereo/amp/__init__.py`, `tests/conftest.py` (shared helpers: `software_root`, a `write_config` fixture that writes TOML from dicts and loads it).

## Tests

- `tests/test_config.py`
  - `test_option1_loads` / `test_option2_loads`: shipped files load; spot-check merged values (option1 main `airplay_input == "cd"` overriding common, zone2 untouched; option2 three targets, main `dvd`).
  - `test_include_merges_nested_tables_and_replaces_arrays`.
  - `test_include_cycle_rejected`, `test_include_missing_file`, `test_invalid_toml`, `test_missing_config_file`: `ConfigError` naming the file.
  - One rejection test per rule (parametrized, each asserting the dotted key appears in the message): zone driven twice; `cap_db <= min_db`; preset not a step multiple; floor not a step multiple; min/cap not step multiples; preset above -20 dB; `floor_db > min_db`; `zone2_offset_db` on a single-zone target; `zone2_offset_db` on outdoor; output with bare index (`hw:0,0`); `stereo_both` on outdoor; outdoor without `plug_entity`; outdoor with zones; outdoor missing `volume_*`; denon with `plug_entity`; denon without zones; duplicate zones on one target; duplicate keys; duplicate device ids; bad key pattern; bad device id; layout ports duplicate port; layout ports missing `network.address`; layout ports with a target `address`; layout nics missing target `address`/`interface`; layout nics duplicate address; unknown key (extra forbid); missing zone in `amp.zones`; empty targets; `nightly_reset` malformed.
  - `test_layout_nics_allows_shared_ports`: valid nics config with every port 7000.
  - `test_nightly_reset_empty_disables`, `test_zone_levels`: half-dB properties.
  - `test_zone_owner_and_target_lookup`.
  - `parse_env_file`: comments, blank lines, quotes, `export`, malformed line ignored; `Secrets.from_env`; `resolve_config_path` precedence; `.env.example` parses and lists every expected key.
- `tests/test_model.py`: `db_to_level`/`level_to_db` round trip; non-0.5 multiple raises.
- `tests/test_logs.py`: journal line format with `extra` fields (quoted when containing spaces); dev format has timestamp, DEBUG enabled for `stereo.*`, colour only on TTY; exception traceback appended; calling setup twice leaves one handler.
- `tests/test_clock.py`
  - Fake: `sleep` wakes only after `advance` reaches it; several sleepers wake in time order; `call_at`/`call_later` fire in order with ties in scheduling order; cancelled timer doesn't fire; cancelled sleeping task is skipped; `now()` advances with virtual time; a task that sleeps in a loop gets every wake within one `advance`; `run()` drives an awaitable through chained sleeps and returns its value; `run()` raises when the limit passes; `pending` counts live entries.
  - Real: `monotonic` increases, `now()` is aware, `call_later(0)` fires, `sleep(0)` returns.
- `tests/test_events.py`: valid instances; each shape rule rejects (volume without db, db on non-volume, record_player without `on`, pct out of range / NaN, standby without zone, zone on non-standby).
