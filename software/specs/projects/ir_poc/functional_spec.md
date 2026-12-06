---
status: complete
---

# Functional Spec: IR proof of concept

Goal: a working AirPlay 2 system for the Denon AVR-888 (main zone + Zone 2) and the outdoor vintage amp, controlled over IR and a smart plug, with no case opening. Built from small, recombinable components so ideas can be tried over time. See `project_overview.md` for decisions; research in `../../../../docs/research/` (`ir_volume.md`, `ux_stack.md`).

## UX goals

- "Hey Siri, play X on the stereo" works (Home room "Stereo"; manual setup).
- Control from the iPhone Music app AirPlay picker; iPhone volume buttons and Siri ("set volume to 80", "turn it up") change the real amp volume. No guessing: the software always knows the amp's level.
- Amp turns on when music starts and goes to standby only after 5+ minutes paused/stopped.
- Recovers from reboots (Proxmox, containers, MQTT, Home Assistant, the ESP32, the amp losing power) with no manual fixes.
- Volume safety: never above a configured cap, including "set volume to 100".
- Record player: a Home Assistant "Record Player" switch turns the amp on and switches both zones to Phono (Zone 2 subject to the Kitchen Speakers switch; the record player wins over AirPlay). A "Volume" slider controls the Denon main level at all times (same scale as AirPlay); Zone 2 follows at the fixed offset. Auto-off after 4 h.
- Kitchen Speakers: an HA switch that turns Zone 2 on/off. Each source session (AirPlay or record player) starts with both rooms playing; turning it off releases Zone 2 for the rest of the session.

## Hardware context

