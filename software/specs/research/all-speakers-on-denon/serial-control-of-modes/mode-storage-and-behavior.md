# Surround mode storage, recall, and mode-change behavior

Research date: 2026-12-06. Sources are Denon owner's manuals and the serial protocol document, with forum corroboration where noted.

## 1. Mode is stored per input ("Personal Memory Plus")

Every Denon AVR from at least the AVR-3300 (c. 2000) through modern models stores the surround mode per input source. The feature is called **Personal Memory Plus**.

### AVR-888 manual confirms it

The AVR-888 owner's manual ([ManualsLib TOC](https://www.manualslib.com/manual/38391/Denon-Avr-888.html)) lists "Personal Memory Plus Function" in the table of contents. The feature is described in the same-generation AVR-788 manual ([Denon PDF, p.50](https://downloads.denon.com/documentmaster/us/avr-788-om-e_108.pdf)):

> "Personal Memory Plus Function: This function sets the settings (input mode, surround mode, etc.) last selected for the individual input sources. When you switch to an input source, the settings are automatically set to the ones that were set the last time that input source was used."

> "The surround parameters, tone control, room EQ settings and the volumes of the different speakers are stored for the individual surround modes."

The same text appears verbatim in the AVR-988 manual ([Denon PDF, p.50](https://assets.denon.com/documentmaster/us/avr-988-om-e_101.pdf)).

### What is stored per input

From the manuals:
- Input mode (analog/digital/auto)
- Surround mode
- HDMI output mode (models with HDMI)
- MultEQ / Dynamic EQ / Dynamic Volume settings (models with Audyssey)
- Audio delay

### What is stored per surround mode

From the manuals:
- Surround parameters (room size, dimension, center width, etc.)
- Tone control settings
- Channel level (CV) balances

The AVR-2803 manual ([Denon PDF, p.49](http://assets.denon.com/DocumentMaster/us/avr2803_ownersmanual.pdf)) states explicitly:

> "After you have completed the SYSTEM SETUP CHANNEL LEVEL adjustments, you can then activate the individual surround modes and adjust channel levels that will be remembered for each of those modes."

And lists the modes that have independent channel levels:

> "DIRECT, STEREO, DOLBY/DTS SURROUND, 5/7 CH STEREO, MONO MOVIE, ROCK ARENA, JAZZ CLUB, VIDEO GAME, MATRIX and VIRTUAL."

**This is critical for the Kitchen switch design:** if you set CVSL/CVSR to -12dB in 7CH STEREO mode, that trim is stored only for 7CH STEREO mode, not for STEREO mode. The two modes have independent channel-level memories.

## 2. Auto Surround Mode (per signal type within an input)

The AVR-888 also has an "Auto Surround Mode" setting (found in `Manual Setup > Audio Setup > Auto Surround Mode`). From the AVR-788 manual:

> "The auto surround mode function lets you store in the memory the surround mode last used for playing the four types of input signals listed below."
> 1. Analog and PCM 2-channel signals
> 2. Dolby Digital and DTS 2-channel signals
> 3. Dolby Digital and DTS multi-channel signals
> 4. Multi-channel signals other than Dolby Digital and DTS (PCM, DSD, etc.)

When ON (default), the receiver changes surround mode if the signal type changes (e.g. from PCM stereo to Dolby Digital 5.1). When OFF, the surround mode stays fixed regardless of signal type changes.

**Implication for the Kitchen switch:** If the AirPlay source always sends PCM 2-channel (which shairport-sync does), and the record player is analog, both are signal type 1. The Auto Surround Mode would recall the same mode for both. If the user sets 7CH STEREO for the CD input (AirPlay), that mode would also be recalled when switching to Phono if the last mode on Phono was 7CH STEREO. But if Phono was last on STEREO, it would recall STEREO.

**The service must re-send the desired MS command after any input change**, not rely on the amp's memory, because the amp's stored mode may differ from what the Kitchen switch state requires.

## 3. Protocol rules on mode change events

From the serial protocol v5.4.0 "Others" section (p.4):

**Rule B:** "Since CHANNEL VOLUME changes simultaneously when the SURROUND MODE changes, the value of the channel volume of all channels returns as EVENT."

**Rule C:** "CHANNEL VOLUME returns the data of ALL channels by the present SURROUND MODE also including an intact channel. In this case, the data of an intact channel is set to '50'."

**Rule D:** "Since SURROUND MODE changes simultaneously when the INPUT source changes, the SURROUND MODE (and also the value of the channel volume of all channels, It described in B) returns as EVENT."

**Rule E:** "When SURROUND MODE is the same in between INPUT source change before and after, EVENT of SURROUND MODE and CHANNEL VOLUME does NOT return."

**Rule F:** "Although EVENT of SURROUND MODE returns when the present SURROUND MODE is set up again, CHANNEL VOLUME does NOT return."

**Rule G:** "When SURROUND MODE is changed, before returning SURROUND MODE after change as EVENT, the present SURROUND MODE is returned."

### What this means in practice for switching 7CH STEREO to STEREO

Sending `MSSTEREO<CR>` while in 7CH STEREO mode produces:
1. `MS7CH STEREO` (the old mode, per rule G)
2. `MSSTEREO` (the new mode)
3. `CVFL **`, `CVFR **`, `CVC **`, `CVSW **`, `CVSL **`, `CVSR **`, `CVSBL **`, `CVSBR **` (all channels, per rule B; channels not active in STEREO report as `50`)

The driver must treat the **last** `MS` line as the current mode (rule G: old mode comes first).

### Sending the same mode again (rule F)

If you send `MS7CH STEREO` while already in 7CH STEREO, the amp returns `MS7CH STEREO` but does NOT return CV events. This means the command is essentially a no-op in terms of DSP reconfiguration. The CV values remain unchanged.

## 4. Mode remembered after standby ("Last Function Memory")

Modern Denon manuals say explicitly:

> "Last function memory: This function stores the settings which were made before going into the standby mode."

Source: AVR-S770H manual ([Denon PDF](https://www.denon.com/on/demandware.static/-/Library-Sites-denon_europe_shared/default/dwb1551b3b/downloads/AVR-S770H_owners-manual-en.pdf)), AVR-S570BT manual, AVR-X7200W manual. The same behavior has been standard across Denon receivers for decades. The AVR-888's "Personal Memory Plus" and "Power On Level" settings both rely on stored state surviving standby.

**Confirmed:** Mode settings survive standby. After PWON, the amp recalls the last mode for the last input. The service must still query MS? and confirm, because the user could change settings at the amp.

## 5. Audio gap during a mode change

### Not documented in the protocol

The protocol says nothing about audio interruption during a mode change. The only timing mentioned is:
- Rule K: 4 seconds after PWON before next command
- 200ms for query responses

### What to expect (inferred)

A surround mode change requires the DSP to reconfigure. This involves:
1. Stopping the current audio processing pipeline
2. Reconfiguring the DSP (different matrix, different channel routing)
3. Restarting audio output

The alsak0de telnet document recommends "Allow ~150 ms per command for the receiver to apply each change" and a "trailing 500-700 ms collect window" for a full setup sequence. For a single mode change, the gap is likely shorter.

**Relay considerations:** Denon receivers use physical relays for muting. A mode change that enables or disables speaker outputs (such as going from STEREO which uses only front L/R to 7CH STEREO which uses all speakers) may cause relay clicks as the amp mutes/unmutes outputs. The Denon AVR-2113 review confirms:

> "when the mute is set to full mute and you hit the mute button you're going to hear a really loud click from the receiver this is a relay internally" ([YouTube review](https://www.youtube.com/watch?v=Pq-FINk5-s0))

The recommendation to set Mute Level to -40dB avoids the relay click for mute. For mode changes, the relay behavior depends on whether the amp mutes internally during the DSP reconfiguration. **This needs bench testing.**

### Practical estimate

Based on the event sequence (old MS, new MS, then all CV events at ~50ms each for 8 channels = ~400ms of events), plus DSP reconfiguration, expect a gap of roughly **0.5-1.5 seconds** between sending the MS command and the new mode being fully active with audio. This is an educated guess based on:
- 150ms per command (alsak0de)
- Event burst of 10+ lines at the documented max spacing
- DSP reconfigure time (unknown, likely a few hundred ms)

**Bench test needed** to measure the actual audio gap.

## 6. No field reports of using mode switch as zone on/off

I searched for forum reports of people using 7CH STEREO / STEREO switching to simulate turning kitchen or second-room speakers on and off. No specific report found. The standard multi-room approach on Denon receivers is:
- **Zone 2** (Amp Assign = Zone2, surround back amps power a second zone)
- **Front B** (Amp Assign = Front B, front B terminals power a second set of speakers with the same source/volume as main)

Using mode switching (7CH STEREO vs STEREO) as a "zone toggle" for surround-output speakers appears to be an unconventional approach. This is not evidence it won't work -- it is evidence that nobody has documented doing it.

## Sources

- [AVR-888 owner's manual (ManualsLib)](https://www.manualslib.com/manual/38391/Denon-Avr-888.html): Personal Memory Plus, Auto Surround Mode, table of contents
- [AVR-788 owner's manual (Denon PDF)](https://downloads.denon.com/documentmaster/us/avr-788-om-e_108.pdf): Personal Memory Plus, Auto Surround Mode verbatim
- [AVR-988 owner's manual (Denon PDF)](https://assets.denon.com/documentmaster/us/avr-988-om-e_101.pdf): Personal Memory Plus verbatim
- [AVR-2803 owner's manual (Denon PDF)](http://assets.denon.com/DocumentMaster/us/avr2803_ownersmanual.pdf): channel levels per surround mode
- [AVR-3803 owner's manual (Denon PDF)](https://assets.denon.com/documentmaster/us/avr3803_ownersmanual.pdf): channel levels per surround mode
- [AVR-S770H owner's manual (Denon PDF)](https://www.denon.com/on/demandware.static/-/Library-Sites-denon_europe_shared/default/dwb1551b3b/downloads/AVR-S770H_owners-manual-en.pdf): "Last function memory", "Surround Parameter settings stored per sound mode"
- [AVR-888 serial protocol v5.4.0](https://www.manualowl.com/m/Denon/AVR-888/Manual/170519?page=4): rules B, C, D, E, F, G
- [alsak0de telnet protocol doc](https://github.com/alsak0de/marantz-denon-mqtt/blob/main/docs/telnet/MARANTZ_DENON_TELNET_PROTOCOL.md): timing recommendations
- [YouTube Denon AVR-2113 review](https://www.youtube.com/watch?v=Pq-FINk5-s0): relay click on full mute
