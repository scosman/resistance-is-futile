---
status: complete
---

# Phase 2: Serial core

## Overview

The AVR-888 over its UART behind the `Amp` interface: the `stereo.serial` package (protocol codec, `DenonLink` on serialx, `SerialAmp`, `FakeDenon` with an in-process link and a pty server), the config for `amp.driver = "serial"`, the `make_amp` serial branch (`device = "fake"` for `--dev`), HA "Amp connected" and the device model, and an end-to-end app run on the serial fake. The shipped default stays `"ir"`. Tools, doctor serial checks and deploy are Phase 3.

## Steps

1. `pyproject.toml`: `serialx>=1.15.1,<2` (uv lock updated).
2. `src/stereo/serial/protocol.py` (pure): `INPUTS`, `CODE_TO_INPUT`, `TOP_DB`/zone ranges, `encode_power`, `encode_zone_power`, `encode_input`, `encode_level`, `encode_query`, the message dataclasses (`Power`, `ZonePower`, `Volume`, `Input`, `Mute`, `Unknown`) and `parse(line)`, per components/serial.md. `Z2CV…` parses as `Unknown`.
3. `src/stereo/serial/link.py`: `LinkDown`, the `Link` protocol, `DenonLink(device, clock, *, reopen_s, open_port=open_serialx)`: a supervisor task (open 9600 8N1 exclusive, read chunks, split on CR, 256-byte partial-line limit, on `OSError`/EOF drop the writer then close, `on_state(False)`, retry every `reopen_s`; open errors logged at info once per distinct error). `send` writes `cmd + "\r"` and drains; `LinkDown` when down or on a write error. Lines are delivered as latin-1 text (lossless, so tools can show the raw bytes).
4. `src/stereo/serial/fake.py`: `FakeDenon(clock, *, settle_s, echo_sets, standby_silent, ignore)` (zone switches remembered across standby, `PWON` wake burst and settle, queries, sets with echo, `knob`, `remote_power`, `mains`, `received`, `emit` listeners); `FakeLink(model, clock, *, latency_s)` (replies via `clock.call_later`, `unplug`/`replug`); `serve_pty(model)` → `PtyFake` (raw-mode pty master, `.path`, `.unplug()`, `.replug()`, `.close()`).
5. `src/stereo/serial/amp.py`: `SerialAmp(cfg, clock, callbacks, link)` implementing `Amp`: reported state, per-zone `_Field` want/done, the loop (link wait, full read, `PWON` + settle + read, per-zone fields in order, edge-triggered `PWSTANDBY`, keepalive), `_set` with confirm/query/retry, the reader (state update, ours vs external), amp-not-answering mode (`PW?` every 5 s, `PWON` when a zone wants on), Fix (read, then re-assert input and level of zones on) and Nightly (done at once), cap `SafetyError`. Deviation, commented: `adopt` confirms only the level (on and input keep their pending state), so a knob event during a power-on can't cancel the input still to send. A `PWON` we send also re-asserts the off state of zones desired off (the amp's power-on restores zones it had on).
6. `src/stereo/config.py`: `SerialConfig` (`device`, `settle_s`, `reply_timeout_s`, `min_gap_ms`, `retries`, `keepalive_s`, `reopen_s`, `z2_collect_ms`, validated); `AmpConfig.driver: Literal["ir", "serial"]`, `AmpConfig.serial`; `Config.ir: IrConfig | None` required for IR; `driver_inputs(amp, zone)`; airplay and record-player inputs checked against the active driver; under serial main `step == 1`, Zone 2 `step == 2`, and `min_db`/`cap_db` inside the protocol's range.
7. `src/stereo/amp/factory.py`: serial branch (`serial_link(cfg, clock)`: `FakeLink` on a `FakeDenon` for `device = "fake"`, else `DenonLink`; saved zones ignored).
8. `src/stereo/control/controller.py` (from the Phase 1 review): zones whose power was unknown at `start()` get the startup treatment once the amp first reports them (push desired = reported if fully known, standby timer if on and not the record player's), so a serial restart with the amp on still goes to standby; `on_amp_external` on a held zone adopts only into its last pushed (reported) desired state, or just the level target if nothing was pushed, never the policy's on/input. Added in implementation (`_level_guessed`): a zone's level target that was only the curve's bottom for want of anything better (nothing saved, believed level not exact) becomes the amp's first reported level.
9. `src/stereo/ha/bridge.py`: `Amp connected` (`amp_connected`, `stereo/amp_connected`, `on_amp_connection`); on each connect an empty retained payload clears the old `ir_connected` config and state topics; `DEVICE["model"]` from `amp.driver`. Golden discovery file regenerated.
10. `src/stereo/app.py`: `on_connection=bridge.on_amp_connection`; `App.fake_serial`.
11. `cli.py`/`doctor.py`: IR tools exit with a message when there is no `[ir]`; doctor skips the IR transport check when `amp.driver = "serial"` (Phase 3 adds the serial checks).
12. `tests/test_import_boundaries.py`: `stereo.serial` is an amp internal too.

## Tests

- `tests/serial/test_protocol.py`: `test_encode_main_levels`, `test_encode_zone2_levels`, `test_encode_power_input_query`, `test_parse_table`, `test_roundtrip_levels` (hypothesis), `test_inputs_cover_config`.
- `tests/serial/test_fake.py`: queries and echo, wake burst and settle, standby silence, knob/remote events, `ignore`, mains.
- `tests/serial/test_link.py` (Linux pty): `test_lines_split_across_reads`, `test_lf_and_nul_tolerated`, `test_overlong_line_dropped`, `test_unplug_reconnects` (re-pointed symlink), `test_missing_device_retries_quietly`, `test_exclusive_open`, `test_send_when_down_raises`; plus `SerialAmp` on `DenonLink` over `serve_pty` (startup read and a set).
- `tests/serial/test_amp.py` (FakeDenon + FakeLink + FakeClock): the scenario list in components/serial.md (startup read, standby startup, power-on order and settle, one-command jumps, coalescing, Zone 2 whole dB, knob/remote not fought and reported, power-on re-assert, off sequence and standby, unconfirmed set retries, differing echo, Fix, Nightly, link down/up, mains off/on, unsolicited `PWON`, cap), plus adopt during a power-on and `PWON` turning back on a zone desired off; `test_stateful` (hypothesis rule-based machine with the invariants in components/serial.md).
- `tests/test_config.py`: serial section defaults and bounds, `[ir]` optional only under serial, driver inputs, serial step and range rules.
- `tests/control/test_controller.py`: deferred startup arms standby and pushes the reported state; held record-player zone adopts the knob without taking policy input/power; held zone with nothing pushed only updates the level target.
- `tests/ha/test_bridge.py`: amp-connected topic, old entity cleared on connect, model per driver.
- `tests/test_app.py`: serial end to end (`device = "fake"`): play → power on, input, exact volume both zones; knob adopted (HA Record Volume follows while the record player plays); pause → standby; `fake_serial` exposed.
