---
status: complete
---

# Functional Spec: All speakers on the Denon

The Denon AVR-888 powers all three speaker pairs. The outdoor vintage amp, its smart plug and the planned second USB DAC go. Read [`project_overview.md`](project_overview.md) first. Research: [`../../research/all-speakers-on-denon/summary.md`](../../research/all-speakers-on-denon/summary.md).

Paths are relative to `stereo_v2/software/` unless they say otherwise. Agent boundaries (container 120 only, ask before a deploy or restart, the user makes HA / HomeKit changes): `../AGENTS.md`.

## Decisions log (from the planning conversation, 2026-12-06)

The coding runs in a new session. These are the user's decisions; do not ask them again.

| # | Decision |
|---|---|
| D1 | Speakers: JBLs on Front L/R, **Speaker B** terminals; kitchen on **Surround L/R**; outdoor on the **SB terminals as Zone 2** (Amp Assign = ZONE2). No center speaker, no subwoofer (both "None" in the speaker setup). |
| D2 | Speaker A/B and Amp Assign are set **once at the amp** (menu). The service has no serial command for them (the v5.4.0 protocol has none: `PSFRONT` is not in it, Amp Assign is menu only). |
| D3 | Indoor audio: X-Fi **optical** (`hw:CARD=HD,DEV=1`) to the Denon's **DVD** input (optical assigned to DVD in the amp's Input Assign menu). Outdoor audio: X-Fi **analog** (`hw:CARD=HD,DEV=0`) to **CD**, played by Zone 2. |
| D4 | Kitchen Speakers switch: on = `MS7CH STEREO` (the amp runs and reports it as `MS5CH STEREO` with the SB amps on Zone 2), off = `MSSTEREO` (DIRECT is not used: the user expects it not to work for digital signals). |
| D5 | Kitchen trim: set **once at the amp**, stored per surround mode. A serial utility sets it during the live test (the user listens on the main floor, the agent sends the commands over SSH). The final values go into the config. **Fix** re-sends all these amp settings; normal operation does not. |
| D6 | Tuning method: no new tool. Stop the service, the user plays a **record** (Phono), the agent sends `MS7CH STEREO` and `CVSL`/`CVSR` with the existing `stereo serial send`, then starts the service. Channel levels are per mode, not per input, so a trim set on Phono also applies to AirPlay on DVD (the live test checks this). An MQTT pass-through tool was proposed and dropped as over-engineered. |
| D7 | Fix also sets FL/FR to 0 dB in both modes (so the JBLs keep their level when the Kitchen switch changes), SL/SR to the kitchen trim in 7CH STEREO (start value -6 dB, tuned live), and Audyssey (Room EQ) off in 7CH STEREO. |
| D8 | A surround mode changed at the amp (remote, front panel) is **not adopted**. The service sets its mode again at its next edge (input change, power-on, Kitchen switch change, Fix). Same rule as inputs today. |
| D9 | When main goes to standby after idle, the service first sets the mode back to `7CH STEREO` (kitchen on), so the next power-on starts in the right mode with no mode-change gap. |
| D10 | Outdoor volume: the "Outdoor Speakers" AirPlay volume maps to the Zone 2 level through the Zone 2 curve (the same as "Stereo" → main). Zone 2 curve: `min_db` -70, `cap_db` **-12** (up from -19), tuned live. |
| D11 | Outdoor standby: the same timeout as main (`schedule.standby_delay_s`) after a pause or stop, then Zone 2 off. `all_denon.toml` overrides the standby delay to 1 min (was 5 min in `common.toml`). |
| D12 | The record player plays in the main zone only (JBLs, plus the kitchen through the mode). Not outdoors. |
| D13 | No "Outdoor Speakers" HA switch: outdoor on/off is AirPlay only. The user changes the HomeKit "outdoor speakers off at 9 pm" automation to "pause at 8 pm" and adds "pause at 9:30" (HomeKit, the user's work). **Amended 2026-12-07 (the user):** an HA **"Outdoor volume"** slider sets the Zone 2 level, just like the indoor "Volume" slider sets main's (see Home Assistant below). Still no outdoor switch. |
| D14 | No latency correction between indoor (optical, DSP) and outdoor (analog Zone 2): about 5–10 ms, and the two areas do not overlap (unlike kitchen and JBLs). Revisit only if the user notices. |
| D15 | Remove the outdoor plug code (`OutdoorController`, `HomebridgeRest`, `kind = "outdoor"`, `[homebridge]`, the `HOMEBRIDGE_TOKEN` doctor check) — **after** the live test passes, in the deployment phase. |
| D16 | Config: a new live config `config/all_denon.toml`. `option1.toml` (and `live.toml`, which includes it) stays as the rollback to the current wiring until the deployment phase. Delete `option2.toml` (the user dropped Option 2). |
| D17 | Plan: all code first, on the branch `all-speakers-denon`; then **one** live test phase, well designed to save the user time (runbook in this folder, checked in the coding phase); then tune settings; then deploy (merge, final config, cleanup). |
| D18 | There is one "Stereo" receiver for the indoor speakers (JBLs + kitchen) and one "Outdoor Speakers" receiver. Both can play at the same time (an AirPlay group, or different music); they use different inputs and zones and do not interact. |

## Speakers and amp setup (one time, at the amp; user)

Done in the live phase, before any test. Not service work.

- Wiring: kitchen speakers move from the SB (Zone 2) terminals to Surround L/R. Outdoor speakers go on the SB terminals (12 AWG for the long run; 6 Ω or more). JBLs stay on Front B.
- Menu: Amp Assign = ZONE2 (the factory default). Speaker B selected. Speaker config: center None, subwoofer None, surround present, surround back None (set by Amp Assign). Input Assign: optical → DVD.
- Optical cable: X-Fi optical out → the Denon optical input assigned to DVD. The X-Fi analog out stays on CD.
- The outdoor vintage amp and its plug are disconnected.

## Behaviour

### Indoor ("Stereo" receiver)

As today, but the "Stereo" target drives **main only**, on DVD (optical). Main's level follows the "Stereo" AirPlay volume through the main curve. The HA Volume slider, the record player, the standby delay and the nightly job work as today.

### Kitchen Speakers switch (new mechanism)

The HA switch "Kitchen Speakers" (`switch.stereo_kitchen_speakers`, unchanged entity) now selects main's **surround mode**, not Zone 2:

- **On:** main in `7CH STEREO` (reported `5CH STEREO`): JBLs + kitchen.
- **Off:** main in `STEREO`: JBLs only.

The session rules stay as they are today:

- Each AirPlay session of the "Stereo" target and each record-player on/off starts with the switch **on**.
- Off holds for the rest of the session; the session ends after `standby_delay_s` with no "Stereo" playback (the `session_end` timer). A restart turns it on.
- Turned off while idle, it holds for a "Stereo" start within the standby delay.
- The switch applies to whatever main plays: AirPlay (DVD) and the record player (Phono).

The mode is sent only while main is on, and only when the amp reports a different mode:

- Switch change while main plays → the new mode at once (the amp has a short audio gap, measured in the live test).
- **After every input change and every power-on** of main, the service reads the mode (`MS?`) and sets it if it differs. The amp stores a mode per input and recalls it with the input (protocol rule D), so this is necessary.
- **Standby:** before main goes off (desired off: release after the standby delay, record player off, nightly), the service sets `7CH STEREO` on the current input if it differs (D9). Order: resume level, mode, then off.
- A mode changed at the amp is not adopted (D8): the service sends nothing until its next edge. HA shows the reported mode.
- Fix: sets the mode again, after the amp settings (below).

If the amp does not confirm a mode set (no matching `MS` line), the service queries `MS?` and retries like other sets (`amp.serial.retries`), then logs a warning and goes on.

### Outdoor Speakers (new receiver)

- A shairport-sync AirPlay 2 receiver "Outdoor Speakers" (port 7002, device id `0x02A1B2C3D4E2`) on the X-Fi analog out (`hw:CARD=HD,DEV=0`). Hardware volume: `ignore_volume_control = "yes"` (as "Stereo").
- It is a normal Denon target that drives **Zone 2**: start or resume → Zone 2 on, source CD, at the level from its AirPlay volume (Zone 2 curve, D10); pause or stop → Zone 2 off after `standby_delay_s` (D11); volume events move the Zone 2 level.
- The chassis goes to standby when no zone is on or wanted on (existing driver rule), so outdoor alone wakes the amp and its end puts it back to standby.
- Independent of main: "Stereo" and "Outdoor Speakers" can play together (D18). The Kitchen switch does not affect Zone 2. The record player does not take Zone 2 (D12).
- A Zone 2 level change at the amp (remote) is adopted into its level target (clamped to the curve), as main's is today.
- HA: the existing "Zone 2 power / volume / input" sensors now show the outdoor zone; "Outdoor Speakers playing" appears through the existing per-target binary sensor; the new "Outdoor volume" slider (below) sets the Zone 2 level.

### Amp settings (Fix only)

Config `[amp.surround.modes.<MODE>]` gives each mode's channel levels (dB) and Room EQ. **Fix** (the HA "Fix stereo volume" button) applies them, if main is on and desired on:

1. Read the amp (as today).
2. For the mode that is **not** the desired one, then for the desired one: set the mode if needed, query `CV?` (and `PSROOM EQ: ?` if Room EQ is configured), send each configured channel level and the Room EQ that differ.
3. End in the desired mode; re-assert input and level as today.

Main off at Fix: the settings are skipped and logged at INFO ("amp settings need main on"). Fix is then not "dropped" for that reason; it completes as today. Two mode changes during Fix give two short audio gaps; this is accepted (Fix is a manual repair).

Start values (D7): `7CH STEREO`: FL 0, FR 0, SL -6, SR -6, Room EQ OFF. `STEREO`: FL 0, FR 0.

### Home Assistant

- New sensor **"Main surround mode"** (`sensor.stereo_main_surround`, state topic `stereo/main/surround`): the mode the amp reports for main (e.g. `5CH STEREO`, `STEREO`), or unknown.
- New slider **"Outdoor volume"** (`number.stereo_outdoor_volume`, 0–100 %, command topic `stereo/cmd/outdoor_volume`, state topic `stereo/zone2/pct`; D13 as amended). It works like the indoor "Volume" slider (`number.stereo_volume`), on Zone 2 and its curve (0 % = `min_db` -70 dB, 100 % = `cap_db`):
  - It sets Zone 2's level target. While "Outdoor Speakers" has Zone 2 (playing or paused), the level is sent at once; the next "Outdoor Speakers" AirPlay volume event takes over again (one volume per zone, as indoors).
  - Idle (Zone 2 off), nothing is sent; the next outdoor start comes on at its AirPlay volume (as the indoor slider while idle).
  - Its state is Zone 2's level target on the same scale: it follows the outdoor AirPlay volume and a Zone 2 level change at the amp.
  - It exists only when Zone 2 has its own target (`all_denon.toml`). With `option1.toml` (the rollback) Zone 2 is the kitchen and follows main at an offset: no slider there.
- No other entity changes. The Kitchen Speakers switch keeps its topics. No outdoor switch (D13).

## Configuration

`config/all_denon.toml` (new, the live config after the deploy):

- `include = "common.toml"`; main `airplay_input = "dvd"` (from `common.toml`), Zone 2 `airplay_input = "cd"`, Zone 2 `cap_db = -12.0`.
- `[amp.surround]`: `kitchen_on = "7CH STEREO"`, `kitchen_off = "STEREO"`, and the per-mode settings above.
- `[record_player] zones = ["main"]`.
- Targets: "Stereo" (`zones = ["main"]`, `hw:CARD=HD,DEV=1`, port 7000, `0x02A1B2C3D4E0`), "Outdoor Speakers" (`kind = "denon"`, `zones = ["zone2"]`, `hw:CARD=HD,DEV=0`, port 7002, `0x02A1B2C3D4E2`).

Rules:

- `[amp.surround]` is optional. Without it (e.g. `option1.toml`) the Kitchen switch works the old way (gates Zone 2), unchanged.
- `[amp.surround]` requires `amp.driver = "serial"` (IR has no mode control).
- With `[amp.surround]`, no target may drive both zones (the kitchen is the main zone's surround now), and `record_player.zones` must not include `zone2`.
- `kitchen_on` and `kitchen_off` are different, settable modes (the protocol's MS command list). Mode keys under `modes` must be `kitchen_on` or `kitchen_off`. Channel names: `FL FR C SW SL SR SBL SBR`; levels -12..+12 dB in 0.5 dB steps. Room EQ: `AUDYSSEY`, `BYP.LR`, `FLAT`, `MANUAL`, `OFF`.

Rollback (until the deployment phase): set `STEREO_CONFIG` back to `config/live.toml` and rewire.

## Edge cases

- **Amp not answering / link down:** as today; the mode field is re-checked after the next full read.
- **Restart while main plays:** main is held (nothing sent) until something takes, releases or resets it, as today. The first Kitchen switch change or AirPlay event pushes the mode.
- **Kitchen switch toggled while main is held (e.g. record player across a restart):** the switch unholds main if it has an owner, so the mode is sent.
- **Input changed at the amp:** the service does not undo it (as today); the mode is not re-set until the service's next edge.
- **Both modes the same in the amp's memory per input:** no `MS` event after an input change (rule E); the `MS?` read covers this.
- **CV burst:** every mode change makes the amp send all channel levels (rules B, C). These lines are parsed and ignored outside Fix.
- **IR driver:** unchanged. `[amp.surround]` is refused with IR.

## Out of scope

- Serial control of Speaker A/B and Amp Assign (D2).
- Indoor/outdoor latency correction (D14).
- An HA switch for outdoor (D13). (The outdoor volume slider is in scope since 2026-12-07: Home Assistant above.)
- The record player outdoors (D12).
- Zone 2 channel trims (`Z2CVFL`/`FR`): not needed; the curve sets the level.
- HomeKit / HA automation changes (the user's work; listed in the runbook).
