# Corroboration: captures, databases, remotes

Research date: 2026-11-29.

## 1. Real-remote capture (Flipper-IRDB): decoded this session

File: `Audio_and_Video_Receivers/Denon/Denon_AVR_Receiver.ir` in Lucaslhm/Flipper-IRDB (https://raw.githubusercontent.com/Lucaslhm/Flipper-IRDB/refs/heads/main/Audio_and_Video_Receivers/Denon/Denon_AVR_Receiver.ir). It holds raw captures at `frequency: 38000`, `duty_cycle: 0.330000`, with no model named. I decoded them with the Denon IRP (space > 1300 µs = 1):

| Flipper name | Decoded frames (D, F, frame bits) | Dev-OBC | 888 doc meaning |
|---|---|---|---|
| Power | (2,225,0) (2,30,3) (2,225,0) (2,30,3) (2,225,0) | 02-225 | POWER ON |
| Power_off | (2,226,0) (2,29,3) … | 02-226 | POWER OFF |
| Vol_up | (2,241,0) (2,14,3) (2,241,0) | 02-241 | MASTER VOLUME UP |
| Vol_dn | (2,242,0) (2,13,3) … | 02-242 | MASTER VOLUME DOWN |
| Mute | (2,240,0) (2,15,3) … | 02-240 | MUTING |

What this confirms:

- the device/OBC interpretation (D = 2, F as OBC, LSB first)
- the inverted second frame (F inverted, frame bits 11, D not inverted)
- the N, I, N press pattern
- measured lead-outs of 43 880–43 889 µs, against the nominal 43 560 µs
- bit timings within 57 µs of the nominal 264/792/1848 µs. Measured marks run 245–282 µs and spaces 759–818 µs / 1792–1829 µs, so the receiver tolerates roughly ±10%.

The LIRC config at palfrader.org (2012) is an independent capture: `bits 15`, `one 277 1771`, `zero 277 724`, `ptrail 277`, `gap 66474`, `CONST_LENGTH`, codes in normal/inverted pairs (e.g. `KEY_POWER 0x220C 0x21F3`, which is Denon 2-193, the older POWER toggle) (https://www.palfrader.org/blog/posts/2012/2012-09-29-fun-and-profit-with-lirc/lircd.conf). The official LIRC remotes database has Denon RC-1017, RC-1075, RC-1095 and RC-1120, but nothing for RC-1080 or RC-1078 (https://lirc.sourceforge.net/remotes/denon/).

## 2. IRDB (probonopd/irdb)

`codes/Denon/Receiver/` contains `2,-1.csv`, `12,-1.csv` (Denon 15-bit, device 2 and 12), and `4,1.csv`, `4,2.csv`, `4,3.csv`, `4,5.csv`, `4,7.csv` (Denon-K) (https://github.com/probonopd/irdb/tree/master/codes/Denon/Receiver). Relevant content, fetched this session:

- `4,1.csv` (main zone, newer AVRs): `POWER ON,Denon-K,4,1,2`, `POWER OFF,…,3`, `QUICK SELECT / USER PRESET 1,…,292`, `VOLUME UP,…,368`, `VOLUME DOWN,…,369`, `VOLUME MUTE,…,370`. These Kaseikyo main-zone power and volume codes come from later models. They do **not** appear in the 888's K4-1 table, so don't rely on them for the 888.
- `4,3.csv` = Zone 2: `ZONE2 VOLUME UP,…,368`, `ZONE2 VOLUME PRESET 1 (0DB),…,372` / 373 / 374, `ZONE2 INPUT CD,…,706`.
- `4,5.csv` = Zone 3 (`Z3 MUTE,…,370`, `Z3 INP AUX,…,711` …).

So the Denon-K function numbers in the 888 Zone2 doc (6/7 power, 706 CD, 368/369/370 volume and mute) match later Denon usage, while the subdevice used in IRDB for Zone 2 (3) differs from the 888 doc's header (4) and printed bits (5). See code-table.md, section D.

A newer Flipper file (Denon RC-1253 / AVR-X2800H era) uses `protocol: Kaseikyo`, `address: 41 54 32 00`, with `VOL+` command `0x170` = 368, `MUTE` `0x172` = 370 and `CD` `0x2C2` = 706. The same function numbering has lasted into 2020s models (https://raw.githubusercontent.com/Lucaslhm/Flipper-IRDB/refs/heads/main/Audio_and_Video_Receivers/Denon/Denon_RC1253.ir).

## 3. Libraries

- **IRremoteESP8266** `sendDenon()`: 15-bit data is sent with `sendSharpRaw` ("Some Denon devices use a Kaseikyo/Panasonic 48-bit format. Others use the Sharp protocol"). The comment "The expansion bit is not set for Denon vs. set for Sharp" matches the IRP. Tick 263 µs (https://raw.githubusercontent.com/crankyoldgit/IRremoteESP8266/master/src/ir_Denon.cpp).
- **Arduino-IRremote** `ir_Denon.hpp`: unit 260 µs, one-space 7 units, zero-space 3 units, "DENON_AUTO_REPEAT_DISTANCE 45000", "DENON_REPEAT_PERIOD 110000", and N-I-N sending "Measured at Denon RC 1081". `ir_Kaseikyo.hpp` has `sendKaseikyo_Denon()` with vendor `0x3254` (https://raw.githubusercontent.com/Arduino-IRremote/Arduino-IRremote/master/src/ir_Denon.hpp, …/ir_Kaseikyo.hpp).
- **IRDenon** (ESP8266 driving the 2308's wired remote jack, already noted in `ir_volume.md`): https://github.com/aamarioneta/IRDenon.

I did not find an ESPHome or Home Assistant project that targets the AVR-888 or 2308CI specifically. HA/ESPHome users of these models generally use RS-232 or Broadlink learned codes. I didn't search exhaustively, but nothing turned up beyond what `ir_volume.md` already lists.

## 4. Which remote does what

| Remote | Shipped with | Source |
|---|---|---|
| **RC-1080** (main) | AVR-2308CI (NA) **and AVR-888** | 888 manual: "Remote control (RC-1080)" (https://assets.denon.com/documentmaster/us/avr-888-om-e_004.pdf); service manual parts list: "RC-1080 2308CIE3,888E3:MAIN" |
| **RC-1084** (Zone 2 sub remote) | AVR-2308CI only | service manual: "RC-1084 2308CIE3:ZONE"; 2308CI manual: "Sub remote control unit for ZONE2 (RC-1084)" |
| RC-1081 | AVR-2308 (EU/Asia) | service manual: "RC-1081 2308BKE2,2308SRE2,2308E2A"; AVR-2308 manual |
| RC-1082 | AVR-2308 JP | service manual |
| RC-1078 | AVR-2808 / 2808CI | eBay listing: "Specifically designed for the Denon AVR-2808 and AVR-2808CI" (https://www.ebay.co.uk/itm/406739641724) |
| RC-1104 | later (AVR-1909/1509 era per replacement-remote listings) | replacement listings only; not verified |

The 888 owner gets **no** Zone 2 sub-remote. On the RC-1080, Zone 2 is driven by setting "[MODE SELECTOR 1] to 'AUDIO' and [MODE SELECTOR 2] to 'ZONE2'" (2308CI manual, p. 60). That suggests the RC-1080 in Zone 2 mode sends the 15-bit Zone 2 codes (12-141 etc.) or the Kaseikyo Zone 2 set. Which one I could not determine: no capture of an RC-1080 in Zone 2 mode was found.

**Do the RC-1078 / RC-1104 use the same device codes?** Denon has used the same 15-bit system addresses for AVRs for a long time (AV AMP `01000` = device 2, AVP `00110` = device 12). The genre tables in the AVR-2803 (2003), AVR-3808 (2007), AVR-2310 (2009) and AVR-2113 (2012) docs all use them, with the same row meanings for power, volume, inputs and presets. So an RC-1078 (2808) in AVR mode almost certainly sends 02-225, 02-241 etc. that the 888 understands. Model-specific extras can differ. This is an inference from the docs, not a per-remote capture.

## 5. Remote ID caveat

The 888 has "Option Setup → Remote ID Setup", selectable 1–4. The manual says: "When using the AVR-888 with only the included remote control unit (RC-1080), there is no need to make settings … Match the ID setting of the remote control unit and the receiver." The sibling 3808 doc's "REMOTE ID SETTING (default ID 1)" table shows the 15-bit (Sharp-format) codes are valid only for **ID 1** ("SHARP&K4-1"). IDs 2–4 use Kaseikyo-only genres K4-2 (main) and K4-4 (Zone 2) with ID bits 39–40 set. **Keep the 888 at Remote ID 1.** If the 15-bit codes are ignored on the bench, check this setting first.
