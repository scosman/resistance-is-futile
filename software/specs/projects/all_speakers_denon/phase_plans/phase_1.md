---
status: complete
---

# Phase 1: Protocol, model, fake, config

## Overview

The foundations for the surround-mode Kitchen switch and the outdoor Zone 2 target, with no
behaviour change in the service yet (Phase 2 wires `SerialAmp` and the Controller):

- the model carries a surround mode (`ZoneState.surround`, `ZoneDesired.surround`);
- the protocol parses and encodes `MS`, `CV` and `PSROOM EQ`;
- `FakeDenon` models the amp's mode rules (protocol rules B–G, per-input modes, per-mode channel
  levels and Room EQ, a mode change at the amp);
- config gets `[amp.surround]`, `amp.serial.mode_timeout_s` / `cv_collect_ms` and the new rules;
- the new live config `config/all_denon.toml`; `option2.toml` goes and its tests move;
- the bench tools describe the new lines and the mode.

## Steps

1. `src/stereo/amp/model.py`: `ZoneState.surround: str | None = None` (the reported mode, main
   only) and `ZoneDesired.surround: str | None = None` (the mode to send; None = no mode
   control). Defaults keep every constructor and `store.py` unchanged.

2. `src/stereo/serial/protocol.py`:
   - `SETTABLE_MODES` (the v5.4.0 MS command table), `_REPORTED_AS = {"7CH STEREO": {"7CH
     STEREO", "5CH STEREO"}}`, `CHANNELS = ("FL", "FR", "C", "SW", "SL", "SR", "SBL", "SBR")`,
     `ROOM_EQ = ("AUDYSSEY", "BYP.LR", "FLAT", "MANUAL", "OFF")`, `CHANNEL_RANGE = (-24, 24)`,
     `ROOM_EQ_QUERY = "PSROOM EQ: ?"`.
   - `mode_reported(want: str, reported: str | None) -> bool`.
   - Messages `SurroundMode(name)`, `ChannelLevel(channel, level: Level | None)`,
     `RoomEq(value)`; added to `Message`. `Query` adds `"MS"`, `"CV"`.
   - `encode_mode(name)` (ValueError if not settable), `encode_channel_level(channel, level)`
     (`CV<ch> <nn>` + `5` for a half step; ValueError for an unknown channel or outside
     `CHANNEL_RANGE`), `encode_room_eq(value)` (ValueError if not in `ROOM_EQ`).
   - `parse`: `MSQUICK…` → Unknown, other `MS<x>` → `SurroundMode(x)`;
     `CV(SBL|SBR|SB|FL|FR|SL|SR|SW|C) (\d\d)(5?)` → `ChannelLevel` (`SW 00` → None; a level
     outside `CHANNEL_RANGE` or any other `CV…` such as `CVEND` → Unknown);
     `PSROOM EQ:(.+)` → `RoomEq(stripped)`. `Z2CV…` stays Unknown.

