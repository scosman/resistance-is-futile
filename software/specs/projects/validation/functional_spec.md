---
status: complete
---

> **PARKED (2026-11-29):** superseded by `../ir_poc/` (IR-based proof of concept). Kept for the RS-232 path later. Do not implement unless the user asks.

# Functional Spec: Validation (proof of concept)

Goal: prove, before buying RS-232 hardware, that the software stack can deliver the UX goals in `project_overview.md`. Output is a go/no-go report plus working code that seeds the real software.

## Deliverables

1. **Research report** (`research/`): answers to every research question below, each with sources and a verdict (works / works with caveat / blocked).
2. **Fake Denon** (`fake_denon/`): a program that emulates the AVR-888 serial protocol on a virtual serial port (pty), keeps state, and logs every command.
3. **Control logic**: start/stop → power, AirPlay volume → exact Denon volume, Zone 2 on/off, implemented the way production will run it (Home Assistant automations + Denon RS-232 integration), plus any small helper code.
4. **Automated end-to-end test**: a real shairport-sync receives a stream from a scripted AirPlay sender; the chain drives the fake Denon; assertions on the fake's state.
5. **Manual test checklist** (last phase): the steps that need an iPhone, Siri, the Home app or the real amp.
6. **Go/no-go summary** (`RESULTS.md`): one row per validation, with evidence.

## Research questions (phase 1, web)

- R1 shairport-sync AirPlay 2: Home app / Siri targeting status; MQTT topics and events for play start/stop/pause and volume (format, retained?); active-state timeout behaviour; ignore_volume_control while still reporting volume; multiple instances (for a later "Patio"); holding playback until a hook finishes (P2).
- R2 What audio format Apple Music sends over AirPlay 2 today (AAC vs ALAC 44.1/48k), and how to see it in shairport-sync logs.
- R3 AirPlay 2 volume ownership: does the receiver keep its own volume across sessions, or does the sender push its stored level at session start? How do "Siri, set volume to 80" and "turn it up" reach the receiver?
- R4 Denon protocol (AVR-888 / AVR-2308CI v5.4.0): PW (on/standby, from standby), MV (absolute values, 0.5 dB steps, range, max), SI (inputs), Z2 (on/off, volume, source), response timing, unsolicited status messages, power-on delay before accepting commands.
- R5 AVR-888 Zone 2: can it play a digital (optical) source? If not, which analog inputs can feed it.
- R6 Home Assistant Denon RS-232 integration: supported models (AVR-2308CI), absolute `volume_set` vs steps, Zone 2 entity, reconnect behaviour after USB re-plug or amp power loss, state after HA restart.
- R7 Debian/Proxmox audio out on MacBookPro14,3: USB S/PDIF DAC (class compliant, plan A), CS8409 headphone jack (plan B), Radeon HDMI audio (plan C); passing a USB audio device into an LXC container.

## Behaviour to implement and test

- **Power on**: when AirPlay playback starts (active start), turn the main zone on (`PWON`/`ZMON`), select the configured input, then apply volume.
- **Power off after delay**: standby only once playback has been paused or stopped for 5+ minutes (configurable). Resuming within the window cancels it.
- **Volume**: AirPlay volume (-30..0 dB, -144 = mute) maps to a Denon dB value through a curve with a hard cap (default cap: -20 dB, configurable). Absolute set only; never step relative to a guessed level. Rate-limit/debounce bursts.
- **Volume ownership**: implement per R3 findings (if the sender pushes volume at session start, apply it on start; if the receiver owns volume, persist it and re-apply on power-on).
- **Zone 2**: a switch to turn Zone 2 on/off; P2 Zone 2 volume.
- **Recovery**: after restart of shairport-sync, HA, MQTT broker, the fake Denon (simulating amp power loss) or serial re-open, the next play/volume event works with no manual action, and no stale state causes a wrong volume.
- **Safety**: no command can set volume above the cap; malformed or missing volume never results in max volume.

## Out of scope

Knob/remote sync, input-conflict handling, HA status dashboard (P3), "Patio" AirPlay speaker (later), real hardware wiring.