- Proxmox host "cellar": MacBookPro14,3 (15-inch 2017), kernel 6.17.2-1-pve, no built-in optical. Fallbacks: built-in jack (Cirrus CS8409, may need out-of-tree `snd_hda_macbookpro`), Radeon HDMI audio via USB-C adapter.
- DAC: Sound Blaster X-Fi HD USB (optical + line out). Many spare USB DACs available.
- Denon AVR-888: main zone = JBL L82s, fed by optical. Zone 2 = Dali Oberons (probably powered by the Denon via amp assign; confirm), must be fed by an analog input (Zone 2 can't play digital sources).
- Outdoor: vintage amp on a Home Assistant smart plug, fed by a DAC's line out; its volume knob stays fixed. Note (live stage, 2026-11-29): the plug is a TP-Link in Homebridge (`TplinkSmarthome`), not in Home Assistant, so the service switches it through the Homebridge REST API (`plug_accessory`), and the outdoor DAC is a second USB DAC (the X-Fi has one analog stream, shared by its line out and headphone jack).
- IR: existing ESP32 (ESPHome) IR blaster taped to the Denon's front, reflashed once with thin firmware (below).
- Home Assistant OS runs on the same Proxmox host (another container). Mosquitto broker app installed in HA (2026-11-29). Remaining one-time steps: enable HA's MQTT integration (if not already prompted) and create a dedicated HA user for `stereo`.

## Components (functional responsibilities)

1. **AirPlay receivers**: one shairport-sync (AirPlay 2) instance per target, each with its own IP (one per container) and its own audio output. Each reports session active start/end and volume: the receiver's own saved AirPlay volume, which the phone's buttons and Siri adjust (AirPlay dB: 0 to -30, -144 = mute). Denon-feeding receivers use `ignore_volume_control` (bit-perfect, volume reported only); the outdoor receiver uses shairport-sync's own digital volume.
2. **Thin IR transmitter (ESP32 firmware)**: no codes stored. One action that plays given pulse/space timings at a given carrier, repeated N times with a gap. Flashed once.
3. **IR codec + Denon code table (Python)**: encodes Denon IR codes into timings; named commands: power on/off (discrete), main zone on/off, Zone 2 on/off, input select (discrete), master volume up/down, master volume presets (0 / -20 / -40 dB), Zone 2 volume up/down and presets (if they exist), mute toggle. Builds sequences ("N × up with gap G", "3 up, 1 down × K") and chunks long ones.
4. **Amp driver interface**: power, zone on/off, input, set exact volume, step, preset. IR implementation now; RS-232 implementation later with no other changes.
5. **Zone controller / policy service (Python)**: maps AirPlay targets to zones, owns tracked state, decides what to send. Behaviour below.
6. **Outdoor controller**: turns the smart plug on/off from the outdoor receiver's activity (via Homebridge).
7. **Home Assistant exposure**: entities published to HA (e.g. MQTT discovery): "Fix stereo volume" button, "Record Player" switch, "Kitchen Speakers" switch (Zone 2 on/off), "Volume" slider (the Denon main level, 0–100 %; entity `stereo_record_volume`), tracked volume per zone, amp power state, current input, P2 Zone 2 volume slider.
8. **CLI tools**: IR timing test, send-any-named-code test (see Tools).

## Install and maintenance

- **Repo holds everything**: Python service, config, ESPHome firmware YAML, install scripts, Proxmox container script, docs. Nothing hand-edited inside the container.
- **One container, several AirPlay targets**: one Debian 13 unprivileged LXC, USB DACs passed through, one shared NQPTP, one shairport-sync instance per target. Network layout is a config choice, both supported: (A, default) one IP, a different port per instance; (B) one network interface (own IP/MAC) per instance, with the ARP/routing sysctls from research. shairport-sync 5.6.3+ supports both ([research](research/architecture-unknowns/summary.md)). Fallback: one container per target running the same repo with a `--target` flag.
- **One service**: `uv run stereo` reads the config, generates each shairport-sync config at startup, launches and supervises one instance per target, and runs the IR/policy logic. NQPTP runs as its own small system service (privileged ports, shared). Both installed by the install script; nothing else to configure.
- **Install, two steps**: (1) on the Proxmox host, `./proxmox/create-container.sh` creates the container (N interfaces, USB DAC passthrough) via `pct`; (2) in the container, `git clone … && ./install.sh`: idempotent; apt packages, pinned shairport-sync and NQPTP builds, `uv sync`, `stereo` + NQPTP services, `.env` from a template.
- **Updates**: `git pull && systemctl restart stereo` (or a `stereo update` wrapper).
- **Secrets**: git-ignored `.env` (MQTT credentials, Homebridge token), template in the repo.
- **Runtime state**: tracked amp volume/power stored as retained MQTT messages, so a rebuilt container picks it up; if lost, the next fix/repair re-anchors.
- **External services**: Home Assistant (HAOS) runs on the same Proxmox host in another container. MQTT broker: the official Mosquitto broker app in Home Assistant (Settings → Apps), plus HA's MQTT integration, installed 2026-11-29; remaining one-time setup: MQTT integration + a dedicated HA user for `stereo`. `stereo` logs in with a dedicated HA user and connects to both over the network. MQTT is used for the HA side (MQTT-discovery entities, retained state); `stereo` reads shairport-sync events directly from the processes it supervises.
- **Agent-friendly**: `stereo doctor` (DACs present, ESP32 reachable, MQTT/HA reachable, each receiver advertising, effective config); `--dev` foreground mode with readable logs; journal logs; CLI tools run against the live config.
- **Development and testing without hardware**: the first build runs in a cloud VM with no amp, DACs, ESP32 or Apple devices. Every hardware dependency sits behind an interface with a fake (fake IR transmitter that records/decodes sequences, fake amp model that tracks state, dummy audio backend, fake/local MQTT). The install script is tested in a clean Debian 13 environment in the VM. A container rebuilt from the repo alone is an acceptance test.
- **In-container testing**: a later phase, run by an agent inside the real container (or over SSH), with real hardware.

## Configuration (no hard-coding)

- AirPlay targets and which zones each drives. Must support both:
  - Option 1: one "Stereo" target → main + Zone 2, Zone 2 at a fixed dB offset from main.
  - Option 2: "Front Room" → main, "Kitchen Speakers" → Zone 2, independent.
  - Plus "Outdoor Speakers" → smart plug + software volume.
- Volume curve and cap per zone (AirPlay 0..-30 dB mapped onto a Denon dB range, rounded to 0.5 dB, clamped to [floor, cap]).
- Inputs per zone (main: the optical input; Zone 2: an analog input, e.g. CD). Record player input (Phono), which zones it plays in (default: main + zone2; Zone 2 subject to the Kitchen Speakers switch), and auto-off time (default 4 h).
- Audio path for Option 1 (one target → both zones), both supported: (A, default) both zones fed from the DAC's analog out, main zone selects the analog input too; (B, later phase) one receiver writes to both the optical and analog outputs via an ALSA multi device, main stays on optical.
- Anchor method per zone: `preset` (IR volume presets, fast) or `floor` (step down past the bottom of the range, then up; slow but always works). Chosen from the bench test.
- Network layout (A/B above), nightly reset time (default 04:00, can be disabled).
- Standby delay (default 5 min), IR gap, power-on settle delay.

## Behaviour

- **Start**: on a target's active start, if its zone(s) are off: power on (discrete). Fast path: the amp keeps its last input and level (Power On Level = Last), and standby repair always leaves it on the AirPlay input at the tracked level, so if tracked state already matches (input and volume) nothing else is sent and audio plays as soon as the amp is up. Otherwise wait the settle delay (amp ignores commands while starting; bench measured ~6 s, default 7 s), select input, then set volume to the receiver's AirPlay volume. Volume events arriving before or during start are queued; latest wins. The first volume a receiver reports after a shairport-sync restart is its configured default, not a real level; don't act on it.
- **Volume**: compute the target Denon dB from the AirPlay volume through the curve and cap; send the step delta from the tracked level (single gapped presses, never held). Latest value wins: debounce bursts (~150–250 ms) and cancel in-flight sequences when a newer target arrives. Mute (-144) maps to a floor level (mute is toggle-only over IR, so avoid it).
- **Exact set strategy**: from a tracked level, step the delta. If tracked state is unknown or a "fix" is requested, anchor (never jump up), then step to the target. Anchor per zone config: `preset` snaps to the highest preset ≤ the current level (-20 or -40 dB; avoid 0 dB), and below -40 dB only fixes while silent; `floor` steps down past the bottom of the range (only while silent), then steps up.
- **Standby with repair**: after the standby delay with no activity, while silent: anchor (per zone config), step back to the last volume (so the next session resumes at the same level and state is exact), select the AirPlay input, then power the zone(s) off. Resuming playback within the delay cancels standby.
- **Fix stereo volume (HA button)**: re-sends each zone's power state (and input, if on), then re-anchors as above; realigns tracked state with the amp, including after a missed power on/off.
- **Nightly reset**: at the configured time (default 04:00), if nothing is playing and the record player is off: power on, repair as in standby (anchor, step back, AirPlay input), power off. Catches drift and recovers state after an amp power loss. Skipped and retried next night if anything is active.
- **Record Player switch (HA)**: on → power on if needed, select Phono on main and Zone 2 (Zone 2 subject to the Kitchen Speakers switch), set the zone levels (Zone 2 at the fixed `zone2_offset_db` from main, same as AirPlay). Sources are always aligned: when both zones are on they play the same source. The record player wins over AirPlay: an AirPlay start while the record player is on keeps both zones on Phono. Off → both zones switch to the AirPlay input (CD) if the AirPlay target is playing, otherwise release (standby). While on, the record player has no activity signal, so normal standby doesn't apply; instead it auto-offs (as if switched off) after a configured time, default 4 h.
- **Kitchen Speakers switch (HA)**: on/off for Zone 2. Defaults to on each session (both rooms play). Off releases Zone 2 at once; neither AirPlay nor the record player takes Zone 2 while it is off. The switch resets per source: the record player switching on or off starts a new session and turns it back on; the AirPlay session end (no playback for `standby_delay_s`) also turns it back on. No volume control: Zone 2 keeps the fixed `zone2_offset_db` from main. Not persisted (a restart turns it back on). The HA HomeKit Bridge includes the `switch` domain, so it also appears in HomeKit.
- **Volume slider (HA)**: one volume for the system (display name "Volume", entity `stereo_record_volume`). Always shows and controls the Denon main level (same curve and cap as AirPlay, shown on the same 0–100 % scale), whether or not AirPlay or the record player is active. AirPlay volume events update it; a knob turn on the amp updates it. AirPlay's own saved volume is not changed by the slider (AirPlay is one-way). P3 (not feasible): two-way volume to AirPlay (a knob turn moving the phone's AirPlay slider).
- **Outdoor**: smart plug on at active start, off after the standby delay; volume handled in software by the receiver.
- **Recovery**: tracked state persisted to disk. On service restart, state is trusted if the amp hasn't been power-cycled; otherwise re-anchor before the next volume change. Restarts of shairport-sync, MQTT, HA or the ESP32 never cause a volume jump or an above-cap level. Retained MQTT state is not re-run as events.
- **Safety**: no code path sets the volume above the cap; malformed or missing volume never results in a high level.

