# Denon AVR-888 / AVR-2308CI IR code table

Research date: 2026-11-29. All codes below were extracted from Denon's own PDFs (fetched this session) and converted to hifi-remote "device-OBC" numbers with the rule in [protocol-encoding.md](./protocol-encoding.md). Conversions were done with a script, not by hand.

## Sources

| Doc | URL | What it is |
|---|---|---|
| AVR-888 IR codes | https://assets.denon.com/documentmaster/us/avr-888-ircodes.pdf | Official code list for **our model**. Section "12-6-1 FORMAT: SHARP, 15bits" plus "12-6-2 FORMAT: KASEIKYO 48bits, GENRE K4-1 (ZONE1)". Same content as the 2308CI doc. |
| AVR-2308CI IR codes | https://assets.denon.com/documentmaster/us/avr-2308ci-ircodes.pdf | Identical tables to the 888 doc. |
| AVR-888 Zone2 IR codes | https://assets.denon.com/documentmaster/us/avr-888_zone2-ircodes.pdf | "ZONE2 IR Remote code for AVR-888, Code: Kaseikyo-code 2007/5/30". Identical to the 2308CI and AVR-1708 Zone2 docs. |
| AVR-2308CI Zone2 IR codes | https://assets.denon.com/documentmaster/us/avr-2308ci_zone2-ircodes.pdf | Same as above. |
| AVR-3808CI IR codes (sibling) | https://assets.denon.com/documentmaster/us/avr-3808ci-ircodes.pdf | "DENON AVR3808 RC CODE", dated 2007/07/06. Has the volume presets the 888 doc lacks, and the Remote-ID / zone genre table. |
| hifi-remote thread, 2008 | https://hifi-remote.com/forums/viewtopic.php?t=9844 | The Robman's translation of the 3808 PDF into dev-OBC numbers (source of "02-225", "12-131"). |

