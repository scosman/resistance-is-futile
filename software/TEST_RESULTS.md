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

## Serial (L0 on the bench, Mac + FTDI `ABBLF71X`, 2026-12-05)

The serial driver's live stage ([`specs/projects/serial_driver/live_runbook.md`](specs/projects/serial_driver/live_runbook.md)). Details and the hardware story: [`../docs/FINDINGS.md`](../docs/FINDINGS.md) items 11–15.

- **As shipped, the 888 doesn't run its UART** (CX901 pin 3 at 0 V with the amp on, nothing heard or obeyed). **Fixed by the SET_OPTION strap: R118 bridged** (2308CI value), read once at mains power-up. Pin 3 then idles at 4.99 V.
- Wiring: GND → pin 5, adapter RX (yellow) → pin 3, adapter TX (orange) → 1 kΩ → pin 4. Adapter TTL level 5.15 V.

| Check | Result |
| --- | --- |
| Listen (knob, input change) | Clean lines: `MV435` + `MVMAX 98` per 0.5 dB click; input change sends `PSFRONT A`, `SICD`, `MSSTEREO`, `SDAUTO`, `DCAUTO`, `CV.. 50` ×9, `MVMAX 98` |
| `PW?` | `PWON`, `MUOFF`, `Z2MUOFF`, `MUOFF` |
| `ZM?` / `MV?` / `SI?` / `MU?` | `ZMON` + `MUOFF` / `MV43` + `MVMAX 98` / `SICD` / `MUOFF` |
| `Z2?` | `Z2SOURCE`, `Z240`, `Z2OFF` (source, level, power) |
| `MV44` | display -36 dB; echoed `MV44` + `MVMAX 98` |
| `Z2ON` / `Z235` / `Z2OFF` | Zone 2 on, -45 dB, off; echoed `Z2ON` (+ `Z2MUOFF`, `PSFRONT A`) / `Z235` / `Z2OFF` |
| `PWSTANDBY` | standby; `PWSTANDBY`, `ZMOFF` |
| `PWON` from standby | **wakes the amp** (no IR wake fallback needed) |
| After `PWON` | burst `PWON`, `ZMON`, `MUOFF`, `Z2MUOFF`, `MUOFF`, `PSFRONT A`, `MV44`, `MVMAX 98` within 0.2 s; `MV?` answered from +0.2 s; `MSSTEREO` at +3.0 s and +4.7 s. Main came back on; Zone 2 (off before) stayed off |
| Parser | every line above parses as the driver expects (`MVMAX`, `PS`, `MS`, `SD`, `DC`, `CV` as ignored lines) |

Mac/`l0.sh` only: back-to-back `l0.sh` calls sometimes hung opening the port (Ctrl-C and a retry worked). The service holds the port open on Linux, so this doesn't apply there.

**Sets after `PWON`:** measured in one process (`l0.sh wake-set MV40`: `PWON`, then `MV40` every 0.25 s until echoed), five runs: first accepted at 6.09–6.15 s after `PWON`, echo 40 ms after the send. Before that, sets are dropped silently (no echo); queries are answered from +0.02 s, and `MSSTEREO` arrives at ~2.9 s and ~4.7–5.0 s. `amp.serial.settle_s` = 6.5. This matches the ~6 s the amp ignored IR after waking. **A set to the level a zone already has is never echoed** (`wake-set` with the amp already at -40 dB ran until stopped).

2Way Remote (Option Setup, visible in 2308CI mode): "Not Used", left as is.

R118 bridge soldered (2026-12-05): 0 Ω across R118, R116 not bridged (VREF ≈ 259 Ω to ground in-circuit); after a mains cold start, `l0.sh` control works; `wake-set MV42` accepted 6.10 s after PWON (echo at 6.14 s), unchanged.

Permanent wiring done and case closed (2026-12-05): joints soldered and heat-shrunk, 1 kΩ in series on pin 4, unused FTDI wires insulated; `./l0.sh query` works with the case closed.

