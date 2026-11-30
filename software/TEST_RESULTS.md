# Live test results

Findings from the live stage (L1–L3 in [`specs/projects/ir_poc/implementation_plan.md`](specs/projects/ir_poc/implementation_plan.md)), on the real hardware. The bench test before the build is in [`../docs/bench_ir_presets.md`](../docs/bench_ir_presets.md).

## Setup (L1, 2026-11-29)

- Proxmox host `cellar`, kernel 6.17.2-1-pve. Container 120 (`stereo`, Debian 13.1) at 192.168.1.37, made with `create-container.sh --lirc`. HA at 192.168.1.31.
- `install.sh`: NQPTP 1.2.9, shairport-sync 5.6.3 (AirPlay 2, smi11).
- `stereo doctor` clean, with the service running too (AirPlay advertising, NQPTP start order).
- Config `config/live.toml`: Option 1 without the outdoor target, AirPlay name "New Stereo" while the old system still used "Stereo"; renamed to "Stereo" on 2026-11-29 (the new system is in use).
- Outdoor target deferred: no outdoor DAC plugged in yet, and the plug is a TP-Link in Homebridge, not in HA.
- X-Fi HD is ALSA card `HD` (`hw:CARD=HD,DEV=0..2`). Container root can't open `/dev/snd` (unmapped host owner), the `stereo` user (audio group) can; `stereo doctor` now checks outputs as that user.
- HA shows the "Stereo" MQTT device with all 11 entities once HA's MQTT integration is added.

## USB IR transceiver (MCE OVU4003, mceusb)

`irtx doctor` ok: 2 selectable emitters, carrier 20–100 kHz settable, unmodulated supported, blocking send.

### Write limits

The same as the kernel's; mceusb adds none. The defaults in `[ir.lirc]` and irtx stand.

| Test | Result |
| --- | --- |
| 1023 timings | accepted |
| 1025 timings | EINVAL |
| 499 ms air time | accepted |
| 501 ms air time | EINVAL |
| one 498 ms space | accepted (no `max_space_us` needed) |
| even number of timings | EINVAL (a write must end on a mark) |
| write duration | air time + 1–7 ms (blocks until sent) |

### Emitter jacks

The jack marked 2 on the transceiver is emitter 2 in software (`--emitter 2`).

### Paths

| Code | Path A: cable in REMOTE CONTROL IN (emitter 2) | Path B: LED on the front IR window (emitter 1) |
| --- | --- | --- |
| MAIN_VOL_DOWN / MAIN_VOL_UP | works, 38 kHz and unmodulated | works |
| ZONE2_ON / ZONE2_OFF | works | works |
| MAIN_OFF | works | works |
| POWER_OFF | works | |
| MAIN_ON from standby | **ignored** (38 kHz and unmodulated) | works |
| POWER_ON from standby | **ignored** | |

- **REMOTE CONTROL IN works, but not for the ON commands:** the amp ignores it in standby, so path A alone can't wake the amp.
- The front IR sensor stays active with the cable plugged in (the handheld remote works).

### Decision (for now)

LED only: `ir.lirc.emitters = "1"`. It is the only path that wakes the amp, it does every code tested, and one transmitter never sends a frame twice. If the LED turns out unreliable, see the emitter split in [`BACKLOG.md`](BACKLOG.md).

## Press gap (L2, `stereo ir test-volume`, USB/LED, 2026-11-30)

Each run: zone on, -40 dB preset, then the pattern. A press is ~154 ms of frames (N, I, N); the gap is the idle time after it.

| Gap | Zone | Pattern | Expected | Display |
| --- | --- | --- | --- | --- |
| 300 ms | main | up × 20 | -30.0 | -30.0 |
| 150 ms | main | up × 20 | -30.0 | -30.0 |
| 75 ms | main | up × 20 | -30.0 | **-8.5** (held key: the amp accelerated, 63 steps for 20 presses) |
| 100 ms | main | up × 20, 4 runs | -30.0 | -30.0 (4 of 4) |
| 100 ms | main | reverse × 20 | -35.0 | -35.0 |
| 100 ms | main | down × 20 | -50.0 | -50.0 |
| 100 ms | zone2 | up × 10 | -30.0 | -30.0 |

Result: `ir.press_gap_ms = 100`. A 4-press chunk is now about 1 s.

- A too-short gap doesn't lose presses: the amp sees a held key and accelerates (3.15× the climb at 75 ms). `test-volume`'s cap check allows for only 2× (see [`BACKLOG.md`](BACKLOG.md)).

## Settle delay (L2, `stereo ir test-settle`, USB/LED, 2026-11-30)

Main from standby (Zone 2 off), 20 volume ups every 500 ms from -40 dB: the display ended at -36.0 dB, so the first 12 were ignored: **~6 s settle**, the same as the bench test. `amp.settle_s = 7.0` stays (1 s margin).

## AirPlay, Option 1 layout A (L2, 2026-11-30)