The manualsnet / manualowl "IR Codes" and "Zone2 IR Codes" documents for the 2308CI are copies of the two Denon PDFs above (manualowl lists "IR Codes, 12 pages" and "IR Codes, 1 page": https://www.manualowl.com/p/Denon/AVR-2308CI/Manual/24039).

## How to read Denon's tables

Each "Genre" block in the PDF gives a **System Address (C1–C5)** and **Extension Bit (C12, C13)**, then 64 rows of `CH | Data(C6–C11) | FUNCTION`. The data column is the 6-bit CH number written LSB-first, so:

- device = System Address read LSB-first: `01000` gives **2**, `00110` gives **12**
- OBC = (CH mod 64) + 64·C12 + 128·C13

| Genre in 888 doc | System addr | Ext (C12,C13) | Device | OBC = |
|---|---|---|---|---|
| AV AMP | 01000 | 11 | 2 | CH + 192 |
| PRE AMP | 01000 | 10 | 2 | CH + 64 |
| AVP | 00110 | 01 | 12 | CH + 128 |

This matches the method kupakai gave in 2008 ("The number for system address should be put in to the device number and the combination of the extension bits and the data bits is the OBC") and every number in The Robman's 3808 list ([thread](https://hifi-remote.com/forums/viewtopic.php?t=9844)).

## A. Classic Denon 15-bit codes (documented for the AVR-888)

These are the codes to use. They are in the AVR-888's own IR doc and work with Remote ID 1 (the default; see [amp-settings.md](./amp-settings.md)).

### Power and zones

| Function (888 doc name) | Genre / CH | Dev-OBC | Notes |
|---|---|---|---|
| POWER ON | AV AMP 33 | **02-225** | Discrete. Confirmed on a real Denon capture ([corroboration](./corroboration-and-remotes.md)). |
| POWER OFF | AV AMP 34 | **02-226** | Discrete. Puts the whole unit in standby (inference: older docs call it "ALL ZONE" off; not stated in the 888 doc). |
| MAIN ZONE ON | PRE AMP 57 | **02-121** | Discrete. |
| MAIN ZONE OFF | PRE AMP 58 | **02-122** | Discrete. The manual: "When using ZONE2, it is possible to turn the power for the MAIN ZONE only on or off by pressing [MAIN ON] or [MAIN OFF]." |
| MULTI ZONE ON (Zone 2 on) | PRE AMP 59 | **02-123** | Discrete. 3808 doc names it "MULTI ZONE2 ON". |
| MULTI ZONE OFF (Zone 2 off) | PRE AMP 60 | **02-124** | Discrete. |

### Main zone input select (all discrete)

| Function | CH | Dev-OBC |
|---|---|---|
| FUNC.PHONO | 3 | 02-195 |
| FUNC.CD | 4 | **02-196** |
| FUNC.TUNER | 5 | 02-197 |
| FUNC.AUX | 6 | 02-198 |
| FUNC.DBS/SAT | 8 | 02-200 |
| FUNC.TV (TV/CBL) | 9 | **02-201** |
| FUNC.HDP | 10 | 02-202 |
| FUNC.V.AUX | 12 | 02-204 |
| FUNC.VCR-1 (VCR) | 13 | 02-205 |
| FUNC.VCR-2 (DVR) | 14 | 02-206 |
| FUNC.CDR/TAPE | 18 | 02-210 |
| FUNC.DVD | 35 | **02-227** |

Which of these is "the optical input" depends on the 888's Input Assign menu: the optical jacks are assigned to a source name, and that source's code selects them. The IR code selects a source name, not a jack. Pick a source (for example DVD, TV/CBL or CD), assign the optical input to it, and use that source's code. The 888 manual shows Quick Select defaults of DVD / TV/CBL / VCR, which suggests those are the usual digital-assigned sources. Kaseikyo-only inputs (iPod 4-1-717, SAT_TU/XM 4-1-714, DTU 4-1-715, DVD/HDP cyclic 4-1-732) are listed in section C.

### Main zone volume and mute

| Function | CH | Dev-OBC | Notes |
|---|---|---|---|
| MASTER VOLUME UP | AV AMP 49 | **02-241** | 0.5 dB per step (the serial protocol uses 0.5 dB master steps, "MV805"; Denon serial protocol v5.4.0). |
| MASTER VOLUME DOWN | AV AMP 50 | **02-242** | |
| MUTING | AV AMP 48 | **02-240** | **Toggle.** No discrete mute on/off code exists in the 888, 2308CI or 3808 docs. |

### Zone 2 (all in the AVP genre, device 12)

| Function (888 doc name) | CH | Dev-OBC | Notes |
|---|---|---|---|
| MULTI VOLUME UP (Zone 2 vol +) | 13 | **12-141** | 3808 doc: "ZONE2 VOLUME UP". Probably 1 dB per step: the serial protocol has only 2-digit Zone 2 levels (`Z2**`, 80 = 0 dB, 10 = -70 dB), while master uses 3 digits for 0.5 dB. This is an inference. |
| MULTI VOLUME DOWN (Zone 2 vol −) | 14 | **12-142** | |
| FUNC.CD (MULTI) (Zone 2 = CD) | 16 | **12-144** | Discrete Zone 2 source. |
| FUNC.TUNER (MULTI) | 17 | 12-145 | |
| FUNC.HDP (MULTI) | 18 | 12-146 | |
| FUNC.V.AUX (MULTI) | 19 | 12-147 | |
| FUNC.VCR-1 (MULTI) | 20 | 12-148 | |
| FUNC.AUX (MULTI) | 24 | 12-152 | |
| FUNC.VCR-2 (MULTI) | 25 | 12-153 | |
| FUNC.SAT (MULTI) | 10 | 12-138 | |
| FUNC.TV (MULTI) | 27 | 12-155 | |
| FUNC.CDR/TAPE (MULTI) | 28 | 12-156 | |
| FUNC.PHONO (MULTI) | 15 | 12-143 | |
| FUNC.DVD (MULTI) | 62 | 12-190 | |

There is no Zone 2 mute in the 15-bit table. The only Zone 2 mute is the Kaseikyo "MASTER VR MUTE" (toggle) in section D. Zone 2 also cannot play the coaxial or optical inputs: "Digital audio signals input from the COAXIAL or OPTICAL connectors cannot be played in multi-zone" (2308CI owner's manual, p. 60, https://www.manualsdir.com/manuals/75845/denon-avr-2308ci.html?page=60).

### Other codes that may help

| Function | Dev-OBC |
|---|---|
| PURE DIRECT (PRE AMP 42) | 02-106 |
| INPUT MODE (AVP 54, cycles through modes) | 12-182 |
| 5CH/7CH STEREO (AVP 40) | 12-168 |

## B. Volume presets: in the sibling docs, NOT in the 888 doc

| Function | Dev-OBC | Where documented |
|---|---|---|
| MASTER VOL. PRESET1 (0 dB) | **12-131** | AVR-3808CI doc (AVP CH3), AVR-4308 doc, AVR-2803 doc (2003), AVR-5805 doc, AVR-2113/1913 doc (2012) |
| MASTER VOL. PRESET2 (−20 dB) | **12-133** | same (CH5) |
| MASTER VOL. PRESET3 (−40 dB) | **12-134** | same (CH6) |
| ZONE2 VOL. PRESET1 (0 dB) | **12-135** | same (CH7) |
| ZONE2 VOL. PRESET2 (−20 dB) | **12-136** | same (CH8) |
| ZONE2 VOL. PRESET3 (−40 dB) | **12-137** | same (CH9) |

In the AVR-888 and AVR-2308CI docs, AVP-genre rows CH3, CH5–CH9 are **blank**. In the 3808 doc (same date, same "xx08" platform) the same rows read "MASTER VOL. PRESET1(0dB) … ZONE2 VOL. PRESET3(-40dB)". Denon has listed these exact bit positions on AVRs from 2003 (AVR-2803 technotes: http://assets.denon.com/DocumentMaster/us/AVR2803_technotes.pdf) to 2012 (AVR-2113: https://assets.denon.com/documentmaster/uk/avr2113_avr1913_ir_code_v01.pdf). So the codes are long-lived, but **whether the 888 firmware acts on them is unknown**. The blank rows may only mean the 888's own remote has no such buttons, or the 888 may really lack the feature. This is the first thing to bench-test (the functional spec's "IR code test" tool).

The 3808 also has Kaseikyo-form presets (K4-1 F = 372/373/374; ManualOwl copy of the 3808 IR doc, p. 11: https://www.manualowl.com/m/Denon/AVR-3808CI/Manual/170215). These are also absent from the 888 doc. They are worth trying second if the 15-bit presets fail.

## C. Kaseikyo (Denon-K) main-zone codes in the 888 doc (genre K4-1)

The 888 doc lists only extra keys here. All of the bit rows below pass the Kaseikyo check-byte test (verified by script):

| Key | F (12-bit) | Denon-K D.S.F | Frame bytes (LSB-first per byte) |
|---|---|---|---|
| QUICK SELECT1 | 292 | 4.1.292 | 54 32 40 41 12 13 |
| QUICK SELECT2 | 293 | 4.1.293 | 54 32 40 51 12 03 |
| QUICK SELECT3 | 294 | 4.1.294 | 54 32 40 61 12 33 |
| DIRECT/STEREO | 305 | 4.1.305 | |
| DVD/HDP (cyclic) | 732 | 4.1.732 | |
| i-Pod | 717 | 4.1.717 | |
| SAT_TU (XM) | 714 | 4.1.714 | |
| DTU | 715 | 4.1.715 | |
| RESTORER | 548 | 4.1.548 | |
| AUDIO DELAY | 620 | 4.1.620 | |
| menu / RETURN | 35 / 34 | 4.1.35 / 4.1.34 | |
| BAND FM/AM, BAND XM | 152 / 155 | | |
| TUNING UP/DOWN, PRESET CH UP/DOWN/SHIFT, BAND | 970/971, 972/973/974, 976 | | |

**Quick Select 1–3 are useful here.** The 888 manual says "the currently playing input source, input mode, surround mode, room EQ settings and volume can be stored in the memory" (https://assets.denon.com/documentmaster/us/avr-888-om-e_004.pdf). These are documented for the 888, so they give absolute main-zone volume anchors (also input and mode) without relying on the undocumented presets. See [amp-settings.md](./amp-settings.md).

## D. Zone 2 Kaseikyo codes (888 Zone2 doc): use with care

The function numbers in the Zone2 doc (2007/5/30) are clear and match later Denon docs and IRDB:

| Key | F | Matches |
|---|---|---|
| ZONE POWER ON | 6 | AVR-2113 doc `RCKSK0430006 ZONE2 POWER ON` (IRDB 4,3.csv has no power rows) |
| ZONE POWER OFF | 7 | AVR-2113 doc `RCKSK0430007 ZONE2 POWER OFF` |
| CD | 706 | IRDB 4,3 "ZONE2 INPUT CD,706" |
| PHONO / TUNER / TAPE-1 | 704 / 705 / 707 | |
| DVD / HDP / TV/CBL / SAT | 720 / 721 / 722 / 723 | |
| VCR / DVR / V.AUX / NET-USB | 725 / 726 / 729 / 711 | |
| MASTER VR UP / DOWN (Zone 2 volume) | 368 / 369 | IRDB 4,3 "ZONE2 VOLUME UP/DOWN 368/369" |
| MASTER VR MUTE (Zone 2 mute toggle) | 370 | IRDB 4,3 "ZONE2 VOLUME MUTE 370" |

**The subdevice (Genre2) for these is ambiguous, and the doc contradicts itself:**

- The header row reads `４ ５ ２ ３ ０ 4 4`, i.e. genre **4-4**.
- The printed bits 25–28 are `1 0 1 0`, which is genre2 = **5**.
- The printed check byte (bits 41–48) is correct only for genre2 = **4**. For example ZONE POWER ON prints check `0x24`; with S = 5 it would have to be `0x25`. Every row of the 2308CI, 888 and 1708 Zone2 docs has this same one-bit inconsistency.
- In the sibling AVR-3808/4308 docs (2007/07/06), Zone 2 with Remote ID 1 is **K4-3**, with IDs 2–4 it is **K4-4**, and **K4-5 is Zone 3** (3808 "REMOTE ID SETTING" table). IRDB's `4,3.csv` is Zone 2 and `4,5.csv` is Zone 3 (https://github.com/probonopd/irdb/tree/master/codes/Denon/Receiver).

Sending the doc's bit rows verbatim would transmit a frame with a bad checksum, which a receiver will probably reject. **Recommendation: do not depend on Zone 2 Kaseikyo codes.** Every Zone 2 function the project needs (on, off, source CD, vol up, vol down) exists in the 15-bit table above (02-123/124, 12-144, 12-141/142). If Zone 2 mute is ever wanted, bench-test 4.3.370, 4.4.370 and 4.5.370, each with a correctly computed check byte, and keep whichever works.

## Minimal command set for the ir_poc code table

| Named command | Protocol | Code | Status |
|---|---|---|---|
| power_on | Denon | 02-225 | documented (888) + capture-verified |
| power_off | Denon | 02-226 | documented + capture-verified |
| main_on / main_off | Denon | 02-121 / 02-122 | documented |
| zone2_on / zone2_off | Denon | 02-123 / 02-124 | documented |
| main_input_<src> | Denon | 02-196 (CD), 02-227 (DVD), 02-201 (TV/CBL)… | documented |
| zone2_input_cd | Denon | 12-144 | documented |
| master_up / master_down | Denon | 02-241 / 02-242 | documented + capture-verified |
| mute_toggle | Denon | 02-240 | documented + capture-verified |
| zone2_up / zone2_down | Denon | 12-141 / 12-142 | documented |
| master_preset_0 / −20 / −40 | Denon | 12-131 / 12-133 / 12-134 | **sibling docs only: bench test** |
| zone2_preset_0 / −20 / −40 | Denon | 12-135 / 12-136 / 12-137 | **sibling docs only: bench test** |
| quick_select_1..3 | Denon-K | 4.1.292 / 293 / 294 | documented (888); stores volume |
| zone2_mute_toggle | Denon-K | 4.{3,4,5}.370 | ambiguous: bench test, optional |
