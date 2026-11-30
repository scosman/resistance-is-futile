# Denon IR protocols: notation, timings, frame rules

Research date: 2026-11-29. The AVR-888 accepts two IR formats, both named in its IR doc (https://assets.denon.com/documentmaster/us/avr-888-ircodes.pdf):

- "12-6-1 FORMAT: SHARP, DATA CONSTRUCTION 15bits, C14 0, C15 0=NOT INVERTED, 1=INVERTED". hifi-remote calls this the **Denon** protocol.
- "12-6-2 FORMAT: KASEIKYO, DATA CONSTRUCTION 48bits". hifi-remote calls this **Denon-K**.

Almost everything ir_poc needs is in the 15-bit format. The 48-bit format is needed only for Quick Select (and possibly Zone 2 mute).

## 1. What "02-225" and "12-131" mean

These are **device–OBC** pairs, *not* device–subdevice pairs. The Denon 15-bit protocol has no subdevice.

- **Device** (0–31) = the 5-bit "System Address" C1–C5, read LSB-first. AV AMP / PRE AMP genre `01000` gives 2. AVP genre `00110` gives 12.
- **OBC** (0–255) = the 8-bit function: Denon's 6 "Data" bits C6–C11 plus the 2 "Extension" bits C12–C13, read LSB-first.

The 2008 hifi-remote explanation (kupakai): "The codes are in binary and inversed in order. The number for system address should be put in to the device number and the combination of the extension bits and the data bits is the OBC. For example, for "Stereo" … system address (C1-C5) is "00110", inverted is "01100". Converted to decimal, it's 12 for device number. Data (C6-C11) for stereo is listed as "101110" and extension bit (C12-C13) is "01". Combined together it's "10111001". Inverted is "10011101". Converted to decimal, that's 157" (https://hifi-remote.com/forums/viewtopic.php?t=9844). The Robman's list in that thread uses the header "dev, obc, function".

Shortcut: OBC = CH + 64·C12 + 128·C13, where CH is the row number in Denon's table (CH "64" means 0).

For **Denon-K**, hifi-remote's notation is device.subdevice.OBC = Genre1.Genre2.F with a 12-bit F. Main zone is 4.1. For example, IRDB lists `QUICK SELECT / USER PRESET 1,Denon-K,4,1,292` (https://raw.githubusercontent.com/probonopd/irdb/master/codes/Denon/Receiver/4,1.csv).

## 2. Denon (15-bit, Sharp-format) protocol

### IRP

DecodeIR / JP1 wiki (https://hifi-remote.com/wiki/index.php/DecodeIR):

```
{38k,264}<1,-3|1,-7>(D:5,F:8,0:2,1,-165,D:5,~F:8,3:2,1,-165)+
EFC translation: LSB
```

Current IrpTransmogrifier `IrpProtocols.xml` (https://github.com/bengtmartensson/IrpTransmogrifier/blob/master/src/main/resources/IrpProtocols.xml):

```
{38k,264}<1,-3|1,-7>(D:5,F:8,0:2,1,^67m,(D:5,~F:8,3:2,1,^67m,D:5,F:8,0:2,1,^67m)*)
```

The older form `-165,…,-165)+` is kept there as a comment, and the new line carries a `<!-- ??? -->` marker. The new form models what real remotes do: one normal frame, then (inverted, normal) pairs, on a 67 ms frame period.

The IRP in the research plan, `{38k,264}<1,-3|1,-7>(D:5,F:8,0:2,-165,D:5,~F:8,3:2,-165)+`, is missing the trailing `1,` stop mark before each `-165`. Without that mark the last bit's space never ends. Use the DecodeIR form.

Sharp, for contrast: `(D:5,F:8,1:2,1,-165,D:5,~F:8,2:2,1,-165)`. Denon frames have expansion bits 00/11, Sharp frames have 10/01 (same wiki). IRremoteESP8266 notes the same: "The expansion bit is not set for Denon vs. set for Sharp" (https://raw.githubusercontent.com/crankyoldgit/IRremoteESP8266/master/src/ir_Denon.cpp).

### Exact timings

| Item | Value | Derivation |
|---|---|---|
| Carrier | 38 kHz | `{38k,…}` |
| Unit | 264 µs | `{…,264}` |
| Header | **none** | The frame starts directly with the first data bit's mark |
| Bit 0 | mark 264, space 792 | `<1,-3` |
| Bit 1 | mark 264, space 1848 | `|1,-7>` |
| Bit order | LSB first, D (5 bits), then F (8 bits), then 2 frame bits | `D:5,F:8,0:2` |
| Stop mark | 264 | `1,` |
| Lead-out (space after stop mark) | 43 560 µs (165 × 264) | `-165` |
| Frame 1 (normal) | D, F, frame bits `0,0` | `0:2` |
| Frame 2 (inverted) | D unchanged, **F bitwise-inverted, frame bits `1,1`** | `~F:8,3:2` |
| Frame length | 15 bits + stop: 16 marks, 32 durations per frame | |
| Frame period | ≈ 64–67 ms start-to-start | depends on how many 1 bits; IrpTransmogrifier uses `^67m` |

**The inversion rule:** only the 8 function bits and the 2 frame bits are inverted in frame 2. The 5 address bits are **not** inverted. In Denon's own wording, C15 is the "0=NOT INVERTED, 1=INVERTED" flag. Arduino-IRremote applies the inversion as `tInvertedData = (tData ^ 0x7FE0); // Command and frame (upper 10 bits, bit 5 to 14) are inverted` (https://raw.githubusercontent.com/Arduino-IRremote/Arduino-IRremote/master/src/ir_Denon.hpp).

### Repeat structure: what a real remote sends

- Arduino-IRremote, "Measured at Denon RC 1081": "Denon frames are always sent 3 times. A non inverted (normal), an inverted frame, ending with a normal frame. Repeats are done by just adding an inverted and a normal frame with no extra delay". It uses a 45 ms space between frames. The RC-1081 is the AVR-2308 (EU) remote, the same family as our RC-1080; see the service manual parts list.
- A Flipper capture of a Denon AVR remote (`Denon_AVR_Receiver.ir`, Flipper-IRDB) shows exactly that pattern: Vol_up is normal, inverted, normal; Power (held longer) is N, I, N, I, N. The measured lead-outs are 43 880–43 889 µs. Details in [corroboration-and-remotes.md](./corroboration-and-remotes.md).
- An independent LIRC capture of a Denon remote (palfrader.org, 2012) has `bits 15`, `one 277 1771`, `zero 277 724`, `ptrail 277`, `gap 66474` with `CONST_LENGTH` (a 66.5 ms frame period), and codes in pairs such as `KEY_POWER 0x220C 0x21F3` (normal, then inverted). 0x220C decodes to Denon 2-193 (old POWER toggle) (https://www.palfrader.org/blog/posts/2012/2012-09-29-fun-and-profit-with-lirc/lircd.conf).

**Recommended single press for ir_poc:** `N, I, N` with the stop mark plus a 43.56 ms lead-out after each frame. That is 96 durations, ≈ 197 ms for 02-225. This mimics the OEM remote. `N, I` alone (64 durations) is the minimum that contains both halves. Do not send more (I, N) pairs than needed: the receiver sees them as a held key (volume acceleration; see `ir_volume.md`).

Between separate presses, leave idle time well beyond one frame period so the receiver sees a new key press rather than a hold. The right value is to be measured with the planned `--test-volume-ir` tool. No source gives a minimum inter-press gap for the 888.

### Worked example: 02-225 POWER ON

Bits, frame 1: D = 2 → `0 1 0 0 0`; F = 225 → `1 0 0 0 0 1 1 1`; frame bits `0 0`.
Frame 2: `0 1 0 0 0` + ~F (30) `0 1 1 1 1 0 0 0` + `1 1`.

Frame 1 durations (µs, mark first):

```
264 792  264 1848  264 792  264 792  264 792    ; D = 2
264 1848 264 792  264 792  264 792  264 792  264 1848 264 1848 264 1848  ; F = 225
264 792  264 792                                ; frame bits 0,0
264 43560                                       ; stop mark + lead-out
```

Pronto hex for N + I (generated; carrier word 0x006D ≈ 38 kHz; 0x000A = 10 cycles ≈ 263 µs, 0x001E ≈ 789 µs, 0x0046 ≈ 1841 µs, 0x0679 ≈ 43.57 ms):

```
0000 006D 0000 0020 000A 001E 000A 0046 000A 001E 000A 001E 000A 001E 000A 0046 000A 001E 000A 001E 000A 001E 000A 001E 000A 0046 000A 0046 000A 0046 000A 001E 000A 001E 000A 0679 000A 001E 000A 0046 000A 001E 000A 001E 000A 001E 000A 001E 000A 0046 000A 0046 000A 0046 000A 0046 000A 001E 000A 001E 000A 001E 000A 0046 000A 0046 000A 0679
```

This is the same layout as the IRMP-derived example in Arduino-IRremote's source (`0000 006D 0000 0020 000A 001E … 000A 0679`, commented "5 address bits / 8 command bits / 2 frame bits 0,0 + stop bit + space").

An encoder built from the IRP above matched the Flipper capture of the OEM remote to within 57 µs on every mark and space (lead-out 43 560 vs 43 886 µs).

## 3. Denon-K (Kaseikyo 48-bit)

### IRP

DecodeIR (https://hifi-remote.com/wiki/index.php/Denon):

```
UEI protocol: 00CD
{37k,432}<1,-1,1,-3>(8,-4,84:8,50:8,0:4,D:4,S:4,F:12,((D*16)^S^(F*16)^(F:8:4)):8,1,-173)+
```

(The wiki's `<1,-1,1,-3>` is a typo for `<1,-1|1,-3>`. IrpTransmogrifier has `{37k,432}<1,-1|1,-3>(8,-4,84:8,50:8,0:4,D:4,S:4,F:12,((D*16)^S^(F*16)^(F:8:4)):8,1,-173)*`.) "Denon-K is the member of the Kaseikyo family with OEM_code1=84 and OEM_code2=50" (84 = 0x54, 50 = 0x32, so vendor 0x3254, the same value as Arduino-IRremote's `DENON_VENDOR_ID_CODE 0x3254`).

### Mapping to Denon's own 48-bit table

The Denon PDFs number bits 1–48 in transmission order (each byte LSB-first):

| Bits | Content | Value for 888 main zone |
|---|---|---|
| 1–16 | "DENON CODE" (maker) | 0x54, 0x32 (printed as nibbles `4 5 2 3`) |
| 17–20 | maker parity nibble | 0 (4^5^2^3) |
| 21–24 | Genre1 | 4 |
| 25–28 | Genre2 | 1 (main zone, "K4-1") |
| 29–38 | Data (CH No., 10 bits) | e.g. 292 for QUICK SELECT1 |
| 39–40 | ID bits (Remote ID 2–4 on later models) / top bits of F | 00 |
| 41–48 | Parity | "add the 3rd byte and the 4th byte and the 5th byte with modulo 2 (exclusive-OR)" (3808 doc) |

So D = Genre1, S = Genre2, F = 12-bit (data + 2 ID bits). The frame bytes are `54 32 (D<<4) ((F&15)<<4|S) (F>>4) check`. Every K4-1 row in the 888 doc passes this check, verified by script (e.g. QUICK SELECT1 → `54 32 40 41 12 13`).

### Timings

| Item | Value |
|---|---|
| Carrier | 37 kHz (Arduino-IRremote: "KASEIKYO_UNIT 432 // 16 pulses of 37 kHz") |
| Header | mark 3456, space 1728 |
| Bit 0 | mark 432, space 432 |
| Bit 1 | mark 432, space 1296 |
| Stop | mark 432 |
| Lead-out | 74 736 µs (173 × 432) |
| Per frame | 100 durations, ≈ 134 ms including lead-out |
| Repeat | the whole frame repeats while held (`)+`). There is no inverted frame and no ditto. Send once for a press. |

Arduino-IRremote uses the same values (`KASEIKYO_HEADER_MARK (8 * KASEIKYO_UNIT) // 3456`, `ONE_SPACE … 1296`, `REPEAT_PERIOD 130000`).

## 4. Carrier and receiver notes

- The 888's IR sensor is a Sharp **GP1UM271XK** (service manual "OTHERS: GP1UM271XK (Remote Control Sensor) (FR: IC103)"). Sharp's GP1UM27 series datasheet lists band-pass centres of 40, 36, 38, 36.7 and 56.8 kHz across the 270/271/272/277 suffixes. The extracted text did not let me match a frequency to "271" with certainty; I read it as ~36–37 kHz (https://www.mouser.com/datasheet/2/365/gp1um27x_DS-336787.pdf). Either way, Denon's own remotes send 38 kHz (15-bit) and 37 kHz (Kaseikyo) to it, so per-protocol carriers of 38k / 37k are right. Sending everything at 38 kHz would very likely also work.
- The Flipper capture uses `duty_cycle: 0.33`. Any normal 30–50% duty is fine for a front-panel LED. A wired "remote control in" jack wants the demodulated signal; see the ESPHome subtopic and `ir_volume.md`.

## 5. Reference encoder (Python, ~25 lines)

Used for all checks in this directory:

```python
U, K = 264, 432
def bits_lsb(v, n): return [(v >> i) & 1 for i in range(n)]

def denon_frame(d, f, x):                  # x = 0 (normal) or 3 (inverted frame)
    t = []
    for b in bits_lsb(d, 5) + bits_lsb(f, 8) + bits_lsb(x, 2):
        t += [U, (7 if b else 3) * U]
    return t + [U, 165 * U]                # stop mark + 43.56 ms lead-out

def denon_press(d, f):                     # N, I, N like the OEM RC-1081
    return denon_frame(d, f, 0) + denon_frame(d, ~f & 0xFF, 3) + denon_frame(d, f, 0)

def denon_k(dev, sub, func):               # one Kaseikyo frame, 37 kHz
    by = [0x54, 0x32, dev << 4, ((func & 0xF) << 4) | sub, (func >> 4) & 0xFF]
    by.append(by[2] ^ by[3] ^ by[4])
    t = [8 * K, 4 * K]
    for b in by:
        for bit in bits_lsb(b, 8): t += [K, (3 if bit else 1) * K]
    return t + [K, 173 * K]
```