## Tools

- **IR timing test**: `--test-volume-ir <gap_ms>`. From a preset start point, plays known patterns at that gap: all up, all down, and reversing (3 up, 1 down, repeated). Prints the expected end level; the user reads the amp's display and confirms. Used to find the fastest reliable gap.
- **IR code test**: send any named code (e.g. "master preset -40", "zone 2 preset -20") to check which codes the AVR-888 accepts.
- **Settle test (P3)**: `--test-settle`: preset the zone to -40 dB, zone off, wait, zone on, then send ~20 volume ups at a short fixed interval. The final level (read from the display) says how many registered, and so how long the amp ignores commands after power-on. Until then the settle delay stays at 7 s.

## Research (agentic, early, search is enough)

Done: [research/architecture-unknowns/summary.md](research/architecture-unknowns/summary.md).

- X-Fi HD on Linux: class compliant? Optical and line out simultaneously, or exposed separately and controllable? (Fallback: separate analog DAC.)
- Denon IR codes for the AVR-2308CI/888 family: confirm discrete power/zone/input codes, master and Zone 2 volume presets, Zone 2 up/down codes; encoding format (Denon/Kaseikyo 48-bit).
- ESPHome: user-defined actions with int arrays, raw transmit limits (max timings per call, RMT buffer), carrier settings.
- shairport-sync multi-target on Proxmox (one container per target, USB DAC passthrough, NQPTP ports, IPv6/mDNS gotchas, active-state events and timeouts).

