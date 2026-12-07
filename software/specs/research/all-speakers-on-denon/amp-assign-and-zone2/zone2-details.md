# Zone 2 on the Denon AVR-888 / AVR-2308CI

## Two Methods to Get Zone 2 Audio

The AVR-888/2308CI provides two independent Zone 2 output paths:

### 1. Powered Zone 2 (via SB amp channels)

- Requires **Amp Assign = ZONE2**
- Speakers connect to the **SURR. BACK / AMP ASSIGN** speaker terminals
- Uses the Surround Back amplifier channels (100W per channel at 8 Ω)
- Main zone is limited to **5.1 channels** (no surround back)
- Zone 2 volume is adjustable via the receiver (-70 dB to +18 dB)

### 2. Zone 2 Pre-Out (via ZONE2 OUT RCA jacks)

- **Always available** on the rear panel, regardless of Amp Assign setting
- Requires an **external amplifier** to drive Zone 2 speakers
- Allows **7.1 channels** in the main zone (Amp Assign = 7.1ch)
- When Amp Assign is NOT set to ZONE2, Zone 2 volume control via the receiver may be limited or fixed

Manual quote (page 22): "If another pre-main (integrated) amplifier is connected, the ZONE2 out connectors can be used to play a different program source in ZONE2 at the same time."

Manual quote (page 61, AVR-2308): The Zone 2 pre-out section describes "prepare pre-main amplifiers for ZONE2" using the ZONE2 OUT connectors, with "the main zone maintains full 7.1-channel capability while Zone 2 operates independently."

Sources: [ManualsLib AVR-2308CI page 22](https://www.manualslib.com/manual/38366/Denon-Avr-2308ci.html?page=22), [ManualsLib AVR-2308 page 61](https://www.manualslib.com/manual/38436/Denon-Avr-2308.html?page=61).

## Zone 2 Source Restrictions

**Analog only.** Manual quote: "Digital audio signals input from the COAXIAL or OPTICAL connectors cannot be played in multi-zone."

This means only sources connected via analog RCA cables can be routed to Zone 2. HDMI, optical, and coaxial digital sources are excluded.

Zone 2 can play a **different source** from the main zone simultaneously.

Source: [ManualsLib AVR-2308CI page 60](https://www.manualslib.com/manual/38366/Denon-Avr-2308ci.html?page=60).

## Zone 2 Volume and Level Controls

### Volume Range

- **Range**: -70 dB to +18 dB
- **Volume Limit** options: OFF, -20 dB, -10 dB, 0 dB
- **Power On Level**: Last (remembers previous level), or a fixed value from -80 dB to +18 dB

### Channel Levels (Trim)

Zone 2 has its own channel-level trims:
- **L ch Level**: -12 dB to +12 dB (default 0 dB)
- **R ch Level**: -12 dB to +12 dB (default 0 dB)

These allow balancing the two Zone 2 channels independently.

### Mute Level

- **Full**: Sound cut off entirely
- **-40 dB**: 40 dB attenuation
- **-20 dB**: 20 dB attenuation

### Volume Control Restriction

Manual quote: "The ZONE2 volume can be adjusted only when 'ZONE2' is selected at menu 'Manual Setup' – 'Option Setup' – 'Amp Assign.'"

**Inference (not confirmed by a second source):** When Amp Assign is set to something other than ZONE2, the Zone 2 pre-out likely outputs at a fixed level. Volume control for Zone 2 (via front panel, remote, or serial commands) requires Amp Assign = ZONE2.

Source: [ManualsLib AVR-2308CI page 33](https://www.manualslib.com/manual/38366/Denon-Avr-2308ci.html?page=33), [ManualsLib AVR-2308CI page 60](https://www.manualslib.com/manual/38366/Denon-Avr-2308ci.html?page=60).

## Zone 2 Control

- **Power**: Independent ON/OFF via front panel button, remote, or serial (Z2ON / Z2OFF)
- **Source**: Independent selection from main zone
- **Volume**: Independent from main zone (when Amp Assign = ZONE2)
- **Mute**: Independent mute with configurable attenuation level
