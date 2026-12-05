# How we got here: findings

The overall build: shairport-sync (AirPlay 2) on Proxmox feeding the Denon AVR-888 over optical, with Home Assistant turning the amp on/off and mapping AirPlay volume to the amp. Exact volume and power control need RS-232, which led to the CX901 mod. Plan and checklist: [../PLAN.md](../PLAN.md).

## Audio path

- AirPlay 2 from the iPhone Music app has historically been AAC 256, not lossless. shairport-sync 5.6 added 48 kHz ALAC reception; check its logs to see what actually arrives.
- Hi-res is not possible over AirPlay. A lossless alternative (Apple TV 4K plus a fake CEC receiver translating volume to serial) is parked as a later option.

## Amp control

- IR only gives relative volume steps with no feedback. RS-232 gives exact volume (half-dB steps), power, input and live state.
- Home Assistant has a built-in Denon RS-232 integration (since 2026.5) using the `denon-rs232` library. The 888 isn't listed by name; its twin AVR-2308CI (`AVR_2308CI`) is. The library sets absolute volume in dB (-80.0 to +18.0, 0.5 dB steps).

## From the service manual and research

1. The 888 has no RS-232 port (rear panel checked), but it shares a service manual with the AVR-2308CI, and Denon published an RS-232 protocol doc for the AVR-888.
2. Main processor IC105 has serial pins 31 (TXD1) and 32 (RXD1) labelled "RS232C". The 2308CI adds only a level converter (IC104 HIN202), the DB-9 (JK101), a power switch (TR103/104) and capacitors; the 888 omits exactly those (parts lists p.118–123).
3. The 888 uses the same pre-programmed processor part (00D GEN 8610) as the 2308CI and the European 2308, so the serial-control firmware is present.
4. The board is single-sided: the top-side drawing (p.93) is the underside copper seen through the board, and "JV" parts are wire jumpers on top.
5. CX901, a 10-pin "CON.BASE(KR-PH)" header (JST PH 2.0 mm), sits at the board edge near the processor. Likely a factory programming header: this processor family (Renesas M32C/87) programs over the same UART1 pins. Not confirmed by any source. Denon documents flash-writing jigs on sibling models (e.g. AVR-1910, 8-pin cable), not on this one.
6. **Confirmed (2026-11-30), TX/RX resolved:** CX901 pin 3 = processor pin 31 (TXD1, processor transmit); CX901 pin 4 = processor pin 32 (RXD1, processor receive). Path: pin 31 → JV21 → series resistors (R162–R165 group) → CX901 pin 3; pin 32 → JV20 → series resistors → CX901 pin 4. The two traces run side by side and never cross (foil drawing p.94: `images/user/cx901_trace_31_32_*.png`, `images/user/jv20_jv21_traced.png`). Each jumper feeds two resistors in the group, so continuity from CX901 to the processor side reads through a resistor, not a beep.
   - **IC104 cross-check (confirmed 2026-11-30):** the same two signals continue to the empty HIN202 footprint: processor pin 31 → IC104 pin 11 (T1IN), IC104 pin 12 (R1OUT) → processor pin 32. The 2308CI uses channel 1, and the direction fits (CPU transmit into the converter's transmit input, converter's receive output into CPU receive), which independently confirms 31 = TX, 32 = RX. In the R162–R165 group, counted from the top of the drawing, resistor 1 carries pin 31 to IC104 and resistor 3 carries pin 32; by elimination resistors 2 and 4 feed CX901 pins 3 and 4 (resistor 2 → pin 3 also seen directly). Which designator sits in which position is not known. Traced manually with a flood-fill tool (`images/user/ic104_trace_31_32_board.png`).
   - Pin numbering: "pin N" always means the Nth pad counted from the top of the p.94 foil drawing, which is from the bottom on the real board. These are **not** JST pin numbers; which way round the header is fitted is unknown.
