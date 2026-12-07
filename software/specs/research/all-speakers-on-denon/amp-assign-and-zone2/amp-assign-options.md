# Amp Assign Options on the Denon AVR-888 / AVR-2308CI

## Overview

The AVR-888 (identical platform to the AVR-2308CI) has 7 discrete amplifier channels. Five are fixed (Front L, Front R, Center, Surround L, Surround R). The remaining two (Surround Back L/R) are re-assignable through the **Amp Assign** menu.

The menu path is: **Manual Setup → Option Setup → Amp Assign**.

## Available Amp Assign Modes

| Mode | SB Amp Channels Drive | Main Zone Capability | Zone 2 Powered? |
|---|---|---|---|
| **ZONE2** (factory default on AVR-2308CI) | Zone 2 L/R speakers via SB terminals | 5.1 channels | Yes |
| **7.1ch** | Surround Back L/R speakers | 7.1 channels | No (pre-out only) |
| **FrontA Bi-Amp** | High/low of Front A speakers | 5.1 channels | No (pre-out only) |
| **FrontB Bi-Amp** | High/low of Front B speakers | 5.1 channels | No (pre-out only) |

Source: [Denon AVR-2308CI Owner's Manual](https://assets.denon.com/documentmaster/us/avr-2308ci-om-e_109.pdf), pages 30 and 57-58; [AVR-2308 Owner's Manual](https://www.denon.com/on/demandware.static/-/Library-Sites-denon_northamerica_shared/default/dw3f76b8b1/downloads/archived/avr-2308-owners-manual-global.pdf), pages 59-61.

## Connection Scenarios (Manual "Settings 1-4")

The manual presents four physical wiring scenarios (the page numbering differs between the AVR-2308 and AVR-2308CI manuals):

**AVR-2308CI numbering:**
- **Setting 1**: 5.1 + Zone 2 stereo (Amp Assign = ZONE2). DEFAULT.
- **Setting 2**: 7.1ch (Amp Assign = 7.1ch).
- **Setting 3**: 5.1 ↔ 2ch switchable (Amp Assign toggles between 5.1 and DIRECT/STEREO 2ch without rewiring).
- **Setting 4**: Bi-amp (Amp Assign = FrontA Bi-Amp or FrontB Bi-Amp).

**AVR-2308 (European) numbering** — same modes, different default order:
- Setting 1: 7.1ch
- Setting 2: 5.1 ↔ 2ch switchable
- Setting 3: 5.1 + Zone 2
- Setting 4: Bi-amp

Sources: [ManualsLib AVR-2308CI page 57](https://www.manualslib.com/manual/38366/Denon-Avr-2308ci.html?page=57), [ManualsLib AVR-2308 page 59](https://www.manualslib.com/manual/38436/Denon-Avr-2308.html?page=59).

## Speaker A and Speaker B Terminals

This is a critical detail: **Speaker A and Speaker B share the same Front L/R amplifier channels.** They are wired in **parallel**, not driven by separate amplifiers.

- The front panel **SPEAKERS** button cycles through: Front A only, Front B only, A+B together.
- When running A+B simultaneously, speakers must be **12–16 ohms** each (two 12 Ω in parallel = 6 Ω, the receiver's minimum).
- With only one set selected (A or B), the standard 6–16 Ω range applies.

This means **Front B is NOT an Amp Assign mode.** The SB amp channels are never involved with the Speaker B terminals (unless you pick "FrontB Bi-Amp", which uses the SB amps to bi-amp the Front B speakers).

Sources: [AVR-2308CI Owner's Manual page 29](https://www.manualslib.com/manual/38366/Denon-Avr-2308ci.html?page=29), confirmed by [AVS Forum discussion](https://www.avsforum.com/threads/speaker-impedance.1231683/), [Audioholics forum](https://forums.audioholics.com/forums/threads/understanding-zone-2-surround-back-and-a-b-speakers.67145/). Manual text: "When using front A and B speakers simultaneously, use speakers with an impedance of 12 to 16 Ω/ohms."

## Key Implication: Front B and Zone 2 Do Not Conflict

Because Speaker B uses the Front L/R amp channels (same as Speaker A), and Zone 2 uses the Surround Back amp channels, selecting Speaker B and Amp Assign = ZONE2 simultaneously is fully supported. These are independent functions.

| Function | Amp Channels Used |
|---|---|
| Front A speakers | Front L + Front R |
| Front B speakers | Front L + Front R (parallel with A) |
| Center speaker | Center |
| Surround L/R speakers | Surround L + Surround R |
| Zone 2 (Amp Assign = ZONE2) | Surround Back L + Surround Back R |
| Subwoofer | Pre-out only (no amp channel) |
