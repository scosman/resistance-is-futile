---
status: complete
---

# Phase 1: Standalone `irtx` package

## Overview

Build the standalone `irtx` Python package (uv, Python 3.14+) that sends raw IR through a Linux LIRC device with no `lircd`. It provides the backend-neutral model and `Transmitter` protocol, the shared shaping layer (flatten repeats/gaps, chunk at frame boundaries within a backend's capabilities), a fake backend, a `lirc` backend over a thin, fake-able device layer, a TOML code file holding the Denon codes already verified with ESPHome (converted from the Pronto strings in `esphome/stereo-ir.yaml`), the `irtx` CLI (`doctor`, `send`, `send-code`, `timing-test`), and host/LXC setup files. Everything is tested without hardware; an `rc-loopback` end-to-end test is included but skips when no loopback device is available.

Project root: `stereo_v2/software/irtx/` (src layout, `src/irtx/`). Tooling: `uv`, `pytest` + `pytest-cov`, `ruff` (lint + format), `mypy --strict`.

## Steps

1. **Project scaffold**: `stereo_v2/software/irtx/pyproject.toml` (hatchling, `requires-python = ">=3.14"`, no runtime deps, script `irtx = "irtx.cli:main"`, dev group: pytest, pytest-cov, ruff, mypy; ruff/mypy/pytest config incl. `loopback` marker), `.python-version` = 3.14, short `README.md` (usage, checks, deploy pointers).

2. **`irtx/model.py`** (frozen dataclasses, validated in `__post_init__`, lists normalised to tuples):
   - `IrFrame(carrier_hz: int, timings: tuple[int, ...], duty_cycle: int | None = None)`: carrier ≥ 0 (0 = unmodulated), duty 1..99 or None, timings non-empty, positive ints, odd length (starts and ends with a pulse). `duration_us` property.
   - `IrSequence(frames: tuple[IrFrame, ...], repeat: int = 1, gap_ms: float = 0)`: the frame list is sent `repeat` times (total, ≥ 1); `gap_ms` of silence separates every adjacent pair of frames (within and across repetitions). `gap_us`, `frame_count`, `expected_duration_us` properties. A sequence with more than one emitted frame must have `gap_ms > 0`.
   - `Emitters` enum: `ONE=1`, `TWO=2`, `BOTH=3` (value = LIRC transmitter mask), `parse("1"|"2"|"both")`.
   - `Capabilities(max_timings: int, max_send_duration_us: int | None, max_space_us: int | None, carrier_range_hz: tuple[int, int], supports_unmodulated: bool, supports_duty_cycle: bool, emitter_count: int, emitter_selection: bool, blocking_send: bool)`.
   - `HealthCheck(name, status: CheckStatus(OK|WARN|FAIL), detail)`, `Health(checks)` with `ok` (no FAIL).
   - `SendResult(chunks: int, expected_s: float, elapsed_s: float)`.
   - Errors: `TransmitterError`, `UnsupportedSequenceError(TransmitterError)`.

3. **`irtx/transmitter.py`**: `Transmitter` Protocol (`capabilities() -> Capabilities`, `health() -> Health`, `send(seq: IrSequence) -> SendResult`).

4. **`irtx/shaping.py`**:
   - `Chunk(carrier_hz, duty_cycle, timings, gap_after_us)` (`timings` odd length; `gap_after_us` = software delay after it, 0 for the last).
   - `plan_chunks(seq, caps) -> list[Chunk]`: validate every frame against caps (carrier in range or 0 with unmodulated support, duty only if supported, frame ≤ max_timings, frame ≤ max_send_duration_us, internal spaces ≤ max_space_us) raising `UnsupportedSequenceError`; then greedily append frames to the current chunk (frame timings joined by a gap space) while carrier/duty match, the gap ≤ max_space_us, the timing count stays ≤ max_timings and duration ≤ max_send_duration_us; otherwise close the chunk with `gap_after_us = gap` and start a new one. Never splits a frame.
   - `transmit(seq, caps, emit, *, sleep=time.sleep, clock=time.monotonic) -> SendResult`: plans chunks, calls `emit(chunk)` for each, sleeps `gap_after_us`, and also sleeps the chunk duration when `caps.blocking_send` is False; measures elapsed time.

5. **`irtx/backends/lirc_device.py`**: constants from `linux/lirc.h` (ioctl numbers via `_IOR/_IOW` encoding, `LIRC_MODE_PULSE`, `LIRC_CAN_*` feature bits); `SysIO` Protocol (`open`, `close`, `ioctl(fd, request, buf: bytearray) -> int`, `write`) with `OsSysIO` default (`os.open`, `fcntl.ioctl(..., mutate_flag=True)`, `os.write`); `LircDevice(path, io)` with `open/close/__enter__/__exit__`, `get_features`, `get_send_mode`, `set_send_mode`, `set_send_carrier`, `set_send_duty_cycle`, `set_transmitter_mask -> int` (returns the kernel's positive "emitter count" answer for out-of-range masks), `count_emitters`, `write_pulses(timings)` (packs native uint32, checks full write). `OSError` wrapped as `TransmitterError` with the path and errno text.

6. **`irtx/backends/lirc.py`**:
   - `LircSettings(device: str | None, emitters, max_timings=1023, max_send_duration_us=500_000, max_space_us=None, carrier_range_hz=(20_000, 100_000))` defaults from the kernel's lirc limits (LIRCBUF_SIZE 1024 values, odd; IR_MAX_DURATION 500 ms per write); phase 2 tunes them via config.
   - `resolve_device_path(configured, dev_root="/dev", io)`: explicit path as-is; otherwise `/dev/lirc-mce` if present, else first `/dev/lirc[0-9]*` whose features include `CAN_SEND_PULSE`; `TransmitterError` if none.
   - `LircTransmitter(settings, io=OsSysIO(), sysfs_root="/sys")`: lazy open; `capabilities()` from device features + settings (emitter count probed via mask when mask is settable); `send()` = `shaping.transmit` with an emit that sets send mode and emitter mask once per send, carrier/duty only when they change, then writes; `health()` checks: device present (and symlink target), `mceusb` module loaded (`/sys/module/mceusb`, WARN if absent), read/write permission, open succeeds, features (send pulse = FAIL if missing; carrier/duty/mask reported), configured emitter within emitter count. `close()` and context manager.

7. **`irtx/backends/fake.py`**: `FakeTransmitter(caps=DEFAULT_FAKE_CAPS, health=...)` runs the shared `transmit` on a virtual clock (no real sleeping), records `sent: list[IrSequence]` and `chunks: list[Chunk]`; `describe(seq, codes=None) -> str` renders a sequence (repeat, gap, per-frame carrier/timing count/duration, and the matching code name when the frame equals a known code).

8. **`irtx/backends/__init__.py`**: `make_transmitter(config, emitters=None) -> Transmitter` for `lirc` and `fake`; `esphome` raises `TransmitterError` explaining it is provided by the main plan.

9. **`irtx/codes.py`**: `load_codes(path) -> dict[str, IrFrame]` (TOML: one table per code with `carrier_hz`, `timings`, optional `duty_cycle`; validation errors name the code), `save_codes(path, codes)` (deterministic writer, timings wrapped), `frame_from_pronto(text) -> IrFrame` (learned-raw Pronto `0000` only; carrier and unit time from the frequency word; drops the trailing lead-out space so the frame ends with a pulse), `bundled_codes_path()`.

10. **`src/irtx/codes/denon_avr888.toml`**: generated once with `frame_from_pronto` from the ESPHome-verified Pronto codes in `esphome/stereo-ir.yaml`: `power_on`, `power_off`, `input_phono`, `input_aux`, `zone2_on`, `zone2_off`, `volume_up`, `volume_down`. Header comment records the source.

11. **`irtx/config.py`**: `Config(transmitter="lirc", codes: Path | None, lirc: LircSettings)`; `load_config(path | None, env)` reads TOML `[ir]` (`transmitter`, `codes`) and `[ir.lirc]` (`device`, `emitters`, `max_timings`, `max_send_duration_us`, `max_space_us`, `carrier_min_hz`, `carrier_max_hz`); path from `--config`, else `IRTX_CONFIG`, else defaults. Unknown keys and bad values raise `ConfigError`.

12. **`irtx/timing_test.py`**: `Pattern` (`up`, `down`, `reverse`), `build_timing_sequence(pattern, count, gap_ms, up, down) -> IrSequence` (up/down: `count` presses; reverse: `count` cycles of 3 up + 1 down, one sequence so the hardware times it where caps allow), `expected_steps(pattern, count) -> int`, `format_expectation(start_db, steps, step_db)`.

13. **`irtx/cli.py`** (argparse; global `--config`, `--transmitter {lirc,fake,esphome}`, `--device`, `--emitter {1,2,both}`, `--codes`):
    - `doctor`: prints each health check and the capabilities; exit 1 on any FAIL.
    - `send --raw "<timings>" [--carrier HZ] [--duty PCT] [--repeat N] [--gap MS]`: timings separated by spaces/commas, optional `+`/`-` signs.
    - `send-code NAME [--repeat N] [--gap MS]`: unknown names list the available codes.
    - `timing-test --gap MS [--up CODE] [--down CODE] [--pattern up|down|reverse] [--count N] [--start DB] [--step DB]`: prints the plan (presses, chunks, expected duration), sends, prints elapsed time and the expected end point.
    - Fake backend prints `describe()` of what was sent. Errors print `irtx: error: ...` and exit 1 (2 for usage).

14. **Deploy files** under `stereo_v2/software/irtx/deploy/`:
    - `host/modules-load.d/mceusb.conf`, `host/udev/70-irtx-mce.rules` (`SUBSYSTEM=="lirc"`, `ATTRS{idVendor}=="0471"`, `ATTRS{idProduct}=="0815"` → `SYMLINK+="lirc-mce"`, mode for the unprivileged container), `host/install-host.sh` (idempotent install + reload + trigger).
    - `lxc/lirc-passthrough.sh CTID [DEVICE]`: resolves the device's major:minor and idempotently adds `lxc.cgroup2.devices.allow` + `lxc.mount.entry` to `/etc/pve/lxc/CTID.conf` (for the main plan's container script to call).
    - `container/setup.sh`: `apt-get install -y v4l-utils`.
    - `README.md`: host, LXC and container steps, manual `ir-ctl` checks.

## Tests

- `test_model.py`: frame validation (empty, even length, non-positive, bad carrier/duty), list → tuple normalisation, sequence repeat/gap validation, durations, `Emitters.parse`, `Health.ok`.
- `test_shaping.py`: single frame → one chunk; repeats/gaps flattened into one chunk with gap spaces; split at `max_timings`, `max_send_duration_us`, `max_space_us` and carrier changes, never mid-frame; oversize frame / bad carrier / unmodulated unsupported / duty unsupported raise; `transmit` sleeps the inter-chunk gaps, sleeps chunk duration only for non-blocking backends, reports expected and elapsed time.
- `test_lirc_device.py`: ioctl numbers match `linux/lirc.h` values; each call issues the right request and packed value against a fake kernel; `write_pulses` packs uint32; short write and `OSError` raise `TransmitterError`.
- `test_lirc_backend.py` (fake kernel `SysIO` + temp sysfs/dev trees): send sets mode, mask, carrier then writes the planned buffers; carrier set only on change; emitter selection mask; emitter beyond count raises; capabilities from features; device resolution (explicit, symlink, scan fallback, none); health checks OK/WARN/FAIL cases.
- `test_contract.py`: parametrized over fake and lirc-with-fake-kernel: capabilities sane, health ok, simple send returns a `SendResult` with the expected duration, repeated sequence chunks respect caps and reassemble to the flattened timings, unsupported sequences raise `UnsupportedSequenceError`.
- `test_fake.py`: records sequences and chunks, virtual clock, `describe` with and without code names.
- `test_codes.py`: load/save round trip, validation errors name the code, Pronto conversion (carrier, unit scaling, trailing space dropped, non-raw Pronto rejected), bundled Denon file loads and has the expected names, odd-length frames at ~38 kHz.
- `test_config.py`: defaults, full TOML, env var path, unknown keys / bad values raise.
- `test_timing_test.py`: sequences per pattern, expected steps, end-point formatting.
- `test_cli.py`: parsing of raw timings, each subcommand against the fake backend (output and exit codes), unknown code lists names, doctor exit code on FAIL, esphome backend error, config + flag overrides.
- `test_loopback.py` (marker `loopback`): end-to-end send/receive on an `rc-loopback` LIRC device; skipped when none is accessible.