X-Fi analog out into the Denon's CD input; one target "New Stereo" drives both zones (Zone 2 = main - 11.5 dB).

- **Start from standby, state unknown (slow path):** works, audio plays. MAIN_ON, 7 s settle, ZONE2_ON, CD in both zones, -40 dB preset in both, then steps to the phone's level in alternating chunks of 4 (main -47.5, Zone 2 -59 for a ~30% phone volume). Stream AAC 48 kHz, output 48000/S24_3LE.
- **Fix (HA button, paused):** -40 dB preset in both zones, then steps to the AirPlay level; display matched exactly (main -52.0, Zone 2 -64 for AirPlay -22.2).
- Fix while *playing* only drops (floor anchor when below every preset), so after a manual dial turn *up* it can't realign; pause first, then Fix.
- **Amp setting needed:** main had no sound on CD because a digital input was assigned to CD (the selector showed "DIGITAL"); Zone 2 always plays analog. Fixed on the amp: Input Setup → Digital In Assign → CD = OFF. Required for audio path A.
- **iPhone volume buttons:** both zones follow; N ups then N downs return to the same level. Speed: chunks of 4 alternate between the zones, so main moves ~1 dB/s while Zone 2 also moves (~2 dB/s alone); a big change takes 10–20 s. Accepted for now.
- **Siri volume:** works, display exact. Siri percent isn't linear in AirPlay dB at the low end: 30% → -23.92 (linear: -21), main -55.5 / Zone 2 -67.0; 50% → -14.54 (linear: -15), main -36.5 / Zone 2 -48.0.
- **Pause → standby:** 5 min after the pause, a repair per zone: -40 dB preset, steps back to the pause level (main -51.5, Zone 2 -63), inputs already CD, then ZONE2_OFF and MAIN_OFF (02:05:51–02:06:04). The amp's smart plug showed power use way down.
- **Resume from standby (fast path):** only MAIN_ON, then ZONE2_ON after the settle; no input or volume codes. Audio back after ~7 s.
- `ir.chunk_presses = 1` (was 4): chunks only helped the ESP32 (one network call per chunk); LIRC writes one press at a time anyway, so the target is re-read after every press and a reversal starts at the next press.
- Open: "metadata buffer overflow, dropped" warnings (6–8 at a time) at session start and pause, with cover art already off. Events still arrive; cause not found yet.

### Now playing and control from other devices (2026-11-30)

shairport-sync can't pass now-playing info or control to devices other than the sender (unknown part of the AirPlay 2 protocol; [discussion #2181](https://github.com/mikebrady/shairport-sync/discussions/2181), [#2262](https://github.com/mikebrady/shairport-sync/discussions/2262)). In practice that changes nothing here: the old Belkin (certified) gives the same results from the Mac (old macOS).

| Sender | Controller | Result |
| --- | --- | --- |
| Mac | the Mac (Control Center) | works |
| Mac | iPhone (Home app, Control Center, lock screen) | nothing shows (same on the Belkin) |
| HomePod ("Hey Siri, play X on Stereo") | iPhone | works: art, controls |
| any | Home app tile | no title, art or state (known, cosmetic) |

The usual flow (Siri on a HomePod, then the iPhone as the remote) works: the iPhone controls the HomePod, which is the sender. Not a blocker.

## ESP32: out (2026-11-30)

The user removed the ESP32 IR blaster: the USB transceiver (`ir.transport = "lirc"`) is the transmitter. The ESP32 comparison in L2 is dropped; cleanup is in [`BACKLOG.md`](BACKLOG.md).

## Outdoor target (2026-11-29)

- **X-Fi headphone jack: not a separate output.** The USB descriptors show one analog path: USB stream → feature unit 2 (`PCM Playback Volume`, -64..0 dB) → one output terminal. The line out and the headphone jack share that stream, so the headphone jack plays the Denon's audio. The front knob is a USB HID device (`kbd` handler), not a mixer control. `DEV=1` and `DEV=2` are both the S/PDIF endpoint (`DEV=2` is the non-PCM mode).
- **MacBook onboard audio (card `PCH`, CS8409):** no playback volume or switch controls; on this MacBook the headphone jack is behind a second codec the mainline driver doesn't set up. Not used.
- Decision: a second USB DAC (`CARD=OUTDOOR`), with shairport-sync software volume.
- Homebridge at 192.168.1.28:8581: Homebridge 2.0.2, homebridge-config-ui-x 5.23.0; `sessionTimeout` 788400000 s (25 years), not inactivity-based, so one login token lasts. `/api/auth/check` and `/api/accessories/<id>` need the token (401 without).
- **Plug (2026-11-30):** TP-Link HS103 "Outdoor speakers" (Homebridge "Plug 2", `plug_accessory` `091918d4…966e`; the "Outdoor Speakers" switch is an old dummy). `HomebridgeRest.switch` from the container: off/on, state read back each time, and the user's dashboard followed both. Left off.