7. **CX901 pin 5 = ground, and pin 7 = 5V through R175 (both "pretty sure" from the drawings, 2026-11-30; the meter confirms).**
   - Pin 5 sits on the board's largest copper fill, which runs along the whole bottom edge of the main CPU board and forms one side of the processor's decoupling capacitors (C149–C154). It does not share copper with the processor's VSS pins (14, 64; each is on its own island), so the grounds must join through wire jumpers that the copper alone doesn't show.
   - Pin 7: processor VCC1 (pin 16) and VCC2 (pin 62) share one copper net (with pin 17, NMI, tied high), which runs to a land by C131. Jumper JV28 (15.0 mm) joins that land to the big land left of D108, which reaches pin 7's copper through R175. Pin 7's copper also runs to R901. So pin 7 is resistor-fed 5V (a pull-up or a current-limited supply for the programming jig), not a supply: never connect it. It will still read ~5 V on a meter with nothing attached.
   - Traced by the user with a flood-fill tool (`images/user/cx901_pin5_gnd_pin7_5v.png`: green = pin 5 fill, magenta = pin 7 path), and checked by flood-filling the copper-only 600 dpi foil scan from the manual (p.94) with the p.93 jumpers overlaid (`images/cx901_jumpers_copper_check.png`). Processor pin functions from the manual's IC105 pin diagram (p.57): VSS 14 and 64, VCC1 16, VCC2 62, AVSS 96, AVCC 99.
   - The same check rules out a TX/RX short to 5V: JV21 and JV20 end on their own lands, separate from the 5V land next to them.

   | CX901 pin (from top of p.94) | Signal | Confidence |
   | --- | --- | --- |
   | 3 | Processor TX (pin 31, TXD1) | Strongly confirmed (drawing + IC104 cross-check); still test |
   | 4 | Processor RX (pin 32, RXD1) | Strongly confirmed; still test |
   | 5 | Ground | Pretty sure; meter |
   | 7 | 5V through R175 (do not connect) | Pretty sure; meter |
   | 1, 2, 6, 8, 9, 10 | Unknown (likely programming-mode lines; leave alone) | |
8. The board lies flat behind the heatsink on the right-hand side (seen from the front). CX901 is visible in the manual's Picture A (p.14) from the side, behind the PWB holder; the side panel comes off.
9. Logic is 5V: processor VCC is marked +5V, the 2308CI's HIN202 runs at 5V, and the board has 5V regulators (PQ050DNA1ZPH) but no 3.3V one.
10. "KR-PH": JST's KR (IDC) and PH (crimp) 2.0 mm plugs share the same B*B-PH-K headers. Denon part 205 0375 000 is "10P CON.BASE(KR-PH)" across many models. The CX901 footprint (21.9 × 4.5 mm) matches B10B-PH-K, vertical. Mating plug: PHR-10 + SPH-002T-P0.5S.
11. **Schematic (p.198, Main CPU 1/3), found 2026-12-05.** CX901 is the processor's flash-programming header, numbered as we count it: 1 RST, 2 VCC, 3 TXD, 4 RXD, 5 GND, 6 CNVSS, 7 EPM (IC105 pin 41, shared with the front-display clock FL_CLK; R175 to VCC marked OPEN), 8 CE, 9 232CPOWER, 10 UPDATEON (stub). TX: IC105 pin 31 → R163 100 Ω → CX901 pin 3 (R165 100 Ω → IC104). RX: IC105 pin 32 → R162 100 Ω → CX901 pin 4 (R164 → IC104); R169 47K pulls RX down; R171 (a pull on TX) is OPEN, so pin 3 floats when the processor doesn't drive it. Pin 7 is therefore not the 5 V the drawings suggested (item 7); never connect it either way.
12. **Model strap: IC105 pin 97 SET_OPTION** (p.198; pin table p.59) reads a divider, R116 from VREF to the pin and R118 from the pin to AVSS. The schematic's table: 23E3 (2308CI, North America) R116 open / R118 0 Ω (0 V); 23E2 0 Ω / open (5 V); 23JAPAN 10K/20K; **888 20K / 3.6K (≈ 0.76 V)** (the 988 uses the same). All models use the same programmed processor (00D GEN 8610), so this strap is how the firmware tells an 888 from a 2308CI. The manual does not say what each level enables.
   - Location (p.94 foil drawing, traced by colouring copper at 1200 dpi): R116 and R118 are chip resistors (likely 1608) on the **underside** (foil side), side by side about 10 mm from IC105's pin-1 corner; nothing on the SET net reaches the top side. R118: one end AVSS (IC105 ground island), the other end SET. R116: SET to VREF (**never bridge R116**: that gives 5 V, the 23E2 value). A round land with no hole on the SET net, about 3.4 mm from R118, may be a test pad. Pin 97 is an input after reset and driven low in standby, so the strap can only be read at reset or on waking. Images: `images/r116_r118_set_strap_foil_zoom.png`, `images/r116_r118_set_strap_foil_overview.png`, `images/r116_r118_set_strap_top_side.png`.
