# 7CH STEREO / 5CH STEREO Mode Details on the AVR-888 / AVR-2308CI

## Signal Routing

From the Denon AVR-2807 manual (same-era sibling, identical DSP mode):

> "This mode lets you enjoy stereo sound with 7 speakers. The front L (R) channel signals are played from the surround and surround back L (R) channels and only the in-phase component of the L and R channels is played on the center channel."
>
> -- [AVR-2807 Owner's Manual](https://assets.denon.com/DocumentMaster/us/AVR-2807-OM-English-EU.pdf), DSP Simulation section

Confirmed by the AVR-2308CI manual:

> "7CH STEREO: This mode is for enjoying stereo sound from all speakers."
>
> -- [AVR-2308CI Owner's Manual](https://downloads.denon.com/documentmaster/us/avr-2308ci-om-e_109.pdf), p. 37

### Per-channel signal in 7CH STEREO

| Output | Signal |
|--------|--------|
| Front L (FL) | Left channel |
| Front R (FR) | Right channel |
| Center (C) | Mono sum (in-phase component of L+R) |
| Surround L (SL) | Left channel (same as FL) |
| Surround R (SR) | Right channel (same as FR) |
| Surround Back L (SBL) | Left channel (same as FL) |
| Surround Back R (SBR) | Right channel (same as FR) |
| Subwoofer (SW) | Bass-managed output (from channels set to "Small") |

The surround mode output table in the AVR-888 manual (p. 64) marks all channels as **S** (signal present) for 7CH STEREO, not D (dependent on speaker config). This means every configured speaker gets signal.

Source: [ManualsLib AVR-888 p. 64](https://www.manualslib.com/manual/38391/Denon-Avr-888.html?page=64), [Audioholics AVR-2307CI review](https://www.audioholics.com/reviews/receivers/denon-avr-2307ci-receiver-review)

### Per-channel signal in STEREO mode (for comparison)

| Output | Signal |
|--------|--------|
| Front L (FL) | Left channel |
| Front R (FR) | Right channel |
| Center (C) | None |
| Surround L/R | None |
| Surround Back L/R | None |
| Subwoofer (SW) | Bass-managed output (if sub configured) |

Manual description: "Sound is output from the front left and right speakers and subwoofer." (p. 37)

## 5CH STEREO Fallback

The manual states explicitly:

> "z3: If the surround back speaker setup is set to 'None', then '5CH STEREO' is displayed."
>
> -- AVR-2308CI Owner's Manual, surround mode availability table footnotes

This means:
- When Amp Assign = Zone 2 or Amp Assign = Front B, the SB amp channels are reassigned and "Surround Back Speaker" goes to "None" automatically.
- The mode changes its name to **5CH STEREO** and plays to FL, FR, C, SL, SR, and SW only.
- The mode is still selectable and functional -- it does NOT become unavailable.

Confirmed by a real user on JustAnswer:

> "I have set the Amp Assign to Zone2 ... My unit, which is an AVR 2308CI, shows the first option as 5CH STEREO. I don't have a 7 CH option available."
>
> -- [JustAnswer: Denon AVR-2308CI](https://www.justanswer.com/home-theater-stereo/8gt2a-denon-avr-2308ci-receiver-five-speakers-wired.html)

And by an AVS Forum post:

> "on a 3.1 setup (I also run 3.1) the 5 CH STEREO mode should effectively be identical to STEREO mode, but with the center channel mixed in."
>
> -- [AVS Forum official 2308CI/888 thread, p. 10](https://www.avsforum.com/threads/the-official-denon-avr-2308ci-avr-888-owners-thread.944567/page-10)

## Input Signal Compatibility

The surround mode selectability table (AVR-2308CI manual) shows all S (selectable) across all input signal types for "7CH STEREO z3":

```
DSP SIMULATION
7CH STEREO z3  S S S S S S S S S S S S S
```

The column types include analog 2ch, PCM 2ch, Dolby Digital 2ch, DTS 2ch, Dolby Digital multichannel, DTS multichannel, and others. **7CH STEREO works with every input signal type**, including:
- 2-channel PCM on optical (S/PDIF)
- 2-channel analog (CD, Phono)
- Multichannel digital signals (Dolby Digital, DTS)

Source: AVR-2308CI manual surround mode selectability table; [AVR-888 ManualsLib p. 66-67](https://www.manualslib.com/manual/38391/Denon-Avr-888.html?page=66)

## Delay and Distance

The Denon AVR-1707 info sheet (same-era model) describes the mode as:

> "DENON's popular 7 Channel Stereo mode transforms your favorite 2-channel sources ... into exciting surround sound, **free of delay effects and unnatural artifacts**, from all 7 speakers."
>
> -- [Denon AVR-1707 Info Sheet](https://www.denon.com/on/demandware.static/-/Library-Sites-denon_europe_shared/default/dw841fbdd7/downloads/archived/avr-1707-info-sheet-en.pdf)

"Free of delay effects" refers to the DSP simulation parameters (ROOM SIZE, EFFECT LEVEL, DELAY TIME) which are marked A (not adjustable) for 7CH STEREO in the parameter table. The mode does NOT apply artificial reverb or room simulation.

However, **speaker distance compensation (time alignment)** is a separate system-level feature tied to Speaker Configuration, not the surround mode's DSP parameters. The distance settings (0.0-60.0 ft, 0.1 ft resolution) apply to all modes that go through the DSP pipeline. Since 7CH STEREO is a DSP mode (not DIRECT or PURE DIRECT), distance compensation is active.

Source: AVR-2308CI manual surround parameter table (p. 61-62), speaker distance setup (p. 27)

## Surround Parameters Adjustable in 7CH STEREO

From the AVR-2308CI surround parameter table:

| Parameter | 7CH STEREO |
|-----------|-----------|
| MODE (DSP simulation sub-mode) | S (adjustable) |
| ROOM SIZE | D (displayed, determined by config) |
| EFFECT LEVEL | D |
| DELAY TIME | D |
| Subwoofer level | D |
| Night Mode | S (default: OFF) |
| Room EQ | S (default: 0 dB) |
| RESTORER (compressed audio) | A (not adjustable) |
| Tone Control | S (adjustable) |
| Cinema EQ | A |
| LFE Level | A |
| Other DSP parameters (PANORAMA, DIMENSION, CENTER WIDTH, etc.) | A (not adjustable) |

Key observations:
- **Room EQ (Audyssey) is available** in 7CH STEREO
- **Night Mode is available**
- **Tone Control is available**
- DSP simulation effects (room size, reverb, delay time) are NOT applied
- RESTORER (compressed audio enhancement) does not work in this mode

Source: [AVR-2308CI manual](https://downloads.denon.com/documentmaster/us/avr-2308ci-om-e_109.pdf) p. 61-62; [UK AVR-2308 manual](https://assets.denon.com/DocumentMaster/UK/Bed_AVR-2308.pdf) p. 62-63
