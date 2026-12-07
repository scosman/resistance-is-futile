# Serial commands and responses for mode control on the AVR-888

Research date: 2026-12-06. All command syntax from the AVR-888 / AVR-2308CI serial protocol Ver. 5.4.0 ([ManualOwl page 5](https://www.manualowl.com/m/Denon/AVR-888/Manual/170519?page=5), [page 7](https://www.manualowl.com/m/Denon/AVR-888/Manual/170519?page=7)). Cross-checked against the AVR-2808CI v5.3.0 and AVR-3311CI v7.1.0 documents for context. Existing serial research in the repo: `stereo_v2/software/specs/projects/serial_driver/research/denon-serial/denon-protocol/protocol-document.md`.

## MS: surround mode (pp.7-8, pp.21-22 of v5.4.0)

### Commands

| Command | Function |
|---|---|
| `MSDIRECT<CR>` | Select DIRECT mode |
| `MSPURE DIRECT<CR>` | Select PURE DIRECT mode |
| `MSSTEREO<CR>` | Select STEREO mode |
| `MSSTANDARD<CR>` | Select STANDARD (Dolby/DTS) surround mode |
| `MSDOLBY DIGITAL<CR>` | Select Dolby Digital mode |
| `MSDTS SURROUND<CR>` | Select DTS Surround mode (note: command table says `SUROUND`, event table says `SURROUND`) |
| `MSNEURAL<CR>` | Select Neural mode (North America model only) |
| `MS7CH STEREO<CR>` | Select 7CH STEREO mode |
| `MSROCK ARENA<CR>` | Select Rock Arena DSP simulation |
| `MSJAZZ CLUB<CR>` | Select Jazz Club DSP simulation |
| `MSMONO MOVIE<CR>` | Select Mono Movie mode |
| `MSMATRIX<CR>` | Select Matrix mode |
| `MSVIDEO GAME<CR>` | Select Video Game mode |
| `MSVIRTUAL<CR>` | Select Virtual mode |
| `MS?<CR>` | Query current surround mode |
| `MSQUICK1<CR>` through `MSQUICK3<CR>` | Quick Select mode recall |
| `MSQUICK1 MEMORY<CR>` through `MSQUICK3 MEMORY<CR>` | Quick Select mode store |
| `MSQUICK ?<CR>` | Query Quick Select mode |

### Events/responses (additional values in event table but not command table)

| Event | Meaning |
|---|---|
| `MSSTEREO` | Stereo mode active |
| `MSDIRECT` | Direct mode active |
| `MSPURE DIRECT` | Pure Direct active |
| `MS7CH STEREO` | 7CH Stereo active |
| `MS5CH STEREO` | 5CH Stereo active (event only; command table has only `7CH STEREO`) |
| `MSMULTI CH IN` | Multi-channel input detected |
| `MSMULTI CH IN 7.1` | 7.1 multi-channel input |
| `MSDOLBY PL2 C` / `MSDOLBY PL2 M` / `MSDOLBY PL2 G` | Dolby PLII cinema/music/game |
| `MSDOLBY PL2X C` / `MSDOLBY PL2X M` / `MSDOLBY PL2X G` | Dolby PLIIx cinema/music/game |
| `MSVIRTUAL` | Virtual mode |
| `MSQUICK0` | Quick Select off |

**Key for the Kitchen switch:** The two modes that matter are `MS7CH STEREO` (all speakers play stereo) and `MSSTEREO` (only front L/R and sub). The command sends are `MS7CH STEREO<CR>` and `MSSTEREO<CR>`.

**5CH vs 7CH STEREO:** The event table lists both `MS5CH STEREO` and `MS7CH STEREO`, but the command table has only `MS7CH STEREO` (not 5CH). The AVR-5805CI document says: "5CH STEREO / 7CH STEREO — Both are received as '5CH/7CH/9CH STEREO', the surround mode which changed return as EVENT." This means the amp auto-selects 5CH or 7CH based on how many speakers are configured; the same `MS7CH STEREO` command selects whichever is available.

**Later models (2009+) changed the command:** Starting with the AVR-3311CI v7.1.0 (2010) and AVR-2311CI v7.0.0, the command becomes `MSMCH STEREO` ("---5/7CH STEREO mode"). The event still returns `MS5CH STEREO` or `MS7CH STEREO`. On the AVR-888 (v5.4.0), use `MS7CH STEREO` exactly.

## CV: channel volume (pp.5-6, pp.19-20 of v5.4.0)

### Commands (from AVR-888 ManualOwl page 5)

| Command | Channel | Range |
|---|---|---|
| `CVFL UP/DOWN/**<CR>` | Front Left | 38-62, 50=0dB |
| `CVFR UP/DOWN/**<CR>` | Front Right | 38-62, 50=0dB |
| `CVC UP/DOWN/**<CR>` | Center | 38-62, 50=0dB |
| `CVSW UP/DOWN/**<CR>` | Subwoofer | 00,38-62; 50=0dB, 00=OFF |
| `CVSL UP/DOWN/**<CR>` | Surround Left | 38-62, 50=0dB |
| `CVSR UP/DOWN/**<CR>` | Surround Right | 38-62, 50=0dB |
| `CVSBL UP/DOWN/**<CR>` | Surround Back Left (at SBch 2SP) | 38-62, 50=0dB |
| `CVSBR UP/DOWN/**<CR>` | Surround Back Right (at SBch 2SP) | 38-62, 50=0dB |
| `CV?<CR>` | Query all channel volumes | returns all channels |

The `MV, CV COMMAND : "*" parameter uses two or three ASCII characters` (half-dB steps, same J encoding as MV: `50` = 0dB, `505` = +0.5dB, `495` = -0.5dB).

Range: 38 (-12dB) to 62 (+12dB). 50 = 0dB. The subwoofer also supports `00` = OFF (defined "ONLY SWch in DIRECT mode" per v5.4.0). Other channels do not document `00=OFF`.

### Events (protocol rules B, C)

Rule B: "Since CHANNEL VOLUME changes simultaneously when the SURROUND MODE changes, the value of the channel volume of all channels returns as EVENT."

Rule C: "CHANNEL VOLUME returns the data of ALL channels by the present SURROUND MODE also including an intact channel. In this case, the data of an intact channel is set to '50'."

So after every `MS` change, expect a burst of `CV` events for every channel, with channels not used by the new mode reported as `50` (0dB).

### CV response to CV?

The `CV?` query returns all channels. Modern units (alsak0de doc) end with a `CVEND` sentinel. This is not documented for v5.4.0 but may be present. Parse lines until the response window closes.

## PSFRONT: Speaker A/B (NOT in v5.4.0, but likely works)

### Not documented in the AVR-888 protocol

The `PSFRONT` command does **not** appear in the Ver. 5.4.0 command or event tables. It first appears in:
- AVR-2310CI / AVR-890 / AVC-2310 protocol v6.5.0 (2009): `PSFRONT SPA`, `PSFRONT SPB`, `PSFRONT A+B`, `PSFRONT?`
- All later documents (AVR-2113CI, AVR-3313CI, AVR-X3000, AVR-X4000, etc.)

### Field evidence that the AVR-2308 supports it

A real AVR-2308 (European twin of the 2308CI, same firmware) sent `PSFRONT A` as an unsolicited event after waking from standby ([home-assistant/core#172692](https://github.com/home-assistant/core/issues/172692), 2026-06-11). The existing repo research notes this:

> "A real AVR-2308 has also been seen to send `PSFRONT A`, which is **not** in the 5.4.0 tables" — [protocol-document.md](../../../projects/serial_driver/research/denon-serial/denon-protocol/protocol-document.md)

This suggests the firmware supports `PSFRONT` even though v5.4.0 omits it. The expected commands would be:

| Command | Function |
|---|---|
| `PSFRONT SPA<CR>` | Select Speaker A only |
| `PSFRONT SPB<CR>` | Select Speaker B only |
| `PSFRONT A+B<CR>` | Select Speaker A + B |
| `PSFRONT?<CR>` | Query front speaker selection |

**Needs bench testing.** If `PSFRONT SPA` works, it provides another way to toggle the kitchen speakers (if they were on Front B). But the proposed design puts kitchen speakers on surround L/R, not Front B, so PSFRONT is not critical for the Kitchen switch.

## Z2: Zone 2 (pp.13, pp.26 of v5.4.0)

Already documented in the existing serial research. Summary:

| Command | Function |
|---|---|
| `Z2ON<CR>` | Zone 2 on |
| `Z2OFF<CR>` | Zone 2 off |
| `Z2<source><CR>` | Zone 2 select source (e.g. `Z2CD`, `Z2PHONO`) |
| `Z2SOURCE<CR>` | Zone 2 "mode cancel" (follows main source, or off; ambiguous) |
| `Z2UP/DOWN<CR>` | Zone 2 volume up/down |
| `Z2**<CR>` | Zone 2 volume absolute (2 digits, 10-98; 80=0dB; 99=---) |
| `Z2?<CR>` | Query Zone 2 status (multi-line reply: power, source, volume) |
| `Z2MUON/Z2MUOFF<CR>` | Zone 2 mute |
| `Z2MU?<CR>` | Query Zone 2 mute |

Zone 2 volume is whole-dB only (no half-dB steps). Range: -70dB to +18dB.

## Amp Assign over serial: NOT AVAILABLE

**No serial command exists for changing Amp Assign** in any Denon protocol document from any generation. The `SSP` prefix does not appear in any document found. Amp Assign is a menu-only setting (`Manual Setup > Option Setup > Amp Assign`). The user must set it from the OSD.

The AVR-888 ships with Amp Assign = ZONE2 by default ([manual p.29](https://www.manualslib.com/manual/38391/Denon-Avr-888.html?page=29): "By default, the AVR-888's 'Amp Assign' setting is set to 'ZONE2'").

## Verified against the primary document (2026-12-06)

Checked in the Denon PDF (`avr-2308ciserialprotocol_ver540.pdf`, "Ver. 5.4.0, Application model: AVR-2308CI", 35 pages), the same document `src/stereo/serial/protocol.py` uses:

- Commands: `MSSTEREO`, `MS7CH STEREO`, `MS?`, `CVSL`/`CVSR` `38`–`62` (`50` = 0 dB), `CV?`, `Z2ON`/`Z2OFF`, `Z2CD`, `Z2**`, `Z2CVFL`/`Z2CVFR` `38`–`62`, `Z2CV?`: present.
- Events: `MS5CH STEREO` and `MS7CH STEREO` both present; no `MS5CH STEREO` command.
- Rules B–G (p.4): an input change also changes the surround mode (D); a mode change sends the CV of all channels (B, C).
- Also present and useful: `PSROOM EQ:OFF` / `:AUDYSSEY` / `?` (Audyssey for the current mode), `PSSB:ON` / `PSSB:OFF` / `PSSB: ?` (surround back speaker mode).
- Not present: `PSFRONT` (Speaker A/B), any Amp Assign command.

## Sources

- [AVR-888 serial protocol v5.4.0 (ManualOwl)](https://www.manualowl.com/m/Denon/AVR-888/Manual/170519?page=1)
- [AVR-2308CI serial protocol v5.4.0 (Denon PDF)](https://downloads.denon.com/documentmaster/us/avr-2308ciserialprotocol_ver540.pdf)
- [AVR-2808CI serial protocol v5.3.0](https://downloads.denon.com/documentmaster/us/avr-2808ciserialprotocol_ver530.pdf)
- [AVR-3311CI serial protocol v7.1.0](http://assets.denon.com/DocumentMaster/DE/457_AVR3311CI_AVR3311_991_PROTOCOL_V710.pdf)
- [AVR-5805CI serial protocol v4372-1](https://downloads.denon.com/documentmaster/us/avr-5805ci_5805up_serialprotocol_v4372-1.pdf)
- [AVR-2310CI protocol v6.5.0](http://assets.denon.com/DocumentMaster/DE/413_AVR2310CI_2310_890_AVC2310_PROTOCOL_V650.pdf)
- [alsak0de Marantz/Denon telnet protocol](https://github.com/alsak0de/marantz-denon-mqtt/blob/main/docs/telnet/MARANTZ_DENON_TELNET_PROTOCOL.md)
- [AI4AV Denon command spec](https://ai4av.net/devices/denon/denon_unknown_series_serial)
- Existing repo research: `denon-serial/denon-protocol/protocol-document.md`
- [home-assistant/core#172692](https://github.com/home-assistant/core/issues/172692): PSFRONT A field observation
