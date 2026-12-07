# Live runbook: All speakers on the Denon

The live phase of [`implementation_plan.md`](implementation_plan.md). The user runs Claude locally on the Mac; Claude runs the commands over SSH to container 120 (`../AGENTS.md`: SSH outside the sandbox, container only, ask before deploy/restart). The user does the wiring, the amp menu and the listening. Results go into `../../../TEST_RESULTS.md` under an "All speakers on the Denon" heading as each part finishes.

**Designed to save the user's time:** one trip to the basement (Part A), then everything from the main floor. Waits (the 5 min standby) overlap other checks. The coding phase checks every command, log line and entity name here against the built code.

Safety for the bench steps: levels at or below -30 dB unless the user asks (`stereo serial` refuses higher); the service never goes above a zone's cap.

Times: Part A ~20 min, Part B ~20 min, Part C ~40 min.

## Prep (Claude alone, before the user starts)

1. Branch pushed (`all-speakers-denon`), all tests green on the Mac.
2. **Ask the user to deploy** (it stops the music). Then on the container:
   ```sh
   cd /opt/scosman-home && git fetch origin && git checkout -B all-speakers-denon origin/all-speakers-denon
   ```
   Do not restart yet (the old config still runs; `live.toml` is unchanged on the branch).
3. Read the X-Fi (no service stop needed):
   ```sh
   aplay -l | grep -A1 'card.*HD'; cat /proc/asound/HD/stream1 2>/dev/null || cat /proc/asound/HD/stream0
   ```
   Record: the PCM devices (what `DEV=2` is), the optical format list (bit depth, 44.1/48 kHz).
4. Config check on the container (as the `stereo` user, from `stereo_v2/software`): `STEREO_CONFIG=config/all_denon.toml stereo doctor` — the config loads (expect the serial checks to fail while the service holds the port; only the config result matters here).

## Part A: at the amp (basement, once)

Claude first: `systemctl stop stereo` (nothing drives the amp while it is rewired). The user:

1. Amp to standby, then pull its mains plug.
2. Wiring:
   - Kitchen speakers: off the SB (Zone 2) terminals, onto **Surround L/R**.
   - Outdoor speakers: onto the **SB terminals** (Zone 2). Disconnect the vintage amp (inputs and speakers) and unplug it.
   - JBLs: unchanged on **Front B**.
   - **Optical cable:** X-Fi optical out → a Denon optical input. Note which one (Optical 1 or 2).
