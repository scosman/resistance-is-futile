---
status: draft
---

# Implementation Plan: IR proof of concept

Specs: [functional_spec.md](functional_spec.md), [architecture.md](architecture.md), [components/](components/). Phases 1–7 run in the cloud VM with no hardware; 8 onward need the real container, ESP32 and amp.

## Phases

- [ ] Phase 1: Scaffold and config. uv project (Python 3.14, ruff, pytest, pytest-asyncio, hypothesis), `config.py` with `common.toml` / `option1.toml` / `option2.toml` and every validation rule, `.env.example`, `logs.py`, `clock.py` (real + fake virtual-time clock), `events.py`, git-ignored `.state/` and `.run/`.
- [ ] Phase 2: IR package. `codec.py` (Denon 15-bit + Denon-K, encode/decode, Pronto import), `codes.py`, `transport.py` (`EsphomeTransport` against a stubbed client), `fake.py` (`FakeIrTransport`, `FakeDenonAmp`). Golden tests against the Pronto captures in `esphome/stereo-ir.yaml`.
- [ ] Phase 3: Amp layer. `amp/model.py` (Level, LevelRange, states), `IrAmpDriver`, `AmpReconciler` (priority loop, debounce, chunking, round-robin, preset/floor anchors, Repair/Fix/Nightly jobs). Tests against the fakes, including transmit failures and settle.
- [ ] Phase 4: Policy. `curve.py`, `store.py` (atomic JSON; MQTT mirror behind an interface), `scheduler.py`, `Controller` (ownership, record player, standby, nightly, startup), `outdoor.py`. Scenario tests from controller.md and hypothesis stateful safety tests.
- [ ] Phase 5: Receivers. `shairport_conf.py` (golden files: layouts A/B, outdoor, audio path B `asound.conf`), `metadata.py` reader/parser, `supervisor.py`, `tests/fake_shairport.py`.
- [ ] Phase 6: HA and app wiring. `ha/mqtt.py` + `ha/bridge.py` (discovery, state, commands, LWT), `ha/rest.py`, `app.py`, CLI (`run [--dev]`, `status`, `ir send`, `ir test-volume`, `ir decode`), `doctor.py`. An end-to-end test runs the whole app with fake transport, fake receivers and fake MQTT. Delete `software/tools/gen_denon_ir.py`.
- [ ] Phase 7: Firmware and install. `send_raw` action + `non_blocking: false` in `esphome/stereo-ir.yaml` (validated with current ESPHome; flashing needs the user's ESPHome upgrade), `install.sh` (pinned NQPTP 1.2.9 + shairport-sync 5.6.3 builds, Avahi/IPv6/resolved setup, uv, user, units), `systemd/stereo.service`, `systemd/nqptp-override.conf`, `proxmox/create-container.sh`. Install test: `install.sh --no-systemd` in `debian:trixie`, two dummy-backend instances start.
- [ ] Phase 8 (live, in the container): user creates the container and upgrades/flashes the ESP32; agent runs `install.sh`, `stereo doctor`, then `stereo ir test-volume` to find the press gap, adds and runs `stereo ir test-settle` (P3), sets measured values in config, and brings up AirPlay with Option 1, layout A. Then the manual validation checklist from the functional spec.
- [ ] Phase 9: Option 1 audio path B. ALSA `multi` output (`stereo_both`), main on optical; live test of sync and sound on both zones. Not the default config.
- [ ] Phase 10: Final decisions. From real testing, pick Option 1 vs 2, audio path, network layout and timings in config; remove the bench buttons, `web_server` and legacy switches from `esphome/stereo-ir.yaml` (device holds no codes); update `stereo_v2/README.md`.
