# 7CH STEREO and Channel Levels on the Denon AVR-888

## Bottom Line

The AVR-888's 7CH STEREO mode sends the stereo left channel to all left-side speakers (FL, SL, SBL) and the right channel to all right-side speakers (FR, SR, SBR), with a mono L+R sum to the center and bass-managed output to the subwoofer. When the surround back amps are assigned to Zone 2 (the user's proposed layout), the mode automatically becomes **5CH STEREO** (FL, FR, C, SL, SR, SW) -- it stays available, just without the surround back pair. Per-channel level trims are stored independently per surround mode, so the surround L/R (kitchen) speakers can be trimmed quieter than the fronts in 5CH STEREO without affecting trims in STEREO mode. This directly enables the "Kitchen Speakers switch" concept: switch between 5CH STEREO (kitchen on) and STEREO (kitchen off), with each mode holding its own channel levels.

## Key Findings

- **5CH STEREO fallback works**: When Amp Assign = Zone 2, surround back speaker config goes to "None" and the mode displays as "5CH STEREO". It still plays FL, FR, C, SL, SR, SW. Confirmed by the manual footnote ("z3: If the surround back speaker setup is set to 'None', then '5CH STEREO' is displayed") and by a real user report on JustAnswer.
  - Source: [AVR-2308CI manual (PDF)](https://downloads.denon.com/documentmaster/us/avr-2308ci-om-e_109.pdf), surround mode table footnotes

- **Signal routing in 7CH/5CH STEREO**: Left channel to all left speakers, right to all right, L+R mono to center, bass-managed to sub. No artificial delay/reverb effects are applied (described as "free of delay effects" by Denon). Speaker distance compensation still applies since the mode goes through the DSP pipeline.
  - Source: [AVR-2807 manual](https://assets.denon.com/DocumentMaster/us/AVR-2807-OM-English-EU.pdf); [Audioholics AVR-2307CI review](https://www.audioholics.com/reviews/receivers/denon-avr-2307ci-receiver-review)

- **Per-mode channel levels (trims)**: The manual says "the volumes of the different speakers are stored for the individual surround modes." Audioholics independently confirms "independent channel trims per mode and input." Range is -12 to +12 dB, 0.5 dB steps. A fader function also adjusts all front or all rear speakers together.
  - Source: [AVR-2308CI manual](https://downloads.denon.com/documentmaster/us/avr-2308ci-om-e_109.pdf) p. 30 and memory section; [Audioholics review](https://www.audioholics.com/av-receiver-reviews/avr-2308ci); [Crutchfield AVR-2308CI](https://www.crutchfield.com/p_033AV2308C/Denon-AVR-2308CI.html)

- **Works with all input types**: 7CH/5CH STEREO is selectable for every input signal type (analog, 2ch PCM optical, Dolby Digital, DTS, etc.). The mode availability table shows all-S for this mode.
  - Source: AVR-2308CI manual surround mode selectability table

- **Audyssey MultEQ applies but no Dynamic EQ**: Room EQ is adjustable (S) in 7CH STEREO. Audyssey corrections apply to all channels, including surrounds. Since the kitchen speakers are in a different room, Audyssey's surround corrections (calibrated for the main room) would be wrong for the kitchen. Solution: disable Audyssey in 5CH STEREO mode (the setting is stored per mode). This model does NOT have Dynamic EQ.
  - Source: AVR-2308CI manual p. 43 and surround parameter table p. 61-62

- **Speaker A/B does not affect surround channels**: The Speaker A/B buttons control which front speaker pair is active. They do not change what 5CH/7CH STEREO sends to surround L/R. Kitchen speakers on SL/SR always play in 5CH STEREO regardless of front speaker selection.
  - Source: AVR-2308CI manual; [ManualsLib AVR-888](https://www.manualslib.com/manual/38391/Denon-Avr-888.html)

- **Speaker config Small/Large**: Setting surround speakers to "Small" routes bass below the crossover to the sub. The left/right signal still goes to the surround speakers above crossover. Crossover is independently configurable per speaker group.
  - Source: AVR-2308CI manual p. 26-27

- **Mode stored per input**: Auto surround mode function remembers the last surround mode per input signal type. The service can override this via serial command (covered by serial-control subtopic).
  - Source: AVR-2308CI manual, Auto Surround Mode section

## Details

- [mode-details.md](./mode-details.md) -- Full signal routing table, 5CH STEREO fallback mechanism, input compatibility, surround parameter adjustability table, delay behavior. Read this for the exact specification of what each speaker gets.
- [channel-levels-and-audyssey.md](./channel-levels-and-audyssey.md) -- Two-layer channel level system (global + per-mode), Audyssey EQ options and their interaction with 7CH STEREO, speaker configuration effects (Small/Large/None), Speaker A/B behavior, fader function, mode memory per input.

## Open Questions / Gaps

- **Exact per-mode channel level UI on page 48**: The manual references page 48 for per-mode channel level adjustment, but ManualsLib showed XM Radio content on that page. The mechanism exists (confirmed by multiple sources including Audioholics and Crutchfield), but the exact button sequence to adjust during playback could not be extracted from the online manual. The serial-control subtopic may provide the serial command equivalent (CV commands).
- **Center channel in 5CH STEREO with no center speaker**: If the user does not have a physical center speaker connected (set to "None"), the center's L+R mono signal gets phantom-mixed into FL/FR. This is a minor point; the user likely has a center speaker, but it was not confirmed.
- **Audio dropout on mode switch**: Whether switching between STEREO and 5CH STEREO causes a momentary mute or audible glitch -- this is documented in the serial-control subtopic, not here.

## Sources

- [AVR-2308CI Owner's Manual (US PDF)](https://downloads.denon.com/documentmaster/us/avr-2308ci-om-e_109.pdf) -- Primary source for all mode tables, speaker config, channel levels, Audyssey. 2007.
- [AVR-2308 Owner's Manual (UK PDF)](https://assets.denon.com/DocumentMaster/UK/Bed_AVR-2308.pdf) -- Same platform, slightly different page numbers. 2007.
- [ManualsLib: Denon AVR-888 Owner's Manual](https://www.manualslib.com/manual/38391/Denon-Avr-888.html) -- Page-by-page browsable version of the AVR-888 (identical to 2308CI for modes/DSP).
- [AVR-2807 Owner's Manual (PDF)](https://assets.denon.com/DocumentMaster/us/AVR-2807-OM-English-EU.pdf) -- Explicit 7CH STEREO signal routing description (L to left speakers, R to right, L+R to center).
- [Audioholics: Denon AVR-2308CI Review](https://www.audioholics.com/av-receiver-reviews/avr-2308ci) -- Independent confirmation of per-mode channel trims, Audyssey behavior. 2007.
- [Crutchfield: Denon AVR-2308CI](https://www.crutchfield.com/p_033AV2308C/Denon-AVR-2308CI.html) -- Product page confirming Personal Memory Plus (per-mode level storage).
- [AVS Forum: Official AVR-2308CI/888 Thread](https://www.avsforum.com/threads/the-official-denon-avr-2308ci-avr-888-owners-thread.944567/) -- User reports confirming 5CH STEREO behavior.
- [AVS Forum: Denon AVR with A+B speaker output](https://www.avsforum.com/threads/denon-avr-with-a-b-speaker-output.3130952/) -- User confirms 5ch/7ch stereo as a multi-room approach.
- [JustAnswer: Denon AVR-2308CI](https://www.justanswer.com/home-theater-stereo/8gt2a-denon-avr-2308ci-receiver-five-speakers-wired.html) -- Real user confirms Amp Assign=Zone2 causes 5CH STEREO display.
- [Denon AVR-1707 Info Sheet](https://www.denon.com/on/demandware.static/-/Library-Sites-denon_europe_shared/default/dw841fbdd7/downloads/archived/avr-1707-info-sheet-en.pdf) -- "free of delay effects" description of 7CH STEREO.