3. Mains back on, amp on. Menu (OSD or front display):
   - **Amp Assign = ZONE2** (factory default; check).
   - **Speaker config:** Center **None**, Subwoofer **None**, Surround **Large** (no sub: else the kitchen's bass goes to the JBLs), Surround Back None (forced by Amp Assign).
   - **Distance:** surround = the front distance (no extra delay for the kitchen).
   - **Input Assign (digital):** DVD → the optical jack from step 2.
   - **Speaker B** selected (as today).
   - Read and note the current Audyssey / Room EQ setting.
4. Tell Claude what the menu showed (anything different from the above). The user can now go upstairs. **The rest is from the main floor.**

## Part B: bench tuning with the record player (service stopped)

The service stays stopped (no AirPlay now; D6). Claude sends each command as the `stereo` user:

```sh
runuser -u stereo -- stereo serial send "<CMD>"
```

1. State: `stereo serial query`, then `send "MS?"`.
2. The user puts a record on (the turntable switch; the HA Record Player switch does nothing while the service is stopped). Claude: `PWON` (if in standby), `ZMON`, `SIPHONO`, then a safe level (`MV45` = -35 dB; louder only if the user asks).
3. `send "MS7CH STEREO"`. Record every reply line and its time (expect `MSSTEREO` first, then `MS5CH STEREO`, then the `CV…` burst). The user: JBLs and kitchen both play? Center/sub silent (none wired)?
4. **Mode-change gap** (the main risk): `send "MSSTEREO"`, 10 s, `send "MS7CH STEREO"`, 10 s; twice. The user reports for each direction: the silence length (count or phone stopwatch), any click or pop, a level jump on the JBLs. Gate: if the gap is unacceptable to the user, stop here, decide with the user (rollback: rewire, `STEREO_CONFIG=config/live.toml`).
5. **Kitchen trim** (in 5CH STEREO): `send "CV?"` (record all channels), `send "CVSL 44"`, `send "CVSR 44"` (-6 dB). The user walks between the rooms; adjust in 1 dB steps (`43` = -7, `45` = -5, `445` = -5.5) until the user is happy. Also `send "PSROOM EQ: ?"`, then `send "PSROOM EQ:OFF"`; the user compares.
6. **Per-mode independence:** `send "MSSTEREO"`, `send "CV?"` (FL/FR as before, SL/SR not used), `send "PSROOM EQ: ?"` (STEREO's own); `send "MS7CH STEREO"`, `send "CV?"` (the trim is back).
7. **Per-input check:** `send "SIDVD"`, `send "MS?"` (DVD's own mode), `send "MS7CH STEREO"`, `send "CV?"` → SL/SR = the trim (levels are per mode, not per input). `send "SIPHONO"`, `send "MS?"` → 5CH STEREO (Phono remembers its mode).
8. Leave the amp in 5CH STEREO on DVD (`SIDVD`, `MS7CH STEREO`). Write the final trim (and Room EQ) into `config/all_denon.toml`, set `amp.serial.mode_timeout_s` from step 3/4 (the slowest new-mode line + 1 s margin), commit, push, pull on the container.
9. Switch the config and start: set `STEREO_CONFIG=config/all_denon.toml` in `/opt/scosman-home/stereo_v2/software/.env` (do not print the other values), `systemctl start stereo`, `stereo doctor`, journal clean (no `WARN`/`ERROR`/`Traceback`).

## Part C: the service, from the phone and HA

The user has the phone (AirPlay, Home app) and HA (Kitchen Speakers switch, "Main surround mode", Zone 2 sensors, Fix button). Claude watches:

```sh
timeout 600 journalctl -u stereo -f -n 0 --no-pager -o short-precise | grep --line-buffered -vE "httpx|realtime|metadata buffer|stream type|output format|source format"
```

1. **Stereo:** play to "Stereo". Expect: main on, DVD, "Main surround mode" = 5CH STEREO, JBLs + kitchen; the amp's display shows a digital (PCM) signal. No `surround mode` send at start (the amp was left in 5CH STEREO on DVD). Phone volume moves main; HA Volume slider too.
2. **Kitchen switch:** off while playing → `surround mode STEREO reason switch`, kitchen silent, JBLs same level; on → back. Pause, resume: the switch keeps its state within the session.
3. **Outdoor, with Stereo playing:** play to "Outdoor Speakers" (an AirPlay group with Stereo, then different music). Expect: Zone 2 on, CD, level from the outdoor slider; main untouched. The user checks the outdoor level; slider to 100% → Zone 2 at the cap (-12 dB). Tune the cap with the user (note the value; it goes in the config at the end).
4. **Outdoor stop:** stop the outdoor stream. The 5 min Zone 2 standby runs while steps 5–6 go on.
5. **Record player:** turntable on (Record Player on through the HA automation) → main on Phono, `MS?` read after the input change, a mode set only if Phono's mode differs; kitchen plays. Kitchen switch off/on with the record. Turntable off → main back to Stereo (if playing).
6. **Fix:** press "Fix stereo volume" while Stereo plays. Expect `amp settings` lines for STEREO and 7CH STEREO (only the values that differ are sent; after Part B, probably none), two short gaps if the mode had to change, end in the desired mode.
7. Check step 4: Zone 2 off ~5 min after the outdoor stop (`zone2` off in HA), main still on.
8. **Park:** Kitchen switch off, then stop Stereo. After 5 min: `surround mode 7CH STEREO reason park` **before** main goes off, then standby (`sending PWSTANDBY`). The Kitchen switch is back on (session end).
9. **Clean start:** play to "Stereo" again: `PWON`, DVD, no mode send (no gap at the start, D9).
10. **Outdoor alone from standby:** stop Stereo, wait for standby (or use the wait from step 8 next time), play only to "Outdoor Speakers": `PWON`, `Z2ON`, `Z2CD`; main stays off. Stop it → standby after 5 min.
11. The Home app shows "Outdoor Speakers" as an AirPlay speaker (the old plug with the same name is still there until the deployment phase).

## Part D: finish the live phase

1. Final values into `config/all_denon.toml`: kitchen trim, Room EQ, Zone 2 cap, `mode_timeout_s`. Commit and push on the branch; the container pulls (a restart applies them: ask).
2. `../../../TEST_RESULTS.md`: Parts A–C results, the X-Fi facts from Prep 3, the measured gap.
3. Next day: the 04:00 nightly in the journal (`nightly reset done`).
4. The container stays on the branch until the deployment phase merges it (tell the user, `../AGENTS.md` "Branches").

## Rollback (any time)

Rewire (kitchen back to SB / Zone 2), set `STEREO_CONFIG=config/live.toml`, `git checkout main && git pull --ff-only` on the container, `systemctl restart stereo`.

## User's HomeKit / Homebridge tasks (deployment phase)

- HomeKit automation "outdoor speakers off at 9 pm" → "pause at 8 pm" (the Outdoor Speakers AirPlay speaker), plus a new "pause at 9:30" (D13).
- The TP-Link plug "Outdoor Speakers" (Homebridge "Plug 2", was `PatioSpeakerPlug`): rename or remove it, so the name is only the AirPlay speaker's; delete it from Homebridge if it has no other use.
- Siri: "play … on Outdoor Speakers" (AirPlay) replaces "turn on the outdoor speakers".
