# Channel Levels, Audyssey, and Speaker Configuration in 7CH STEREO

## Channel Level System

The AVR-888 / AVR-2308CI has **two layers** of channel level adjustment:

### 1. Setup Menu Channel Level (Global)

From the manual (p. 30):

> "Adjust channel levels to obtain equal volume from all speakers."

- **Range**: -12 dB to +12 dB per channel, 0.5 dB steps
- **Scope**: "When 'Channel Level' is adjusted, the adjusted values are set for all the surround modes."
- **Channels available**: All configured speakers (speakers set to "None" in Speaker Configuration are not displayed)

This is the base calibration layer, typically set by Audyssey or manual test-tone calibration.

Source: [AVR-2308CI manual](https://downloads.denon.com/documentmaster/us/avr-2308ci-om-e_109.pdf), p. 30

### 2. Per-Mode Channel Level (Stored Per Surround Mode)

The manual explicitly states:

> "To adjust the channel level separately for the different surround modes, use the operation see page 48."
>
> -- AVR-2308CI manual, p. 30

And:

> "The surround parameters, tone control, room EQ settings and the volumes of the different speakers are stored for the individual surround modes."
>
> -- AVR-2308CI manual, "Last Function Memory" section

Crutchfield's product page confirms:

> "Personal Memory Plus: The receiver has a personal memorize function that automatically memorizes the surround modes and input modes selected for the different input sources. When the input source is switched, the modes set for that source last time it was used are automatically recalled. The surround parameters, tone control settings, **and playback level balance for the different output channels are memorized for each surround mode**."
>
> -- [Crutchfield AVR-2308CI](https://www.crutchfield.com/p_033AV2308C/Denon-AVR-2308CI.html)

The Audioholics review calls this out as a highlight feature:

> "Such stand out features include: .5dB channel trims, .1ft delay adjustability, **independent channel trims per mode and input**, independent crossover settings per speaker pair and 2CH vs multi channel mode"
>
> -- [Audioholics AVR-2308CI Review](https://www.audioholics.com/av-receiver-reviews/avr-2308ci)

**This means**: You can set surround L/R to -6 dB in 7CH STEREO (or 5CH STEREO) mode, and those trims will be stored independently from the trims in STEREO mode or any other mode. The front L/R can remain at 0 dB. When the mode switches, the per-mode trims switch with it.

### 3. Fader Function (Front/Rear Balance)

From the manual:

> "Fader Function: This function lets you adjust (fade) the sound from all the front or rear speakers at once."
>
> "The fader function does not affect the subwoofer."
>
> "The fader can be adjusted until the volume of the speaker adjusted to the lowest value is -12 dB."

This provides a quick front-vs-rear balance without adjusting individual channels. Useful for the multi-room use case: lower all rear/surround speakers relative to front with one control.

Source: AVR-2308CI manual, channel level section

### Test Tone Adjustment (Remote)

> "Adjusting with the main remote control unit using the test tones is only possible in the 'Auto' mode and only effective in the STANDARD mode. The adjusted levels for the different modes are automatically stored in the memory."

This means test-tone-based adjustment via the remote stores trims per mode automatically.

## Audyssey on This Model

The AVR-888 / AVR-2308CI has **Audyssey MultEQ** (6-point measurement). It does **NOT** have:
- Dynamic EQ (introduced in later models)
- Dynamic Volume
- MultEQ XT or XT32

### Audyssey EQ Options

From the manual (p. 43):
- **Audyssey**: Optimizes frequency response with high-frequency roll-off (for reflected sound balance)
- **Audyssey Byp. L/R**: Same but bypasses front L/R (keeps front speakers unprocessed)
- **Audyssey Flat**: Optimizes frequency response to flat target (no HF roll-off)
- **Manual**: User-defined 9-band graphic EQ per channel
- **OFF**: No EQ

### Audyssey in 7CH STEREO

The surround parameter table shows Room EQ = **S (adjustable)** for 7CH STEREO, with a default of "0 dB" (which likely means the default is OFF or flat). This confirms:

- **Audyssey EQ corrections apply in 7CH STEREO** if enabled
- The user can enable or disable Audyssey per mode (Room EQ is stored per surround mode)
- Audyssey applies its per-channel corrections to surround speakers, which means kitchen speakers on SL/SR would get room-corrected output

**Practical consideration**: Audyssey was calibrated for the main listening room. The kitchen speakers (on SL/SR) are in a different room, so Audyssey's corrections for those channels (measured at the main room listening position) would not be appropriate for the kitchen. Options:
1. Disable Audyssey in 7CH STEREO mode (set Room EQ to OFF for that mode)
2. Use "Audyssey Byp. L/R" to keep front correction while also potentially affecting surrounds
3. Use Manual EQ or no EQ at all for the 7CH STEREO mode

Since Audyssey EQ settings are stored per surround mode, option 1 works cleanly: leave Audyssey on for STEREO/DIRECT modes, turn it off for 5CH STEREO.

Source: AVR-2308CI manual p. 43, surround parameter table p. 61-62

## Speaker Configuration Effects

### Surround Speakers Set to "None"

If Surround Speaker = "None":
- Surround Back Speaker automatically becomes "None"
- 7CH STEREO is NOT available (all surround modes requiring surround speakers are blocked)
- Only STEREO, DIRECT, PURE DIRECT would work

This is not the user's scenario (the user has kitchen speakers on SL/SR, so surround = configured).

### Surround Speakers Set to "Small" vs "Large"

- **Small**: Bass below the crossover frequency (adjustable, per speaker pair) is redirected to the subwoofer. The surrounds still receive the full left/right signal above crossover.
- **Large**: Full-range signal to the surround speakers.

For kitchen speakers that may be small bookshelf types, "Small" is appropriate. The crossover frequency can be set independently per speaker group.

### Surround Back Speakers Set to "None" (Amp Assign = Zone 2)

As documented in [mode-details.md](./mode-details.md):
- 7CH STEREO becomes **5CH STEREO**
- FL, FR, C, SL, SR, SW still play
- SBL/SBR do not play (those amps are driving Zone 2)

## Speaker A/B Interaction

The AVR-888 / AVR-2308CI has SPEAKER A and SPEAKER B buttons on the front panel.

- When Amp Assign = **Front B**: the SB/AMP ASSIGN terminals drive a second pair of front speakers (Front B). Speaker A button = Front A, Speaker B button = Front B. Both can be active (A+B).
- When Amp Assign = **Zone 2** or **7.1ch**: the Speaker B button has no effect on surround processing.

**Key point for the user's scenario**: If Amp Assign = Zone 2 (outdoor speakers on Zone 2), the JBLs on Speaker B terminals are on the Front A posts (the user stated JBLs are on "Speaker B terminals" -- this needs clarification from the amp-assign subtopic about which physical terminals the JBLs are connected to).

The Speaker A/B selection does NOT change what 7CH/5CH STEREO does to the surround channels. It only affects which front speaker pair(s) are active. The surround L/R (kitchen) always play in 5CH STEREO regardless of which front speaker set is active.

**Impedance note from the manual**:
> "Use speakers with an impedance of 6 to 16 ohms. When using front A and B speakers simultaneously, use speakers with an impedance of 12 to 16 ohms."

Source: AVR-2308CI manual connection section; [ManualsLib AVR-888](https://www.manualslib.com/manual/38391/Denon-Avr-888.html)

## Mode Memory (Surround Mode Per Input)

The auto surround mode function stores the surround mode per input signal type:
1. Analog and PCM 2-channel signals
2. Dolby Digital and DTS 2-channel signals
3. Dolby Digital and DTS multi-channel signals
4. Multi-channel signals other than Dolby Digital and DTS

When the same input source plays the same signal type, the receiver recalls the last-used surround mode. This means: if you always play 2ch PCM via optical and set it to 5CH STEREO, it stays on 5CH STEREO. Switching to STEREO mode (kitchen off) would be remembered for the next session of that signal type -- unless the service switches it back via serial command.

Source: AVR-2308CI manual, Auto Surround Mode section
