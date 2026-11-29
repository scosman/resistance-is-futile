---
status: complete
---

# Implementation Plan: IR proof of concept

Specs: [functional_spec.md](functional_spec.md), [architecture.md](architecture.md), [components/](components/).

Two stages. **Build** (Phases 1–7) runs autonomously in the cloud VM with no hardware, no SSH, no DAC and no ESP32 flashing: every hardware dependency is faked, and the result is the complete tool set, firmware YAML and install scripts. **Live** (L1–L3, below) runs later with the user and the real hardware, and is not part of `/spec implement all`.

## Phases

- [x] Phase 1: Scaffold and config. uv project (Python 3.14, ruff, pytest, pytest-asyncio, hypothesis), `config.py` with `common.toml` / `option1.toml` / `option2.toml` and every validation rule, `.env.example`, `logs.py`, `clock.py` (real + fake virtual-time clock), `events.py`, git-ignored `.state/` and `.run/`.
- [x] Phase 2: IR package. `codec.py` (Denon 15-bit + Denon-K, encode/decode, Pronto import), `codes.py`, `transport.py` (`EsphomeTransport` against a stubbed client), `fake.py` (`FakeIrTransport`, `FakeDenonAmp`). Golden tests against the Pronto captures in `esphome/stereo-ir.yaml`.
- [x] Phase 3: Amp layer. `amp/model.py` (Level, LevelRange, states), `IrAmpDriver`, `AmpReconciler` (priority loop, debounce, chunking, round-robin, preset/floor anchors, Repair/Fix/Nightly jobs). Tests against the fakes, including transmit failures and settle.
- [x] Phase 4: Policy. `curve.py`, `store.py` (atomic JSON; MQTT mirror behind an interface), `scheduler.py`, `Controller` (ownership, record player, standby, nightly, startup), `outdoor.py`. Scenario tests from controller.md and hypothesis stateful safety tests.
- [x] Phase 5: Receivers. `shairport_conf.py` (golden files: layouts A/B, outdoor, audio path B `asound.conf`), `metadata.py` reader/parser, `supervisor.py` (including `ALSA_CONFIG_PATH` for audio path B), `tests/fake_shairport.py`.
- [x] Phase 6: HA, app wiring and CLI. `ha/mqtt.py` + `ha/bridge.py` (discovery, state, commands, LWT), `ha/rest.py`, `app.py`, CLI (`run [--dev]`, `status`, `ir send`, `ir test-volume`, `ir test-settle`, `ir decode`), `doctor.py`. An end-to-end test runs the whole app with fake transport, fake receivers and fake MQTT; `stereo run --dev` with `ir.transport = "fake"` works in the VM. Delete `software/tools/gen_denon_ir.py`.
- [ ] Phase 7: Firmware and install. `esphome/stereo-ir-thin.yaml`: the device config for current ESPHome (new `ota:` syntax) with the `send_raw` action and `non_blocking: false`, keeping the legacy switches and bench buttons but with no `web_server` (web UI disabled, per the user); validated with `esphome config` on the current release (`esphome/stereo-ir.yaml` stays on the 2023.6 syntax the device runs today). `install.sh` (pinned NQPTP 1.2.9 + shairport-sync 5.6.3 builds, Avahi/IPv6/resolved setup, uv, user, units), `systemd/stereo.service`, `systemd/nqptp-override.conf`, `proxmox/create-container.sh`, and `stereo_v2/software/README.md` (install and bring-up steps for L1). Install test: `install.sh --no-systemd` in `debian:trixie`, two dummy-backend instances start.
- [ ] **Phase 8: Backlog.** Review open backlog items with the user, then close or dismiss each through the standard phase flow.

**Stop before the live stage (user note, 2026-11-29):** integrate the work on branch `claude/jolly-brahmagupta-y32pid`, a USB IR blaster proposal. Fold it into this project (spec, plan and code), and test the USB transport before the ESP32 in the live stage (shairport-sync testing may still come first): USB is more reliable if it works. Not done by the Phase 1–7 run; plan it with the user.

## Live stage (with the user; not run by `/spec implement all`)

Run these together after the build, as `/spec task` or by hand:

- L1. Setup: user upgrades ESPHome on the Mac and flashes `stereo-ir-thin.yaml`, creates the container with `create-container.sh`, and runs `install.sh`. Agent works inside the container: `stereo doctor` until clean.
- L2. Test: `stereo ir test-volume` (press gap) and `stereo ir test-settle` (settle delay), write the measured values into config; bring up AirPlay on Option 1, layout A; run the manual validation checklist from the functional spec; try audio path B (ALSA multi, main on optical).
- L3. Tweak and decide: from the results, set Option 1 vs 2, audio path, network layout and timings in config; remove the bench buttons, `web_server` and legacy switches from the ESP32 config (device holds no codes); check HomeKit: the ESP32 exposes no entities (the `send_raw` action is not an entity), so only the intended `stereo` entities appear in HomeKit. If any ESP32 or debug entities show up, exclude them in the HA HomeKit Bridge filter. Update `stereo_v2/README.md`.
