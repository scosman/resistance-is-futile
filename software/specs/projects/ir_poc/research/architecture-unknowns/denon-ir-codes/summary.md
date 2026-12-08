# Denon IR codes and encoding (AVR-888 / AVR-2308CI)

## Bottom Line

Denon's own AVR-888 IR code PDF lists discrete codes for all of these:
- power on and off
- main zone on and off
- Zone 2 on and off
- main-zone inputs and the Zone 2 input
- master volume up and down
- Zone 2 volume up and down

They are all in the classic **Denon 15-bit format** ("FORMAT: SHARP, 15bits"; hifi-remote "Denon", device-OBC). Use that format; Kaseikyo/Denon-K is not needed for the core set.

"02-225" means device 2, OBC 225; there is no subdevice. It is sent as 5 address bits, 8 function bits and 2 frame bits, LSB first, at 38 kHz with a 264 µs unit. A second frame follows with the function and frame bits inverted. The OEM remote sends normal, inverted, normal per press; this was confirmed by decoding a real Denon capture.

The master and Zone 2 volume presets (12-131/133/134, 12-135/136/137) are documented for the sibling AVR-3808/4308 and other Denon AVRs from 2003 to 2012. The same rows are blank in the 888/2308CI doc, so they must be bench-tested. Two documented alternatives give absolute main-zone anchors: Quick Select 1–3 (Denon-K 4.1.292–294, stores volume) and a fixed Power On Level. Mute is toggle-only.

## Key Findings