13. **Bench L0 (2026-12-05, case open, Mac + FTDI `ABBLF71X`):** adapter 5.15 V TTL, loopback fine (also through the test jumpers and 1 kΩ). Pin 5 beeps to chassis; pins 3 and 4 don't. Pin 3 and pin 4 both read 0 V in standby **and with the amp on** (a working UART TX idles at ≈ 5 V). Listening on pin 3 and on pin 4: nothing, with the knob turned and the input changed. Sending `MV..` and `PWSTANDBY` through 1 kΩ on pin 4: no reaction. Pin 3 ↔ JV21 and pin 4 ↔ JV20 both ≈ 100 Ω, so R162/R163 are fitted and the path is intact. Conclusion: the processor isn't running UART1 on this unit; the likely cause is the 888 strap (item 12). Next: try the 2308CI strap value temporarily (R118 bridged).
14. **Strap swap safety review (2026-12-05): safe with precautions.** With R118 bridged, R116 carries 0.25 mA from the stiff 5 V VREF; 0 V on pin 97 is the 2308CI production value and pin 97 is only ever an input or driven low, so the bridge can't hurt the processor. One firmware image runs on boards with and without the RS-232 parts (the AVC-2308 JP board also omits IC101/IC104). The 888 and 2308CI are both E3 with the same tuner, remote and front-panel key ladders; the visible differences are the 2308CI's Trigger Out and 2Way Remote menu items. Outputs that would now drive absent parts (TRIGGER1 → IC101, M232CPOWER → TR104) go nowhere. Nothing is written to program flash, so removing the bridge restores the original; settings may reset either way (SPEAKERS A + B reset, p.7). Later Denon service manuals (AVR-S730H/X1400H) use the same region divider and list "change the resistor for setting the region" as a service step. No prior art for this mod on this generation. Main hazard: the bridge slipping onto pin 98 (VREF, 5 V) next door, so use a soldered wire, not a clip, fitted with the amp unplugged.
15. **Strap swap works (2026-12-05).** With R118 bridged at power-up (held by hand; not yet soldered), CX901 pin 3 idles at 4.99 V with the amp on: UART1 is running. The strap is read once at mains power-up: removing the bridge afterwards changed nothing, including through standby and wake. So the bridge must be permanent (solder), or the next mains cycle returns the amp to 888 mode. Over `l0.sh` on a Mac: `MV44` and `MV45` set -36 and -35 dB, `PWSTANDBY` puts the amp in standby, and `PWON` wakes it from standby (so no IR wake fallback is needed). Receiving works: the early "nothing heard" was `listen 2000` (od prints only at the end). Real formats (all parse as the driver expects):
   - Knob, per 0.5 dB click: `MV435` then `MVMAX 98`.
   - Input change burst: `PSFRONT A`, `SICD`, `MSSTEREO`, `SDAUTO`, `DCAUTO`, `CVFL 50` … `CVSB 50`, `MVMAX 98`, then `MSSTEREO` repeats.
   - `PW?` → `PWON`, `MUOFF`, `Z2MUOFF`, `MUOFF`. `ZM?` → `ZMON`, `MUOFF`. `MV?` → `MV43`, `MVMAX 98`. `SI?` → `SICD`. `Z2?` → `Z2SOURCE`, `Z240`, `Z2OFF` (source, level, power). `MU?` → `MUOFF`.
   - After `PWON`: queries answered from +0.02 s, sets dropped silently until 6.1 s (`l0.sh wake-set`, 5 runs); a set to the current level is never echoed. `amp.serial.settle_s` = 6.5.
   - The first `settle` run saw only fragments and no `MV?` answers after the wake (`VMAX 98` at +2.4 s, `MSSTEREO` at +4.6 s); it may not have started from a settled state. To re-run. `send` hung now and then on the Mac (Ctrl-C and a retry worked).
