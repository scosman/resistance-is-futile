---
status: complete
---

# Implementation Plan: All speakers on the Denon

Specs: [`functional_spec.md`](functional_spec.md) (decisions D1–D18), [`architecture.md`](architecture.md), [`live_runbook.md`](live_runbook.md). All coding on the branch **`all-speakers-denon`** (D17). Do not deploy, restart the service or touch the container in the coding phases.

## Phases

- [x] Phase 1: **Protocol, model, fake, config.** `ZoneState.surround` / `ZoneDesired.surround`; `serial/protocol.py` (MS, CV, PSROOM EQ parse/encode, `SETTABLE_MODES`, `mode_reported`); `FakeDenon` mode rules (D, E, F, G, per-input modes, per-mode CV and Room EQ, `remote_mode`); config (`[amp.surround]`, `mode_timeout_s`, `cv_collect_ms`, the new rules); `config/all_denon.toml`; delete `option2.toml` and move its tests; tools' `describe_*`. Tests for all of it.
- [x] Phase 2: **Behaviour.** `SerialAmp` mode step (read after input change, confirm on the new mode, park before off), `_set` generalized, Fix amp settings; Controller Kitchen mechanism by config (surround vs Zone 2) and the main `surround` desire; HA "Main surround mode" sensor and goldens; HA "Outdoor volume" slider (Zone 2, like the indoor Volume slider; D13 as amended 2026-12-07); INFO log lines; end-to-end tests (`test_controller_serial.py`, `test_app.py`) on `all_denon.toml`; docs (`README.md`, `../README.md`, `BACKLOG.md`); check [`live_runbook.md`](live_runbook.md) against the built code and fix it.

## Live phase (with the user; not run by `/spec implement all`)

Commands and checklists: [`live_runbook.md`](live_runbook.md).

- [x] L1. Prep, Part A (rewire and amp menu, one basement trip), Part B (bench: mode-change gap, kitchen trim, per-mode / per-input checks; gate on the gap), Part C (the service end to end: Stereo, Kitchen switch, outdoor, record player, Fix, park, standby).
- [ ] L2. **Tune:** final kitchen trim, Room EQ, Zone 2 cap, `mode_timeout_s` into `config/all_denon.toml`; results in `../../../TEST_RESULTS.md`; nightly checked the next day. **2026-12-07:** L1 done (`../../../TEST_RESULTS.md`); the step 10 defect fixed in `60bf245`; tuned: kitchen trim -6 dB, Room EQ OFF, Zone 2 -47 to -9 dB, `standby_delay_s` 60, timeouts. Left: the nightly (2026-12-08).

## Deployment phase (after the live phase passes)

- [x] Phase 3: **Deploy and clean up.** *Split (2026-12-07): the coding agent does the code and docs below on the branch `all-speakers-denon` (no merge, no push, no container); after the commit the manager merges to `main`, pushes, and puts the container on `main` with `STEREO_CONFIG=config/all_denon.toml`.* `../AGENTS.md` config row (`config/all_denon.toml`, `live.toml` gone; the IR rollback note). Remove (D15): `outdoor.py`, `homebridge.py`, their app/CLI/doctor wiring (`HOMEBRIDGE_TOKEN`, the Homebridge REST check), `HomebridgeConfig` and `[homebridge]`, `kind = "outdoor"` and its target fields and shairport branch, their tests, `.env.example` / README token steps. Remove the rollback (D16): `option1.toml`, `live.toml` and the Zone 2 Kitchen mechanism (the tests on `option1.toml` move to `all_denon.toml`). `[amp.surround]` stays optional, because the IR rollback (`amp.driver = "ir"`) can't have it: without it the Kitchen switch has no effect (log it once at startup). Backlog item closed. The user's HomeKit / Homebridge tasks (runbook, last section): **done by the user 2026-12-07** (the 9 pm automation is now "pause at 8 pm"; the TP-Link plug renamed/removed). Also remove `HOMEBRIDGE_TOKEN` from `.env.example`.