## Bench test (prerequisite, before implementation)

Which volume preset codes the 888 accepts (main and Zone 2), how they interact with Volume Limit, Zone 2 step size, and whether stepping below the minimum lands on a known floor. Run with test buttons added to the existing blaster firmware (`esphome/deprecated-stereo-ir.yaml`); procedure and results in `stereo_v2/docs/bench_ir_presets.md`. Result sets the anchor method per zone. **Done 2026-11-29:** -20/-40 dB presets work in both zones (both use `preset`); Zone 2 steps 1 dB; zone ON/OFF codes behave as the design assumes; settle ~6 s. Results in `stereo_v2/docs/bench_ir_presets.md`.

## Manual validation (late phase, non-blocking)

Fastest reliable IR gap; amp settle time after power on; whether "Last" survives the amp losing mains power; Home app / Siri "play on stereo"; Siri volume; outdoor plug; DAC outputs into the right inputs; record player switch, slider and auto-off; whether Zone 2 can play Phono; received audio format (P3); X-Fi HD checklist from research.

## Final decisions (last phase, after real testing)

Real tests decide the final config; the software supports every option below, and each comes with a planned test:
- Option 1 vs Option 2 targets.
- Option 1 audio path: A (analog to both zones) vs B (ALSA multi, optical main).
- Network layout: A (one IP, ports) vs B (one NIC per target).
- Anchor method per zone: preset vs floor (from the bench test).
- IR gap and settle delay values.

## Out of scope / later

- ~~P2: separate Zone 2 volume slider in HA under Option 1.~~ Replaced by the Kitchen Speakers switch (on/off only).
- Wired IR via USB microcontroller (Pico) or LIRC USB transmitter: later upgrade; same transmitter input format.
- RS-232 driver (parked plan).
- HA status dashboard (P3).
