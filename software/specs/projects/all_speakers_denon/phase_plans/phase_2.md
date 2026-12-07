---
status: complete
---

# Phase 2: Behaviour

## Overview

Wire the Phase 1 foundations into the running service: `SerialAmp` sends and confirms main's
surround mode (edge-triggered, read after every input change and power-on, the park mode before
main goes off) and Fix applies the per-mode amp settings; the Controller picks the Kitchen
switch mechanism from config (surround mode with `[amp.surround]`, Zone 2 without) and fills
main's `surround` desire; HA gets the "Main surround mode" sensor and, by the user's design
addition of 2026-12-07 (D13 amended), an "Outdoor volume" slider for Zone 2 that mirrors the
indoor Volume slider. End-to-end tests run on `all_denon.toml`; docs and the live runbook are
checked against the code.

The spec docs (functional spec D13 / HA / out of scope, architecture Controller / HA bridge /
test table, live runbook Part C, implementation plan Phase 2) are updated first for the slider.

## Steps

1. `src/stereo/serial/amp.py`:
   - `_ZoneWant`: `surround: _Field[str]`, `surround_stale: bool` (read `MS?` before deciding),
     `surround_reason: str` (for the INFO log: `switch`, `input`, `power-on`, `fix`; `park`
     comes from the desired-off path).
   - `_record`: `w.surround.want = d.surround`; the power-on reset also clears
     `w.surround.done`, sets `surround_stale` and the reason `power-on`; a changed `surround`
     alone sets the reason `switch`.
   - `_apply`: `SurroundMode` → `_update_zone(MAIN, surround=name)`, return None (never
     `on_external`, D8); `ChannelLevel`, `RoomEq` → DEBUG log only.
   - `_MAIN_READ` adds `("MS", SurroundMode)`; `describe()` appends main's mode.
   - The mode step `_surround_step(reason) -> bool` (main only): stale → `MS?`; reported
     differs (`mode_reported`) → `_set_surround`; else mark done. Desired on: after the level.
     Desired off: after the resume level and before `ZMOFF`, only while the zone is on and its
     off is pending (`park`); otherwise marked done. A zone switched off at the amp marks it
     done (nothing sent to a zone that is off).
   - `_set_input` on main: `surround.done = None`, stale, reason `input` (rule D / E).
   - `_set` generalized: `_set(zone, f, value, cmd, matches, reports, query, *, timeout_s)`;
     `_set_zone(zone, f, value, cmd, kind)` builds today's arguments for power/input/level.
   - `_set_surround(mode, reason)`: INFO `"surround mode" {zone, mode, reason}`, then `_set`
     with the new-mode matcher (the old-mode line first does not confirm, rule G),
     `mode_timeout_s`, `MS?` as the query.
   - Fix: `_FixRun.settings`; in `_pass`, after the zone steps and before standby, a read Fix
     without its settings runs `_apply_settings(run)`; `_finish_jobs` needs `run.settings`;
     `_fix_open` counts main's pending mode. `_apply_settings`: skipped without
     `[amp.surround]` or unless main is on and desired on (INFO "amp settings need main on"
     when main is off); for the other mode, then the desired one: the mode if needed, `CV?`
     (collect, `cv_collect_ms`) and each configured channel that differs (echo, else one `CV?`
     re-check, then WARNING), `PSROOM EQ: ?` and the Room EQ if it differs (echo, else
     WARNING); INFO `"amp settings" {mode, sent}` per mode; then `surround.done` = the desired
     mode if reported, else None (the normal step retries). Absent amp mid-way: stop.
2. `src/stereo/serial/fake.py`: rule D lines (`MS<new>` + CV burst after `SI…`) only while main
   is on (as MS / CV / Room EQ sets); docstring states the assumption. `remote_input` the same.
3. `src/stereo/config.py`: `Config.zone2_volume_slider` property (Zone 2's target drives only
   Zone 2).