Open: check the amp settings the stereo relies on (Power On Level = Last, the AirPlay input, Zone 2), in case the 2308CI strap reset them.

## Serial (L1 in container 120, 2026-12-05)

Host: `install-host.sh --serial-number ABBLF71X` and `serial-passthrough.sh 120` on `cellar`, container rebooted. Container checkout on `claude/inspiring-shannon-ls18nj` (`3ae990f`), `install.sh` re-run: `stereo` is in `dialout`, the service stays on IR. The MCE IR transceiver is unplugged, so `stereo doctor` fails only "LIRC open" (`/dev/lirc-mce` is the empty placeholder of a missing bind source): expected.

| Check | Result |
| --- | --- |
| Node | `/dev/stereo-serial/denon-serial`, `crw-rw---- root dialout 188,0` |
| `l0.sh send PWON` (root, `DEV=` the node) | wakes the amp; usual burst |
| `stereo serial query` (as `stereo`) | amp on, main on, input AUX (left there by hand), -40 dB; Zone 2 off, -45 dB; every line parses (`MVMAX 98` not parsed, as designed); 0.7 s for the full read |
| `stereo serial test-power` | from standby: `PW?` answered `PWSTANDBY` in 17 ms; `PWON` answered in 22 ms; "settle" 0.06 s (query time, see the backlog item); its `MV40` probe was the current level, so no echo ("not confirmed"), as known from L0; back to standby |
| `stereo serial test-volume --zone both` | main -50/-40/-60/-45 dB confirmed in 35–41 ms; Zone 2 the same in 27–36 ms; display not watched (user away) |
| `stereo serial listen` | knob: `MV355`…`MV37`…`MV35` parse (half-dB steps); Zone 2 level `Z236`/`Z237`/`Z235`; Zone 2 power from the remote: `Z2OFF`, then `Z2ON` + `Z2MUOFF` + `PSFRONT A` (two cycles); input change: `SICD` + the usual burst; new lines `XMCH NAME`, `XMARTIST`, `XMTITLE`, `XMXMID`, `XMSIGNAL NOSIGNAL` (XM tuner, space-padded) after `Z2SOURCE`: not parsed, as wanted |
| FTDI unplug/replug on `cellar` during `listen` | `link down`, `link up` 4.0 s later (the user waited ~5 s before the replug), knob lines at once after; no container restart |

- **`PW?` is answered in standby** after a serial `PWSTANDBY` (twice here). Before the first `PWON` of this session (amp in standby since the bench), a raw `PW?`/`MV?` from root got no reply; that test was a quick shell read and may itself be the reason. L2's mains check will show whether an idle amp answers `PW?` after a real standby.

**L1 passed.**

## Serial (L2, the full app on serial, 2026-12-05)

`config/live.toml` `amp.driver = "serial"` (`c4eee82`); `stereo doctor` clean (IR checks skipped; port checks skipped while the service holds the port).