- **Use these codes (all documented for the 888):**
  - POWER ON / OFF: 02-225 / 02-226
  - MAIN ZONE ON / OFF: 02-121 / 02-122
  - ZONE 2 ON / OFF: 02-123 / 02-124
  - Inputs: CD 02-196, DVD 02-227, TV/CBL 02-201 (full list in code-table.md)
  - Master volume up / down: 02-241 / 02-242
  - Mute toggle: 02-240
  - Zone 2 volume up / down: 12-141 / 12-142
  - Zone 2 source CD: 12-144

  Source: [AVR-888 IR codes](https://assets.denon.com/documentmaster/us/avr-888-ircodes.pdf). Conversion rule: [hifi-remote 2008](https://hifi-remote.com/forums/viewtopic.php?t=9844). Table: [code-table.md](./code-table.md).

- **Volume presets are unconfirmed for the 888.** 12-131 (0 dB), 12-133 (−20), 12-134 (−40) and Zone 2 12-135/136/137 appear in the [AVR-3808 doc](https://assets.denon.com/documentmaster/us/avr-3808ci-ircodes.pdf), the 4308 doc, the 2003 AVR-2803 doc and the 2012 AVR-2113 doc. The same positions are blank in the 888/2308CI doc. This is bench-test item #1.

- **Quick Select 1–3 have documented 888 IR codes:** Denon-K 4.1.292/293/294, bytes `54 32 40 41 12 13` etc. The manual says Quick Select stores "input source, input mode, surround mode, room EQ settings and volume" ([888 manual](https://assets.denon.com/documentmaster/us/avr-888-om-e_004.pdf)). This is the fallback absolute anchor for the main zone.

- **Protocol (15-bit):** `{38k,264}<1,-3|1,-7>(D:5,F:8,0:2,1,-165,D:5,~F:8,3:2,1,-165)+` ([DecodeIR wiki](https://hifi-remote.com/wiki/index.php/DecodeIR)).
  - No header.
  - Bit 0 = 264 µs mark + 792 µs space; bit 1 = 264 + 1848.
  - Stop mark 264 µs, then a 43.56 ms lead-out.
  - Frame 2 inverts F and the frame bits (00 → 11) but **not** the 5 address bits.
  - The IRP in the research plan was missing the `1,` stop mark.
  - IrpTransmogrifier now models a press as N then (I, N)* on a 67 ms period ([IrpProtocols.xml](https://github.com/bengtmartensson/IrpTransmogrifier/blob/master/src/main/resources/IrpProtocols.xml)).
  - Details: [protocol-encoding.md](./protocol-encoding.md).

- **Real-remote confirmation:**
  - Decoding the Flipper-IRDB raw capture of a Denon AVR remote gives 02-225, 02-226, 02-241, 02-242 and 02-240, in N, I, N(, I, N) order.
  - Measured lead-outs are about 43.9 ms. Bit timings are within 57 µs of the reference encoder ([Flipper-IRDB](https://raw.githubusercontent.com/Lucaslhm/Flipper-IRDB/refs/heads/main/Audio_and_Video_Receivers/Denon/Denon_AVR_Receiver.ir)).
  - Arduino-IRremote documents the same N-I-N pattern, "Measured at Denon RC 1081" (the EU AVR-2308 remote) ([source](https://raw.githubusercontent.com/Arduino-IRremote/Arduino-IRremote/master/src/ir_Denon.hpp)).

- **Denon-K (Kaseikyo 48-bit):** `{37k,432}<1,-1|1,-3>(8,-4,84:8,50:8,0:4,D:4,S:4,F:12,((D*16)^S^(F*16)^(F:8:4)):8,1,-173)+`
  - Header 3456/1728 µs.
  - Bit 0 = 432/432; bit 1 = 432/1296.
  - Lead-out 74.7 ms.
  - Sent once per press, with no inverted frame.
  - D = Genre1, S = Genre2 (main zone is 4.1), F is 12 bits.
  - All 888 K4-1 rows pass the XOR check.

- **The 888 Zone 2 Kaseikyo doc contradicts itself.**
  - Its header says genre 4-4.
  - Its printed bits say 4-5.
  - Its check bytes are only valid for 4-4.
  - The sibling 3808 table and IRDB use 4-3 for Zone 2 and 4-5 for Zone 3.

  Avoid these codes. Every Zone 2 function we need exists in 15-bit form.

- **Remote ID must stay at 1.** The 888 has a Remote ID setting (1–4), and the 3808 table shows the 15-bit codes apply only to ID 1.

- **Zone 2 has its own power-on level, limit and mute level** ([888 manual](https://assets.denon.com/documentmaster/us/avr-888-om-e_004.pdf)):

  | Setting | Main zone | Zone 2 |
  |---|---|---|
  | Power On Level | Last / − − − / −80…+18 dB | Last / − − − / −70…+18 dB, 1 dB steps |
  | Volume Limit | OFF / −20 / −10 / 0 dB | OFF / −20 / −10 / 0 dB |
  | Mute Level | Full / −40 / −20 dB | Full / −40 / −20 dB |

  Details: [amp-settings.md](./amp-settings.md).

- **Remotes:**
  - The AVR-888 ships with the RC-1080 only.
  - The 2308CI adds the RC-1084 Zone 2 sub-remote.
  - The EU AVR-2308 uses the RC-1081.
  - The RC-1078 belongs to the AVR-2808.
  - The 15-bit device codes 2 and 12 are common across Denon AVR docs from 2003 to 2012, so these remotes almost certainly share the core codes. This is an inference.
  - Sources: the 888 manual and the service-manual parts list.

- **Zone 2 caveats:** Zone 2 volume is adjustable "only when 'ZONE2' is selected at … Amp Assign". Zone 2 cannot play optical or coaxial inputs (2308CI manual p. 60).

## Details

- [code-table.md](./code-table.md):
  - full code table with genre/CH/bit derivations
  - documented codes vs codes found only in sibling docs
  - Kaseikyo codes
  - the Zone 2 Kaseikyo inconsistency
  - the minimal command set for ir_poc
- [protocol-encoding.md](./protocol-encoding.md):
  - notation (device-OBC vs device.subdevice.F) and both IRPs
  - exact µs timings, the inversion rule, and press/repeat structure
  - worked 02-225 example with Pronto hex
  - Kaseikyo byte layout and check byte
  - carrier note and a ~25-line reference encoder
- [corroboration-and-remotes.md](./corroboration-and-remotes.md):
  - Flipper capture decode and LIRC capture
  - IRDB files and library implementations
  - remote model table and the Remote ID caveat
- [amp-settings.md](./amp-settings.md):
  - Power On Level, Volume Limit and Mute Level per zone
  - presets vs Volume Limit
  - Quick Select as an anchor
  - Zone 2 prerequisites and a power-on settle hint

## Open Questions / Gaps

- **Do 12-131/133/134 and 12-135/136/137 work on the 888?** They are not in its doc. Bench-test them; then try Kaseikyo 4.1.372–374. Fallbacks are Quick Select and Power On Level.
- **Preset vs Volume Limit:** no source found. A clamp is likely ("cannot be increased above"). Bench-test it, and avoid the 0 dB preset as an anchor.
- **Zone 2 Kaseikyo subdevice (3/4/5):** unresolved. It only matters for the Zone 2 mute toggle (370), which is optional.
- **RC-1080 in Zone 2 mode:** no capture found, so it's unknown whether it sends 15-bit or Kaseikyo codes.
- **Gaps between presses:** the minimum gap before the amp treats presses as a hold, and how many (I, N) repeats trigger acceleration, are not documented. Measure them with the planned timing test.
- **Main Power On Level:** not stated whether it applies on MAIN ZONE ON as well as POWER ON.
- **GP1UM271XK band-pass centre:** ambiguous, roughly 36–38 kHz. Low impact.
- **Denon "master IR hex" .xls:** could not be fetched (the host refused).

## Sources

- [AVR-888 IR codes PDF](https://assets.denon.com/documentmaster/us/avr-888-ircodes.pdf): authoritative 888 list (Sharp 15-bit + Kaseikyo K4-1), c. 2007. The [2308CI IR codes PDF](https://assets.denon.com/documentmaster/us/avr-2308ci-ircodes.pdf) is identical.
- [AVR-888 Zone2 IR codes PDF](https://assets.denon.com/documentmaster/us/avr-888_zone2-ircodes.pdf) and [2308CI Zone2](https://assets.denon.com/documentmaster/us/avr-2308ci_zone2-ircodes.pdf): Kaseikyo Zone 2 set, dated 2007/5/30.
- [AVR-3808CI IR codes PDF](https://assets.denon.com/documentmaster/us/avr-3808ci-ircodes.pdf): sibling doc, 2007/07/06; presets and the Remote-ID genre table.
- [AVR-4308](https://assets.denon.com/DocumentMaster/FR/AVR-4308_IR_CODE.pdf), [AVR-2803 technotes](http://assets.denon.com/DocumentMaster/us/AVR2803_technotes.pdf) and [AVR-2113/1913](https://assets.denon.com/documentmaster/uk/avr2113_avr1913_ir_code_v01.pdf): preset history and the later Zone 2 K4-3/K4-4 layout.
- [hifi-remote t=9844 (2008)](https://hifi-remote.com/forums/viewtopic.php?t=9844): dev-OBC conversion rule and the translated 3808 list.
- [JP1 DecodeIR wiki](https://hifi-remote.com/wiki/index.php/DecodeIR): Denon / Denon-K / Sharp / Kaseikyo IRPs.
- [IrpTransmogrifier IrpProtocols.xml](https://github.com/bengtmartensson/IrpTransmogrifier/blob/master/src/main/resources/IrpProtocols.xml): current IRPs, fetched 2026-11-29.
- [Flipper-IRDB Denon_AVR_Receiver.ir](https://raw.githubusercontent.com/Lucaslhm/Flipper-IRDB/refs/heads/main/Audio_and_Video_Receivers/Denon/Denon_AVR_Receiver.ir): raw OEM captures, decoded here.
- [IRDB Denon/Receiver](https://github.com/probonopd/irdb/tree/master/codes/Denon/Receiver): Denon-K 4,1 / 4,3 / 4,5 lists.
- [Arduino-IRremote](https://github.com/Arduino-IRremote/Arduino-IRremote) and [IRremoteESP8266](https://github.com/crankyoldgit/IRremoteESP8266/blob/master/src/ir_Denon.cpp): implementations, plus the N-I-N pattern measured on the RC-1081.
- [palfrader LIRC config (2012)](https://www.palfrader.org/blog/posts/2012/2012-09-29-fun-and-profit-with-lirc/lircd.conf): independent measured timings.
- [AVR-888 manual](https://assets.denon.com/documentmaster/us/avr-888-om-e_004.pdf) and [AVR-2308CI manual](https://assets.denon.com/documentmaster/us/avr-2308ci-om-e_109.pdf): Power On Level, Volume Limit, Quick Select, Remote ID, Zone 2 limits.
- [AVR-2308CI serial protocol v5.4.0](https://assets.denon.com/documentmaster/us/avr-2308ciserialprotocol_ver540.pdf): 0.5 dB master steps vs 2-digit Zone 2 levels, Quick Select, wait 4 s after power-on.
- [Service manual](https://www.manualslib.com/manual/947822/Denon-Avr-2308ci.html) (Ver. 4): remote parts list (RC-1080 for the 888, RC-1084, RC-1081) and the IR sensor part GP1UM271XK.
