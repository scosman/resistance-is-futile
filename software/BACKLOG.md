# Backlog

Enhancements and known minor issues, not scheduled. Live findings are in [`TEST_RESULTS.md`](TEST_RESULTS.md).

## Features

- [x] **Unplug and remove the ESP32** IR blaster: it's out (the USB transceiver replaces it). Take it off the amp, remove its device and legacy switches from HA, and drop the ESP32 work from L2/L3. The `esphome` transport code can stay. **2026-12-06:** the `stereo-ir` device is removed from HA (by the user), and its config is renamed `../../esphome/deprecated-stereo-ir.yaml`. The ESP32 is off the amp (2026-12-06). Done.
- [ ] **Fix the outdoor speakers** (in progress): the plug is switched through Homebridge (`HomebridgeRest`, done). Audio: a second USB DAC, not the X-Fi headphone jack (one analog stream, the same audio as the line out); volume is shairport's software volume. Left: plug in the DAC, set `plug_accessory`, add the outdoor target back (delete `config/live.toml`, back to `option1.toml`), live test. **Open (check on the hardware):** (1) what is wired to the Denon's Zone 2 out, kitchen or the outdoor amp? The old Feb 2024 notes (`../../deprecated/stereo_controller/readme.md`) say Zone 2 fed the outdoor amp, and the old "Outdoor Speakers" was a dummy switch that sent Zone 2 on/off over IR; if so, outdoor is Zone 2 and needs no second DAC. (2) Which plug powers the outdoor amp? No old automation switched it; if it's in Homebridge, it's one of the TP-Link outlets Tripod, Plug 1, Plug 2, Fan Hood, String lights. **Also (2026-12-06):** the Homebridge stereo cleanup deleted the old "Outdoor Speakers" dummy switch, so "turn on the outdoor speakers" (Siri / HomeKit) no longer works. Fix: the user renamed the plug `PatioSpeakerPlug` to "Outdoor Speakers" (2026-12-06). **TODO: test end to end:** HomeKit shows the new name, "turn on the outdoor speakers" (Siri / Home app) switches the plug, the "outdoor speakers off at 9 pm" automation turns it off, and the service still switches it (`plug_accessory` is the `uniqueId`, not the name).
- [ ] **Separate AirPlay receivers for Kitchen (Zone 2) and Front Room (main)**: Option 2 (`config/option2.toml`). Needs the X-Fi optical out into the Denon's DVD input (with its digital assign) and a live test.
- [ ] **P2: optical output instead of line out** for the main zone (audio path B: ALSA multi, main on optical). TBD if there is any major benefit.
- [ ] **Tune the Denon's settings for music playback.** It's a home theater receiver, so its settings may not suit music. Research first (`/spec research`), then set and record them:
  - **Pure Direct vs. room correction mode.** Pure Direct keeps the analog CD input analog (no A/D → DSP → D/A); no room correction is in use. Check the subwoofer / bass management, the tone controls and the front display in Pure Direct. Serial: `MSPURE DIRECT`. **Set on main 2026-12-05** from serial (`MS?` was `MSSTEREO`, now `MSPURE DIRECT`); whether the 888 keeps it per input, and how it sounds, still to check. Optical input (Option 2): keep a normal mode there.
  - **The EQ curve:** one for music, not movies/TV (e.g. Audyssey "Flat" vs. "Reference", Cinema EQ off).
  - **Speaker size: Large.**
  - **Anything else** the research finds.
- [x] **Serial (RS-232) volume control**: exact set and real state reads instead of IR stepping. **Done 2026-12-05**: the live config runs `amp.driver = "serial"` (`specs/projects/serial_driver/`, `TEST_RESULTS.md` Serial L0–L2). **IR rollback:** set `amp.driver = "ir"` in `config/live.toml`, plug the MCE transceiver back into `cellar`, `pct reboot 120` (its node is captured at container start), `systemctl restart stereo`, `stereo doctor`.
- [ ] **Separate volume control for the Kitchen (Zone 2)** under Option 1, as an alternative to two AirPlay receivers: e.g. the functional spec's P2 Zone 2 volume slider in HA (`zone2_volume`, reserved), overriding the fixed `zone2_offset_db`.
- [x] **Tune the record player options** — done: record player wins over AirPlay, one "Volume" slider (2026-12-06).
- [x] **Record player smart plug:** the record player's smart plug detects the turntable (power draw) and switches the Record Player automatically. **Done 2026-12-06:** an HA automation, not service code: [`../ha/record_player_plug.yaml`](../ha/record_player_plug.yaml) (plug `switch.plug_for_record_player`, power `sensor.grillplats_plug_power`). The plug stays on (power monitoring only). Spinning (9.9 W) vs. stopped (9.4 W) is too close to use, so it uses the turntable's power switch (0 W vs. 9.4 W): turntable on (above 5 W for 3 s) → Record Player on; turntable off (below 5 W for 30 s) → Record Player off. Live test passed (on after 3 s, off after 30 s).
- [ ] **Record player plug off:** "Record Player off" (and the 4 h auto-off) turns the plug off, so a turntable left on doesn't spin for days. Needs a way to start again without Siri: the turntable's switch stays on, so plug on = Record Player on again.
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