| Check | Result |
| --- | --- |
| Play from standby (amp in standby by the remote) | works: wake, both zones on, CD, levels; first state read 7 s after the session took the zones (`PWON` + 6.5 s settle) |
| Knob, then phone volume | knob lines logged "changed at the amp"; the next phone volume set main exactly to the curve (AirPlay -17.89 dB → -43.5 dB) |
| Amp settings (on-screen menu) | confirmed by the user (Power On Level, Zone 2 enabled and source, Speakers A/B) |
| Record player on (HA), knob | Record Volume slider follows the knob |
| FTDI unplug ~8 s while playing | link down, "Amp connected" off, link up and on again, no restart. **Defect:** the first `PW?` after link up got no reply, the service took the amp (on) as standby and stopped polling; restart fixed it. Backlog (serial_driver) |
| `PW?` in standby (remote button) | answered `PWSTANDBY` in 17 ms, 3 of 3: the amp is not silent in standby |
| iPhone volume, big jump (≈30% → 80%) | "almost instant" (user), far faster than IR; exact: AirPlay -12.00 dB → main -31.5 dB, Zone 2 -43.0 dB (main − 11.5) |
| Siri "set volume to 50" | Siri misbehaved; it may have worked after a long delay (set 10%), likely not this service (user); not looked into (AirPlay volume events aren't in the INFO log) |
| HA Fix while playing | read main -30.5 / Zone 2 -42.0 (1 dB off), set both back to the curve; done in 0.5 s. Record Volume in HA jumped: backlog (record player options) |
| Amp mains off/on (smart plug) | **skipped by the user**: a mains flip is hard on the stereo; Fix is the recovery |
| Pause → standby | standby at exactly 5 min (user, in HA); log: `standby` both zones at 23:15:32; status: both off, resume levels kept (-31.5 / -43.0 dB, CD) |
| Resume from standby | audio back after the usual 6–7 s (user); state read 7.0 s after the session took the zones (main on; Zone 2 off from the standby), then Zone 2 on: both at the resume levels |
| Remote: Zone 2 off while playing, input change | **dropped by the user**: not a real-use case; Fix realigns if needed |
| Nightly | check the log on 2026-12-06 |

## All speakers on the Denon (live phase, `specs/projects/all_speakers_denon/live_runbook.md`)

### Prep (container 120, 2026-12-07)

| Check | Result |
| --- | --- |
| Branch | container on `all-speakers-denon` (`1d4b702`), no restart; the old `live.toml` still runs. No install, dependency or unit changes on the branch |
| `config/all_denon.toml` | loads on the container: serial, surround `7CH STEREO` / `STEREO`, Zone 2 cap -12 dB, main input `dvd`, record player main only; targets `stereo` (main, `hw:CARD=HD,DEV=1`, 7000), `outdoor` (zone2, `hw:CARD=HD,DEV=0`, 7002) |
| X-Fi `DEV=0` (analog, `stream0`) | 48 or 96 kHz, 16 or 24 bit; no 44.1 kHz (shairport's `output_rate = 48000` fits) |
| X-Fi `DEV=1` (optical, `stream1`) | 44.1, 48 or 96 kHz, 16 or 24 bit formats offered (bit depth on the wire not measured) |
| X-Fi `DEV=2` (`stream2`) | same USB interface and endpoint as `DEV=1` (altsets 7–8, 44.1 / 48 kHz, "Bits: 0"): the S/PDIF non-PCM (encoded) mode. Not usable at the same time as `DEV=1`; not used |
| `aplay -l` | lists the cards as the `stereo` user; as root "no soundcards found": container root can't open `/dev/snd` (known since L1, see Setup); no effect on the service |

### Part A: at the amp (2026-12-07)

| Item | Result |
| --- | --- |
| Wiring | kitchen → Surround L/R; X-Fi optical → Denon **OPT 2**; JBLs unchanged on Front B. **Outdoor (SB / Zone 2) not wired yet** (later, before the outdoor checks) |
| Menu | Amp Assign = ZONE2; speakers: center None, sub None, surround Large; distance all 12 ft; Room EQ (Audyssey) OFF; Tone Defeat ON |
| Input Assign | per source, not a table (owner's manual p.34–37: Menu → 3. Input Setup → source shown in the title → 1. Assign → Digital In). **DVD/HDP → OPT2** (serial code `DVD`, so no config change) |
| Optical test | `speaker-test -D hw:CARD=HD,DEV=1 -c 2 -r 48000 -t pink` (main on DVD, -46 dB): plays on the JBLs, left and right. One side sounds quieter (user; to look at later, maybe wiring). Trims all 0 dB, so not the amp's channel levels |

### Part B: bench, record player on Phono, service stopped (2026-12-07)

| Check | Result |
| --- | --- |
| `SIPHONO` | echo after **1.05 s** (after `PSFRONT B`), then `MSSTEREO`, `SDANALOG`, `DCAUTO`, the `CV` burst (all 9 channels), `MVMAX 98`. The mode was the same (STEREO) and the `MS` + `CV` lines came anyway: **rule E does not hold on this amp** (harmless: the service reads `MS?` after each input change). `SIDVD` the same, plus 2 more `MSSTEREO` lines at +1.5 s and +1.7 s |
| `MS7CH STEREO` | → `MS5CH STEREO` at **1.05–1.08 s** (5 runs), then the `CV` burst. No old-mode line first (rule G not seen). Kitchen plays, JBL level unchanged (user) |
| Mode-change gap | **~0.4 s** silence each way, no click reported (user, 2 × each direction). Accepted for the Kitchen switch; the park mode (D9) keeps it off the normal start |
| Kitchen trim | `CVSL 44` / `CVSR 44` = **-6 dB**: right (user, main at -20 dB). A `CV` set is answered with the whole `CV` burst, not one echo line |
| Room EQ | `PSROOM EQ:OFF` in STEREO and in 5CH STEREO |
| Per mode | STEREO: SL/SR read 0 dB (not used, rule C); 5CH STEREO: the -6 dB trim back |
| Per input | DVD (in STEREO) → `MS7CH STEREO` → SL/SR -6 dB: levels are per mode, not per input. Phono kept 5CH STEREO. Both DVD and Phono left in 5CH STEREO |
| Timeouts | `config/all_denon.toml`: `reply_timeout_s = 1.5` (the `SI` echo is ~1.06 s, over the 1.0 s default), `mode_timeout_s = 2.5` |
| Other lines | `PSFRONT B` (Speaker B) before many replies; `MVMAX 98` after `MV` and `CV?` replies: not parsed, harmless |

### Part C: the service (`config/all_denon.toml`, 2026-12-07)

| Step | Result |
| --- | --- |
| 1. Stereo | main on DVD (optical) in 5CH STEREO, JBLs + kitchen; **no mode send at start**; phone and HA Volume move main. One-off: the first start jumped from the bench level (-20 dB) to the curve level ~1 s after `SIDVD` (input before level when main is already on); not a normal case, no fix wanted (user) |
| 2. Kitchen switch | off → `surround mode … STEREO reason=switch`, on → `7CH STEREO`; ~0.4 s gap each way (Part B); pause/resume keeps the state (2b) |
| 3. Outdoor with Stereo | Zone 2 on CD, follows the outdoor slider, main untouched. **Curve tuned live:** cap -12 too quiet, -2 too loud → **`cap_db = -9`**; `min_db` -70 → **-47** (the old 50% ≈ the new 20%) |
| 5. Record player | Phono in 5CH STEREO (no send: Phono was already 5CH); Kitchen off/on works; off → back to Stereo, `7CH STEREO reason=input` (DVD had STEREO from the earlier kitchen-off: the known rare case) |
| 6. Fix | `STEREO` then `7CH STEREO` (reason=fix), `amp settings … sent=[]` both modes (already right after Part B), ended in the desired mode, done in 4 s |
| 7. Outdoor standby | Zone 2 off 5 min after the outdoor stop (then the old 300 s) |
| 8. Park | Kitchen off, pause; at the standby `7CH STEREO reason=park` before main off; the Kitchen switch back on. No `sending PWSTANDBY`: the amp goes to standby by itself when the last zone goes off |
| 9. Clean start | Stereo from standby: `PWON`, DVD already 5CH, no mode send, no gap |
| 10. Outdoor alone from standby | **Defect found and fixed:** `PWON` loop every ~7 s (the wake brought main back; main's `ZMOFF` came before `Z2ON`, the amp auto-standbys at the last zone off). Fix `60bf245` (zones wanted on are stepped first; the fake models the auto-standby). Retest: one `PWON`, outdoor plays |
| 11. Home app | "Outdoor Speakers" shows as an AirPlay speaker |
| Timers (user) | `standby_delay_s` 300 → **60** in `all_denon.toml` (standby, Kitchen session end, outdoor standby); record player off detection 30 s → **5 s** (`../ha/record_player_plug.yaml`, the user pastes it into HA) |
| Log noise | the user's own outdoor volume changes show as `changed at the amp zone=zone2` (e.g. `Z238`, `Z256`, `Z253`); levels right. Backlog |
| Nightly | check the log on 2026-12-08 |