4. `src/stereo/control/controller.py`:
   - `self._surround = cfg.amp.surround`, `self._kitchen_zone` (MAIN with surround, else
     ZONE2) replaces `KITCHEN` in `_track_session` and the `session_end` arming.
   - `_start_playing`, `_record_start`: skip Zone 2 for the switch only without surround.
   - `_kitchen_start` / `_kitchen_off`: the surround mechanism sets the switch, unholds main if
     owned; `_kitchen_off` arms `session_end` if main's target isn't playing. The Zone 2
     mechanism unchanged.
   - `_desired(MAIN)` with surround: owned → `kitchen_on` / `kitchen_off` by the switch; not
     owned → `kitchen_on` (park, D9). Zone 2 and no surround: None.
   - `zone2_volume` command: like `volume` on Zone 2 when `cfg.zone2_volume_slider`, else
     logged and ignored. `ControllerStatus.zone2_volume_pct`.
   - Module docstring: both Kitchen mechanisms and the outdoor slider.
5. `src/stereo/ha/bridge.py`: sensor `main_surround` (`stereo/main/surround`); number
   `outdoor_volume` ("Outdoor volume", `stereo/cmd/outdoor_volume`, `stereo/zone2/pct`) only
   when `cfg.zone2_volume_slider`; state payloads; `parse_command`; subscribe when present.
6. Goldens: regenerate `tests/ha/golden/discovery_option1.json`, add
   `tests/ha/golden/discovery_all_denon.json`.
7. Docs: `README.md` (configs, audio paths, Kitchen switch mechanism, amp settings and Fix,
   tuning D6, HA entities incl. the outdoor slider, log lines), `../README.md` (current
   direction), `BACKLOG.md` (item points to this project), `live_runbook.md` checked against
   the code (commands, log lines, entity names).

## Tests

- `tests/serial/test_amp.py` (READ gains `MS?`; existing expectations updated):
  - mode sent after on / input / level on a power-on; `MS?` after an input change: rule D
    (input recalls the right mode → no `MS` set) and rule E / differing mode (one set);
  - the old-mode line does not confirm (fake that sends only the old line → query → retry →
    warning);
  - mode timeout → query → retry → "set not confirmed";
  - park mode before `ZMOFF`, only if it differs; zone already off → nothing; desired off
    without surround control → unchanged;
  - an external mode change: not undone, no `on_external`, state updated;
  - Kitchen toggle while on: one `MS` set; CV burst ignored (no external);
  - Fix applies both modes' settings in order (other, then desired), skips equal values, ends in
    the desired mode; skipped with main off (INFO); Fix done only after settings; no surround
    config → no settings; a channel with no echo → re-check → WARNING;
  - `describe` with the mode; INFO `surround mode` reasons.
- `tests/serial/test_fake_denon.py`: no rule-D lines on an input change while main is off.
- `tests/serial/test_amp_properties.py`: a config with `[amp.surround]`; desired main carries a
  random mode of the two; `remote_mode` op; after quiescence, main on and desired on with the
  mode current → the fake's mode `mode_reported` the desired one.
- `tests/serial/test_controller_serial.py`: a stack on `all_denon.toml`: AirPlay start →
  `SIDVD`, mode 5CH; Kitchen off/on → `MSSTEREO` / `MS7CH STEREO`, Zone 2 untouched; record
  player → `SIPHONO` with `MS?` re-read; release → park `MS7CH STEREO` then `ZMOFF`; outdoor
  alone → `PWON`, `Z2ON`, `Z2CD`, level, later `Z2OFF` + `PWSTANDBY`; outdoor slider moves
  Zone 2 only, AirPlay volume takes over; toggle while held (restart with main on) unholds
  main; desired `surround` for main (owned on/off, record player, released → park); session
  reset rules with main as the kitchen zone. Existing tests' reads gain `MS?`.
- `tests/control/test_controller.py` (IR, `option1.toml` / per-zone): `zone2_volume` ignored on
  `option1.toml`; on the per-zone layout it moves Zone 2 while outdoor plays, idle sends
  nothing, the next AirPlay volume takes over, `zone2_volume_pct` follows.
- `tests/ha/test_bridge.py`: the new sensor's discovery and state (known / unknown); the
  outdoor slider discovered only on `all_denon.toml`, its state, its command (valid,
  out-of-range, not a number), not subscribed on `option1.toml`; goldens for both configs.
- `tests/test_config.py`: `zone2_volume_slider` true on `all_denon.toml`, false on
  `option1.toml`.
- `tests/test_app.py`: app end-to-end on the fake serial amp with `all_denon.toml`: both
  receivers' configs render (`DEV=1`, `DEV=0`), HA sees the new sensor and slider, the outdoor
  slider command reaches Zone 2.