3. `src/stereo/serial/fake.py`:
   - `FakeZone` gets `modes: dict[str, str]` (input code → set mode name, default `"STEREO"`),
     `sb_zone2: bool = True`, `levels: dict[str, dict[str, Level | None]]` (reported mode →
     channel → level, default 0), `room_eq: dict[str, str]` (reported mode → value, default
     `"AUDYSSEY"`). Only main's are used.
   - Helpers on `FakeDenon`: `mode` (main's set mode for its current input), `reported_mode`
     (`7CH STEREO` → `5CH STEREO` with `sb_zone2`), `channel_level(ch)`, `_cv_burst()` (the
     lines `CVFL`, `CVFR`, `CVC`, `CVSW`, `CVSL`, `CVSR`, plus `CVSBL`/`CVSBR` without
     `sb_zone2`; `50` for a channel the mode doesn't use: `STEREO`, `DIRECT`, `PURE DIRECT` use
     FL, FR, SW only), `_change_mode(new)` (stores the mode for the current input; lines
     `MS<old>`, `MS<new>`, burst; same mode → `MS<mode>` only).
   - `_command`: `MS?` → `MS<reported>`; `CV?` → the burst; `PSROOM EQ: ?` →
     `PSROOM EQ:<v>`; `MS<settable>` → `_change_mode`; `CV<ch> <nn>` on a channel the mode
     uses → store and echo (no echo for the current value); `PSROOM EQ:<v>` → store, echo.
     Mode, CV and Room EQ sets are ignored while main is off. `SI…` on main: echo, then if the
     new input's mode differs, `MS<new>` + burst (rule D), else nothing (rule E).
   - `remote_mode(name)`: the same mode change, emitted as lines (main on only).
     `remote_input(MAIN, …)` also emits the rule-D lines.

4. `src/stereo/config.py`:
   - `SurroundModeConfig(levels_db: dict[str, float] = {}, room_eq: Literal[...] | None = None)`
     with a validator (channel in `CHANNELS`, -12..+12 dB, 0.5 dB steps) and a `levels`
     property (channel → `Level`).
   - `SurroundConfig(kitchen_on: str, kitchen_off: str, modes: dict[str, SurroundModeConfig] =
     {})`: both in `SETTABLE_MODES`, different, mode keys must be `kitchen_on` or
     `kitchen_off`.
   - `AmpConfig.surround: SurroundConfig | None = None`; `amp.surround` requires
     `driver = "serial"`.
   - `SerialConfig.mode_timeout_s: float > 0 = 3.0`, `cv_collect_ms: int > 0 = 300`.
   - `Config._check_targets`, with `amp.surround`: no target drives both zones
     (`targets[i].zones`), `record_player.zones` without `zone2`.

5. `config/all_denon.toml` as in the architecture. `config/common.toml`: comments no longer
   name `option2.toml`. Delete `config/option2.toml`; `README.md`'s config row names
   `all_denon.toml` (the rest of the docs is Phase 2).

6. `src/stereo/serial/tools.py`: `describe_message` for `SurroundMode` (`mode 5CH STEREO`),
   `ChannelLevel` (`channel SL -6.0 dB`, `channel SW off`), `RoomEq` (`room eq OFF`);
   `describe_zone` appends the mode when known; `describe_fake` prints main's mode.

7. Tests that used `option2.toml` move to the per-zone layout of `all_denon.toml`: a
   `per_zone_data` fixture in `tests/conftest.py` (all_denon without `[amp.surround]`, on IR,
   as the IR-based rigs need) replaces `option2_data`; `tests/control/test_controller.py`,
   `tests/control/test_controller_properties.py`, `tests/receivers/test_shairport_conf.py`
   (new golden `all_denon_stereo_nics.conf` replaces `option2_front_room_nics.conf`),
   `tests/test_config.py`, `tests/serial/test_protocol.py`.

## Tests

- `tests/serial/test_protocol.py`
  - parse table: `MSSTEREO`, `MS5CH STEREO`, `MS7CH STEREO`, `MSQUICK0` (Unknown), `MS`
    (Unknown); `CVFL 50`, `CVSL 38`, `CVSL 445` (half step), `CVSW 00` (None), `CVSBL 50`,
    `CVSB 50`, `CVC 62`, `CVEND` / `CVFL 99` / `CVFL UP` (Unknown); `PSROOM EQ:OFF`,
    `PSROOM EQ:AUDYSSEY`; `Z2CVFL 50` still Unknown.
  - encode: modes (`MS7CH STEREO`, `MSSTEREO`), unsettable mode raises (`5CH STEREO`);
    channel levels (`-12 dB → CVSL 38`, `-5.5 dB → CVSL 445`, `0 → CVFL 50`,
    `+12 → CVFR 62`, `+0.5 → CVC 505`), out of range / unknown channel raise; room EQ and its
    query; `MS?`, `CV?`.
  - property: every channel level round-trips through `parse`.
  - `mode_reported`: 7CH STEREO accepts 5CH/7CH; STEREO only STEREO; None → False.
  - `test_inputs_cover_config` on `all_denon.toml`.
- `tests/serial/test_fake_denon.py`
  - `MS?` answers the reported mode (`5CH STEREO` with `sb_zone2`, `7CH STEREO` without).
  - mode change: old line, new line, CV burst with `50` for unused channels (rule G, B, C);
    same mode: one line, no burst (rule F); unsettable mode ignored; ignored while main off and
    during the settle.
  - input change: per-input mode recalled with `MS<new>` + burst (rule D); same mode → echo
    only (rule E); `remote_input` emits the same.
  - per-mode CV: a set is stored for the current mode only, echoed, a same-value set not
    echoed, a set on an unused channel ignored; `CV?` returns the burst.
  - Room EQ: query, set, echo, per mode.
  - `remote_mode` emits the change lines; nothing while main is off.
- `tests/test_config.py`
  - `all_denon.toml` loads (targets, inputs, Zone 2 cap -12, surround modes and levels, record
    player main only); shipped-config lists use it instead of `option2.toml`.
  - serial defaults include `mode_timeout_s`, `cv_collect_ms`.
  - rules (on the all_denon data): surround with IR; unknown mode name; same on/off; bad mode
    key; bad channel; off-step dB; out-of-range dB; bad Room EQ; a target driving both zones;
    record player on zone2; `mode_timeout_s` / `cv_collect_ms` zero.
  - moved: lookups, nics layout, a zone driven twice on the per-zone layout.
- `tests/serial/test_serial_tools.py`: `describe_message` for the three new messages,
  `describe_zone` with a mode, `describe_fake` with main's mode.
- `tests/receivers/test_shairport_conf.py`: layout B golden on `all_denon.toml`'s "Stereo"
  (`DEV=1`), and a ports golden for its "Outdoor Speakers" (`DEV=0`).
- `tests/test_model.py`: `ZoneState` / `ZoneDesired` default `surround` to None.