16. **R118 bridge soldered (2026-12-05).** Checked unplugged: R118 reads 0 Ω end to end; pin 97 (SET) now continuous with pin 96 (AVSS) and the chassis, through the bridge; R116 top (VREF) to ground ≈ 259 Ω in-circuit (the VREF rail's other loads, not a short; a bridged R116 would read 0). Cold start (mains unplugged and back): the script's serial control works, so the strap is now permanent. `wake-set MV42`: sent 6.10 s after PWON, echoed at 6.14 s, the same as before the solder. Then wired permanently (GND → pin 5, adapter RX → pin 3, adapter TX → 1 kΩ → pin 4) and the case closed; `l0.sh query` still works.

## Corrections along the way

- Assumed the 888 had an RS-232 port (wrong; rear panel shows none).
- First pin-31/32 diagram was off by one pad (fixed in `images/ic105_annotated.png`).
- Thought pin 5 was the 5V pull-up rail; copper evidence now points to ground, and the resistor-fed 5V is pin 7. The meter decides.
- Initially thought the main CPU board sat under the back-panel boards; manual photos show it behind the heatsink.

## Remaining risk

Resolved (items 13–16): the 888 does not run its serial port as shipped; the 2308CI strap value (R118 bridged, now soldered) turns it on. Still to check: whether the strap changed any amp settings the stereo relies on (Power On Level, the AirPlay input, Zone 2).

## Images

| File | Shows |
| --- | --- |
| `images/r116_r118_set_strap_foil_zoom.png`, `images/r116_r118_set_strap_foil_overview.png`, `images/r116_r118_set_strap_top_side.png` | R116/R118 (SET_OPTION strap) on the foil side: SET red, AVSS green, VREF blue; overview with IC105, R162–R165 and CX901; approximate spot seen from the top |
| `images/ic105_annotated.png` | Processor IC105 (foil side, p.94) with pins 1, 31, 32, 41, 42 marked |
| `images/ic104_annotated.png` | Empty IC104 (HIN202) footprint with pin numbers |
| `images/user/ic104_trace_31_32_board.png` | Whole board (foil side): processor pins 31 (red) and 32 (blue) traced to IC104 pins 11 and 12, and into the R162–R165 group |
| `images/user/cx901_pin5_gnd_pin7_5v.png` | Foil drawing: pin 5 on the big ground fill (green), pin 7 to processor VCC via JV28 and R175 (magenta) |
| `images/cx901_jumpers_copper_check.png` | Copper-only manual scan, one colour per copper island, with JV21, JV20, JV28 overlaid: the pin 7 path and no TX/RX-to-5V short |
| `images/cx901_context.png` | CX901 header on the component side (p.93) |
| `images/side_top.png`, `images/side_bottom.png` | Whole main CPU board, both sides, key parts marked |
| `images/top_cx901_area.png`, `images/pictureI_cx901.png` | Approximate CX901 location in the manual's photos |
| `images/jk101.png` | JK101 DB-9 footprint (unpopulated on the 888) |
| `images/user/cx901_photo_circled.png` | **Best shot of CX901**: manual top-view photo, header circled, jumpers approaching it |
| `images/user/picture_a_side_view.png` | Manual Picture A (p.14): board from the side, confirms identity, orientation and side-panel access |
| `images/user/cx901_underside_serial_pads.png` | Underside: the two serial pads (red) feeding the resistors toward CX901 |
| `images/user/cx901_trace_31_32_annotated.png`, `images/user/cx901_trace_31_32_clean.png` | Foil drawing (p.94): processor pin 31 (red) and 32 (blue) traced through the jumpers and R162–R165 to CX901 pins 3 and 4 from the top; clean copy for checking |
| `images/user/jv20_jv21_traced.png` | JV21 (red, pin 31) and JV20 (blue, pin 32) |
| `images/user/jv20_jv21_12mm5.png`, `images/user/jv21_left_end.png` | JV20/JV21 jumper markings (12.5 mm wire jumpers) |
| `images/user/r331_r334_array.png` | R331–R334 group sharing the big copper fill |
| `images/user/c149_c154_decoupling.png` | Decoupling capacitors whose shared side joins the fill (pin 5 = likely ground) |
| `images/user/avr888_rear_panel.png` | AVR-888 rear panel: no RS-232 port |

## Sources

- [Denon AVR-888 serial protocol (ManualOwl)](https://www.manualowl.com/m/Denon/AVR-888/Manual/170519?page=1)
- [Home Assistant: Denon RS-232](https://www.home-assistant.io/integrations/denon_rs232/)
- [denon-rs232 on PyPI](https://pypi.org/project/denon-rs232/)
- [Crestron Denon AVR-xx08/888 driver](https://applicationmarket.crestron.com/content/Help/Denon/denon_avr-xx08_help.pdf)
- [shairport-sync](https://github.com/mikebrady/shairport-sync)
- [JST PH datasheet](https://www.jst-mfg.com/product/pdf/eng/ePH.pdf), [JST KR datasheet](https://www.mouser.lt/datasheet/3/1070/1/eKR.pdf)
- [Denon AVR-1910 service bulletin (writing jig)](https://manualmachine.com/denon/avr1910/199930-service-bulletin/)
