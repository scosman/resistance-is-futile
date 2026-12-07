# Backlog

Enhancements and known minor issues, not scheduled. Live findings are in [`TEST_RESULTS.md`](TEST_RESULTS.md).

## Features

- [x] **Unplug and remove the ESP32** IR blaster: it's out (the USB transceiver replaces it). Take it off the amp, remove its device and legacy switches from HA, and drop the ESP32 work from L2/L3. The `esphome` transport code can stay. **2026-12-06:** the `stereo-ir` device is removed from HA (by the user), and its config is renamed `../../esphome/deprecated-stereo-ir.yaml`. The ESP32 is off the amp (2026-12-06). Done.
- [ ] **All speakers on the Denon** (design chosen 2026-12-06; **spec project: [`specs/projects/all_speakers_denon/`](specs/projects/all_speakers_denon/)**, branch `all-speakers-denon`; the spec's decisions log supersedes the notes below where they differ). **Coded 2026-12-07** (Phases 1–2: the surround-mode Kitchen switch, park mode, Fix amp settings, the "Outdoor Speakers" Zone 2 target, the HA "Main surround mode" sensor and "Outdoor volume" slider); next: the live test ([`live_runbook.md`](specs/projects/all_speakers_denon/live_runbook.md)), then the deployment phase. The Denon powers all three pairs; the outdoor vintage amp, its smart plug and the second USB DAC go. Replaces the old "Fix the outdoor speakers" plan (plug through Homebridge + second DAC; `HomebridgeRest` and the `kind = "outdoor"` target exist in the code but are not live) and the "P2: optical output" item below. Research: [`specs/research/all-speakers-on-denon/summary.md`](specs/research/all-speakers-on-denon/summary.md); serial codes checked in the v5.4.0 PDF ([`commands-and-responses.md`](specs/research/all-speakers-on-denon/serial-control-of-modes/commands-and-responses.md)).
  - **Speakers and amp channels** (6 of 7 amps in use, no conflicts):
    - JBLs: Front L/R, Speaker B terminals. Speaker A/B shares the front amps; set once at the amp.
    - Kitchen: **Surround L/R** (moves from the Zone 2 / SB terminals).
    - Outdoor: **SB terminals as Zone 2** (Amp Assign = ZONE2, the factory default; menu only, set once). 12 AWG for the long run; speakers 6 Ω or more.
    - Center: "None" (its mono L+R goes to the fronts).
  - **Audio paths** (the X-Fi HD has 2 independent outputs on Linux):
    - Indoor ("Stereo" receiver): X-Fi **optical** (`hw:CARD=HD,DEV=1`) to a Denon digital input (the Denon's DAC; no A/D for the DSP modes).
    - Outdoor: X-Fi **analog** (`DEV=0`) to CD, Zone 2 source CD (Zone 2 takes analog only). The analog out is 48 kHz only: shairport-sync resamples.
    - Indoor vs outdoor latency: about 5–10 ms (an estimate), too small to hear; shairport-sync's `audio_backend_latency_offset_in_seconds` corrects it if needed.
  - **Kitchen Speakers switch** (same UX, new mechanism): on = `MS7CH STEREO` (with SB on Zone 2 the amp runs, and reports, `MS5CH STEREO`; there is no 5CH command); off = `MSSTEREO`. Not `Z2ON`/`Z2OFF` any more.
    - Kitchen trim: `CVSL`/`CVSR` lower in 5CH STEREO (`38`–`62`, `50` = 0 dB). The amp stores channel levels per surround mode, so STEREO keeps its own. Set once (at the amp or by the service).
    - Audyssey off in 5CH STEREO (`PSROOM EQ:OFF`; stored per mode): the kitchen is a different room.
    - **An input change also changes the surround mode** (protocol rule D, Personal Memory Plus): send `MS` again after every input change (AirPlay input, Phono).
    - Record player in the kitchen: 5CH STEREO on Phono (main zone only). Zone 2 is outdoor only, not part of the record-player logic any more.
    - `CV` at minimum is -12 dB, not silence: not a way to turn the kitchen off.
  - **Outdoor Speakers** (new): a second shairport-sync receiver "Outdoor Speakers" on the X-Fi analog out. It plays → `Z2CD`, `Z2ON`; it stops → `Z2OFF`. All outdoor control is through AirPlay. Outdoor L/R trim: `Z2CVFL`/`Z2CVFR`.
  - **Driver work:** `serial/protocol.py` has no `MS`, `CV` or `PS` encode/parse today (they parse as `Unknown` and are ignored); a mode change also sends a burst of `CV` events for all channels (rules B, C).
  - **Bench test first** (one trip to the amp, service stopped; `stereo serial send` already allows `MS…`): Amp Assign = ZONE2 in the menu; `MS7CH STEREO` → expect `MS5CH STEREO`; time the audio gap for `MSSTEREO` ↔ `MS7CH STEREO` (estimated 0.5–1.5 s, the main UX risk); listen for a relay click; `CV?` in each mode (surround trims independent). At the container: `cat /proc/asound/HD/stream1` (optical bit depth), `aplay -l` (what `DEV=2` is).
  - **Open for the spec:** outdoor volume (`Z2` level from the outdoor AirPlay slider, like main's curve, or a fixed level); what happens when "Stereo" and "Outdoor Speakers" both play (AirPlay group); Pure Direct on the optical input (Pure Direct has no DSP modes, so use STEREO / 5CH STEREO there; see "Tune the Denon's settings"); the HomeKit "Outdoor Speakers" name (now the plug, renamed from `PatioSpeakerPlug` 2026-12-06), Siri "turn on the outdoor speakers" and the "outdoor speakers off at 9 pm" automation must move to the new receiver / Zone 2; remove the outdoor plug and `HomebridgeRest` if nothing else uses them.
- [ ] ~~**P2: optical output instead of line out** for the main zone (audio path B: ALSA multi, main on optical). TBD if there is any major benefit.~~ Part of "All speakers on the Denon" (2026-12-06).
- [ ] **Tune the Denon's settings for music playback.** It's a home theater receiver, so its settings may not suit music. Research first (`/spec research`), then set and record them:
  - **Pure Direct vs. room correction mode.** Pure Direct keeps the analog CD input analog (no A/D → DSP → D/A); no room correction is in use. Check the subwoofer / bass management, the tone controls and the front display in Pure Direct. Serial: `MSPURE DIRECT`. **Set on main 2026-12-05** from serial (`MS?` was `MSSTEREO`, now `MSPURE DIRECT`); whether the 888 keeps it per input, and how it sounds, still to check. Optical input (Option 2): keep a normal mode there.
  - **The EQ curve:** one for music, not movies/TV (e.g. Audyssey "Flat" vs. "Reference", Cinema EQ off).
  - **Speaker size: Large.**
  - **Anything else** the research finds.
- [x] **Serial (RS-232) volume control**: exact set and real state reads instead of IR stepping. **Done 2026-12-05**: the live config runs `amp.driver = "serial"` (`specs/projects/serial_driver/`, `TEST_RESULTS.md` Serial L0–L2). **IR rollback:** set `amp.driver = "ir"` in `config/live.toml`, plug the MCE transceiver back into `cellar`, `pct reboot 120` (its node is captured at container start), `systemctl restart stereo`, `stereo doctor`.
- [x] **Kitchen speakers switch**: a "Kitchen Speakers" switch on the Stereo device (HA, and HomeKit through the HA bridge) for Zone 2, on/off only (no separate volume; Zone 2 keeps the fixed `zone2_offset_db`). Each AirPlay session starts with it on (both rooms play); the user can turn it off for the rest of the session. Replaces the separate Zone 2 volume and the two-receiver (Option 2) ideas, which the user dropped (2026-12-06). **Done 2026-12-06:** `switch.stereo_kitchen_speakers`; live test passed (off/on while playing, pause/resume, with the record player); merged to `main`. The session reset is 5 min with no AirPlay playing (`standby_delay_s`); a restart turns it back on.
- [x] **Tune the record player options** — done: record player wins over AirPlay, one "Volume" slider (2026-12-06).
- [x] **Record player in the kitchen**: the record player takes both zones (main + zone2) on Phono, Zone 2 at the fixed `zone2_offset_db` from main (same as AirPlay). The Kitchen Speakers switch gates Zone 2 for the record player too; each record-player on/off resets the switch to on (new session). Sources are always aligned: when both zones are on they play the same source. **Done 2026-12-06:** live test passed; merged to `main`.
- [x] **Record player smart plug:** the record player's smart plug detects the turntable (power draw) and switches the Record Player automatically. **Done 2026-12-06:** an HA automation, not service code: [`../ha/record_player_plug.yaml`](../ha/record_player_plug.yaml) (plug `switch.plug_for_record_player`, power `sensor.grillplats_plug_power`). The plug stays on (power monitoring only). Spinning (9.9 W) vs. stopped (9.4 W) is too close to use, so it uses the turntable's power switch (0 W vs. 9.4 W): turntable on (above 5 W for 3 s) → Record Player on; turntable off (below 5 W for 30 s) → Record Player off. Live test passed (on after 3 s, off after 30 s).
- [ ] **Stylus saver:** detect the record player left spinning and stop it (turn the plug off). Both switches (the turntable's and "Record Player") will be left on, so it can't depend on "Record Player off". Issue: it needs a nice way to turn the plug back on the next time the user wants to play a record (a decent UX).
- [ ] P3: HA status dashboard (functional spec).
- [ ] **P3: two-way volume to AirPlay:** a knob turn on the amp should move the AirPlay volume slider on the phone to match (today only HA follows the knob). **Not feasible** for now: shairport-sync does not expose a control channel for setting the AirPlay level from the receiver side.
- [x] **Clean up the old stereo system** (done 2026-12-06) (nothing of it is needed now; the new service does it all):
  - [x] Remove the AirPlay watcher Proxmox container: backed up by the user, then destroyed (2026-12-06).
  - [x] Remove the old stereo automations from HomeKit (the Belkin / airplay-watcher / Homebridge dummy-switch and Broadlink setup, `../../HomekitAutomations.md`). **Deletes done (2026-12-06):** StereoController1–5, the 4 "zstereotoggle", "pause AirPlay when Denon turns off", the alias scenes. **Updates done (2026-12-06):** "outdoor speakers off at 9 pm", "indoor speakers off at 12:30 am", "Stereo Leave Home == pause". The Hue remote's buttons are no longer linked to the Belkin; nothing to do. HomeKit part done.
  - [x] In this repo, mark the legacy stereo parts deprecated (2026-12-06): `../../stereo_controller/` and `../../stereo_watcher/` moved to `../../deprecated/` (with a README); the ESPHome config renamed inline (`../../esphome/deprecated-stereo-ir.yaml`); the Stereo section of `../../HomekitAutomations.md` rewritten for the new system; the root `README.md` updated.
  - [x] Remove the Homebridge dummy switches and the Broadlink stereo switches (`../../homebridgeConfig.json`): done in the repo 2026-12-06 (the live config was recorded first). Live Homebridge updated and restarted 2026-12-06. The `homebridge-broadlink-rm-pro` plugin is uninstalled.
  - [x] Remove any legacy stereo switches in HA: the `stereo-ir` ESPHome device, removed by the user (2026-12-06).
  - [x] Show the HA "Record Player" switch in HomeKit (HA's HomeKit Bridge "HASS Bridge:21064"; it was in the bridge's exclude list, now removed): shows in HomeKit (2026-12-06). "Record Player → off" added to the 12:30 am and leave-home automations.

## Speed (IR only)

**Closed 2026-12-05:** the serial driver sets exact levels at once ("almost instant", L2), so these matter only after an IR rollback. Kept for that case.

On IR, volume moves at ~4 presses/s (a press is ~154 ms of frames + the 100 ms gap); in Option 1 main and Zone 2 share them, so main moves ~1 dB/s while Zone 2 also moves.

- [x] (IR only, not needed) **Main first in Option 1:** step main without alternating with Zone 2 (Zone 2 follows main, so its lag matters less). ~2 dB/s for main.
- [x] (IR only, not needed) **Fewer frames per press:** test if the amp takes N, I (~100 ms) instead of N, I, N (~154 ms); ~5 presses/s.
- [x] (IR only, not needed) **Preset jump down:** for a large move down while playing, the -40 / -20 dB preset is a drop (allowed), then step the rest. Not for moves up (safety).

## Known issues

- [ ] "metadata buffer overflow, dropped" warnings (6–8 at a time, 64 KB parser buffer) at AirPlay session start and pause, with cover art already off. Events still arrive. Log the item type/code on overflow to find what's big.
- [ ] **Split IR emitters: LED for the ON commands, cable for the rest.** REMOTE CONTROL IN (path A, cable on emitter 2) ignores MAIN_ON / POWER_ON in standby, so only the front-window LED (emitter 1) can wake the amp; for now everything goes through the LED (`ir.lirc.emitters = "1"`). If the LED is unreliable for volume, send wake codes on the LED and everything else on the cable, never both (one frame on both inputs may count twice). Sketch: irtx `LircTransmitter.send()` takes an optional emitter override (it sets the mask per send already); `[ir.lirc] wake_emitters`; `IrTransport.send(..., wake=False)` set by `IrAmpDriver` for MAIN_ON / ZONE2_ON / POWER_ON (ESPHome and fake ignore it). About 50–80 lines with tests.
- [ ] `LircConfig.max_send_duration_us` accepts 0 and values above 500000 (the kernel rejects writes over 500 ms).
- [ ] The lirc transport isn't rechecked while idle: an unplugged transceiver shows as connected until the next send fails.
- [ ] `stereo ir test-volume`'s cap check assumes a held key at most doubles the climb; at a 75 ms gap the amp went 3.15× (20 ups from -40 dB ended at -8.5 dB, cap -7.5). Allow for more (e.g. 4×) or cap `up`/`reverse` runs harder.
