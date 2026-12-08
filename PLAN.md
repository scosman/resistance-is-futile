# Denon AVR-888 RS-232 mod: build plan

> **Status (2026-12-05): done.** The mod is in (R118 bridged, FTDI cable wired to CX901, case closed) and the stereo runs on the serial driver (`software/specs/projects/serial_driver/`). Was parked 2026-11-29 for the IR proof of concept, which stays as the rollback. Stage 0 below is from before the IR work and is not tracked here.

Goal: add serial (Denon RS-232 protocol) control to the AVR-888 by tapping the main processor's serial lines at the unused header CX901, so Home Assistant can set exact volume, power and input. The 888 runs the same firmware as the AVR-2308CI (CPU part 00D GEN 8610) but omits the serial chip and DB-9 port.

Current working pinout (CX901, counted from the top of the p.94 foil drawing = from the bottom on the real board and in the manual photo; not JST pin numbers): **pin 3 = processor TX (pin 31, TXD1), pin 4 = processor RX (pin 32, RXD1), strongly confirmed from the drawings (2026-11-30)**; pin 5 = ground and pin 7 = 5V through R175 (pretty sure from the drawings; never connect pin 7). Meter checks still confirm all four. Details: docs/FINDINGS.md items 6–7.

Background and evidence: see [docs/FINDINGS.md](docs/FINDINGS.md).

## 0. Verify the software plan (before buying anything)

A working serial link is useless if the software side doesn't come together, so prove the full stack first. This folder becomes the repo: it's the seed of the real software.

- [ ] TODO: initialize the repo.
- [ ] TODO: AirPlay receiver: shairport-sync (AirPlay 2) in a Proxmox container, output to the MacBook's optical port. Confirm it appears in the Home app, Siri "play X on the stereo" works, and the received format (AAC vs ALAC) shows in the logs.
- [ ] TODO: start/stop signals: confirm shairport-sync publishes active start/end and volume over MQTT (or its run-script hooks) reliably, including after long idle.
- [ ] TODO: Home Assistant side: confirm the Denon RS-232 integration works with model AVR-2308CI and supports setting an exact volume (not just steps). Test without hardware against a fake receiver on a virtual serial port.
- [ ] TODO: automations: power on + select input on play, standby after a timeout only if still on our input, AirPlay volume mapped to a capped Denon range.
- [ ] TODO: decide the end-to-end design and what lives in the repo (configs, automations, test harness).

## 0.5 Free checks before buying (run in parallel with stage 0)

- [ ] Look inside the amp (unplugged): top cover + right side panel off. Confirm CX901 is a 10-pin 2.0 mm header, check clearance for a plug, note which way pin 1 faces. Do the pin-5 ground continuity check while there.
- [ ] Find a USB DAC with optical out (basement). Plug it into the Proxmox host, run `aplay -l`; if it shows up, plan A audio is confirmed. It must also have analog outputs: confirmed that Zone 2 cannot play optical/coax sources (AVR-888 owner's manual), so Zone 2 needs the DAC's analog out into an analog input (e.g. CD). See docs/research/prior_art_serial.md.
- [x] Re-trace which of CX901 pins 3/4 is TX vs RX: pin 3 = TX (pin 31), pin 4 = RX (pin 32). See docs/FINDINGS.md item 6.
- Note: the serial parts are cheap and AliExpress is slow, so ordering them now, in parallel with research, is reasonable. The research gate mostly affects the software and the DAC choice.

## 1. Buy

- [ ] **CX901 plug**: JST PH, 2.0 mm pitch, 10-pin female housing (PHR-10) with pre-crimped wires, 24–28 AWG. Half confirmed (Denon "10P CON.BASE(KR-PH)" = PH/KR-compatible header). Pending: validate AliExpress link.
  - Check the listing says 2.0 mm (not JST XH 2.5 mm or ZH 1.5 mm).
- [ ] **USB adapter**: buy by criteria, not model (availability varies). Candidate: DTECH 3 ft FTDI USB-TTL cable, 5V 6-pin, FT232RL, [amazon.ca B08G1LCSNT](https://www.amazon.ca/dp/B08G1LCSNT): listing states 5V logic-level UART signals; 0.1" 6-pin socket (FTDI TTL-232R-5V layout). Backup: DSD TECH SH-U09C ([B07BBPX8B8](https://www.amazon.ca/dp/B07BBPX8B8)), jumper to 5V.
  - Must: FTDI chip (FT232R / FT232RL / FT232RNL), and **signal (TTL) level 5V**: fixed 5V, or a jumper/switch set to 5V. The listing must say the TTL/logic level is 5V; "VCC 5V" alone means nothing (e.g. DSD TECH SH-U09G is 3.3V TTL with a 5V VCC wire: no).
  - Prefer: cable form with flying leads or a 0.1" socket, so it splices easily to the PH pigtail.
  - Examples that fit: FTDI's own TTL-232R-5V cable; DSD TECH SH-U09C / SH-U09C2 (jumper to 5V); SH-U09C5 works but is a dongle with no cable.
  - Not an RS-232/DB-9 adapter. Avoid 3.3V-only (CP2102/CH340) boards.
  - Never connect the adapter's own 5V/VCC wire.
  - Usual FTDI colours (check the label): black GND → CX901 ground; orange TXD → CX901 pin 4 (amp RX, via 1 kΩ while testing); yellow RXD → CX901 pin 3 (amp TX); red VCC, brown CTS, green RTS → unused.
- [ ] Small extras: 1 kΩ resistor (series on adapter TX during pin hunting), fine test hooks, multimeter.

## 2. Research (while waiting for parts)

- [x] Re-trace which of CX901 pins 3 and 4 is TX (processor pin 31, TXD1) and which is RX (processor pin 32, RXD1): pin 3 = TX, pin 4 = RX. Path: IC105 pin 31 → JV21, pin 32 → JV20 → series resistors (R162–R165 group) → CX901 pins 3/4. The listening test in stage 4 double-checks it.
- [x] Wait for parts.

## 3. Case open (amp unplugged)

- [x] Unplug and wait several minutes for the power-supply capacitors to discharge. Remove top cover and the right-hand side panel (as seen from the front).
- [x] Find CX901 behind the PWB holder; confirm the label and 10 pins. Note its pin-1 mark so "3, 4, 5 from the bottom" maps to real pin numbers.
- [x] Check whether the PH plug fits and seats without hassle (probably a vertical top-entry header). Fallback: solder wires to the header pins from the back.
- [x] Ground: continuity from pin 5 to the chassis. Also confirm pins 3 and 4 do NOT beep to ground (expect a resistor's worth of resistance from pins 3/4 back toward the processor, not a beep).
- [x] Voltages (amp plugged in, black probe on the chassis): DC volts on all 10 pins, in standby and on. Expect pin 7 ≈ 5 V (via R175), pin 5 = 0 V, pin 3 ≈ 5 V when on (UART idles high). (The research expected ≈ 0 V in standby from the CPU pin table; with R118 bridged the amp answers `PW?` in standby, L2: standby is for the power amp circuits, not the CPU.) Note any other pin at 5 V and keep clear of it.

## 4. Live test and install

- [x] Listening test at 9600 baud on pin 3 (confirm TX), then send `PW?` through 1 kΩ on pin 4 (confirm RX).
  - Hardware: the 5V FTDI adapter, a computer with a serial terminal (`screen /dev/ttyUSB0 9600`), the PH plug or test hooks, multimeter, 1 kΩ resistor.
  - Listen step uses only two wires: adapter GND → CX901 ground, adapter RX → pin 3. Amp on (the research expected TX held low in standby; with R118 bridged the amp answers in standby, L2). Turn the volume knob, watch for `MV…`. If nothing, try pin 4 before concluding (the drawing could be wrong).
- [x] Listening and talking test (2026-12-05, `software/proxmox/serial/l0.sh`): works only after the strap fix below. Results: `software/TEST_RESULTS.md` (Serial).
- [x] **Solder a bridge across R118** (underside of the main CPU board, next to IC105; never R116): the SET_OPTION strap at the 2308CI value, which turns the serial port on. Read once at mains power-up, so without it the amp is an 888 again after the next unplug. `docs/FINDINGS.md` items 12–15, images `docs/images/r116_r118_set_strap_*.png`.
  - Done 2026-12-05: R118 0 Ω, R116 not bridged, `l0.sh` control works after a cold start; sets accepted 6.1 s after PWON, as before.
- [x] Check the amp settings the stereo relies on (Power On Level = Last, the AirPlay input, Zone 2 enabled and its source, Speakers A/B), in case the strap reset them. On-screen menu; case closed is fine. **Confirmed by the user 2026-12-05** (Zone 2 trim found at 0 dB, kept).
- [x] **Zone 2 channel trim changed.** **Closed 2026-12-05: accepted as is, no curve change** (the user: the kitchen was too quiet before). Zone 2 L/R trim is no longer -2 dB (it was -2 dB when the curves were set: `docs/bench_ir_presets.md`); it is now **0 dB** (user, 2026-12-05), so Zone 2 is 2 dB louder at the same level. Adapt the Zone 2 volume curve to it: `software/config/common.toml` `amp.zones.zone2` `min_db`/`cap_db` (-70 / -19), `zone2_offset_db` (-11.5 in `config/live.toml` and `config/option1.toml`), the tests and specs that use these values, and the L2 check "Zone 2 = main − 11.5 dB" in `software/specs/projects/serial_driver/live_runbook.md`. Alternative: set the trim back to -2 dB at the amp and keep the curves.
- [x] Permanent wiring: black → pin 5, yellow → pin 3, orange → 1 kΩ → pin 4 (pigtail red), joints soldered and heat-shrunk; the FTDI's red (USB 5 V), brown and green insulated one by one; cable away from the heatsink and mains, tied down, strain relief at the exit; final `./l0.sh query` after closing. **Done 2026-12-05: wired, case closed, `./l0.sh query` works.**
- [x] Amp back in place, the FTDI USB into `cellar`, then L1 (`software/specs/projects/serial_driver/live_runbook.md`; `install-host.sh --serial-number ABBLF71X`). **L1 passed 2026-12-05** (`software/TEST_RESULTS.md`, Serial L1). Next: L2.
- [x] Permanent cable routing and reassembly (2026-12-05).
- [ ] Proxmox USB passthrough and the stereo app on serial: the serial_driver live stage L1–L3 (the app drives the amp itself; no Home Assistant Denon integration needed).

## Reference

| Item | Detail | Where |
| --- | --- | --- |
| Board | 1U-3857-1 MAIN CPU UNIT (888 assembly 1U-3857I), single-sided, lies flat behind heatsink | Manual p.93–94, p.14 Picture A/I |
| Processor | IC105 M30879FLBFP, part 00D GEN 8610 (same on 2308CI) | p.58, p.118/121 |
| Serial pins | 31 = TXD1, 32 = RXD1; 41/42 = programming mode, leave alone | p.58 |
| Logic level | 5V (CPU VCC +5V; HIN202 on 2308CI runs at 5V) | p.58, p.68 |
| Header | CX901, 10P CON.BASE(KR-PH) = JST PH 2.0 mm (likely B10B-PH-K, top entry) | p.120/123 |
| Jumpers | JV20/JV21 carry the serial lines toward CX901 | p.93 |
| Protocol | Denon AVR control protocol v5.4.0 (AVR-888), 9600 8N1, CR-terminated | [ManualOwl](https://www.manualowl.com/m/Denon/AVR-888/Manual/170519?page=1) |

Manual: [Denon AVR-2308CI/AVR-888/AVR-2308/AVC-2308 service manual](https://www.manualslib.com/manual/947822/Denon-Avr-2308ci.html) (we used Ver. 4). Page numbers above are the manual's printed page numbers. Annotated drawings: [docs/images/](docs/images/).
