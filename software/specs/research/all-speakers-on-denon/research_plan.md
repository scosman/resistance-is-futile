# Research Plan: All speakers on the Denon AVR-888 (drop the outdoor vintage amp)

## Goal

Find out if the Denon AVR-888 (7 x 100 W amp channels) can power all three speaker pairs (JBLs, kitchen, outdoor), so the outdoor vintage amp, its smart plug and its separate DAC are not necessary. This feeds a decision (and a possible future spec in stereo_v2) on speaker wiring, amp settings, audio paths and the software changes (Kitchen Speakers switch, a new "Outdoor Speakers" AirPlay receiver).

## Context (for all subtopic agents)

The system today (see `stereo_v2/README.md`, `stereo_v2/software/README.md`, `stereo_v2/software/BACKLOG.md`, `stereo_v2/software/config/*.toml`):

- Amp: Denon AVR-888 (same platform as the AVR-2308CI; [service manual](https://www.manualslib.com/manual/947822/Denon-Avr-2308ci.html)). The service controls it over its serial port (Denon RS-232 protocol). Earlier research on the protocol: `stereo_v2/software/specs/projects/serial_driver/research/denon-serial/`.
- JBLs: main zone, front L/R, on the **Speaker B** terminals (user statement).
- Kitchen speakers: on Zone 2 today. A "Kitchen Speakers" switch (HA / HomeKit) turns Zone 2 on/off in each AirPlay or record-player session; Zone 2 follows main at a fixed offset (`zone2_offset_db`).
- Outdoor speakers: a separate vintage amp on a smart plug, with a planned second USB DAC and its own shairport-sync receiver. This is pending.
- Audio source: shairport-sync in a Proxmox LXC, out of a Creative Sound Blaster X-Fi HD USB card. Today the analog out goes to the Denon's CD input. Config `option2.toml` already has the idea of optical (`hw:CARD=HD,DEV=1`) to the main zone and analog (`DEV=0`) to Zone 2. Zone 2 cannot play digital (optical/coax) sources. Record player is on Phono.

The user's proposed design (one option; other options are welcome):

- JBLs stay on front L/R, Speaker B.
- Kitchen speakers move to the **surround** L/R outputs, fed by **7CH STEREO** mode.
- Outdoor speakers go on **Zone 2** (amp assign).
- X-Fi **optical** out to the Denon for indoor audio (Denon DAC, expected to be better).
- X-Fi **analog** out stays on CD, used by Zone 2 (outdoor). A new shairport-sync receiver "Outdoor Speakers"; when it plays, the service turns Zone 2 on/off.

User questions to answer:

1. Can surround back (or whichever amps) be assigned to Zone 2 and still use 5CH/7CH STEREO in the main zone for the kitchen (surround L/R)?
2. Can the kitchen speakers (surround L/R) get a trim so they play quieter than the JBLs?
3. Can the "Kitchen Speakers" switch keep working, for example by switching the surround mode between 7CH STEREO and STEREO?
4. Other options or problems the user has not thought of.

## Run

- Model: inherit (Opus 5.5, the current session model)

## Subtopics

- [x] 7ch-stereo-and-levels — 7CH STEREO mode on the AVR-888: which outputs play, channel level trims, interaction with Speaker A/B and amp assign
- [x] amp-assign-and-zone2 — Amp Assign options, Zone 2 powered output, Speaker B wiring, power and impedance with all pairs driven
- [x] serial-control-of-modes — RS-232 commands and behaviour to switch modes, levels and zones from the service (the Kitchen switch)
- [x] audio-path-xfi-and-dac — X-Fi HD optical + analog as two independent outputs on Linux, Denon DAC vs X-Fi DAC, sync between indoor and outdoor

## Focus Details

### 7ch-stereo-and-levels

Find the AVR-888 (and AVR-2308CI / sibling 2007-2008 Denon models, e.g. AVR-1908/2808/3808) owner's manual and read the surround-mode sections. Answer: what does 7CH STEREO (and is there a 5CH STEREO on this model?) send to each output (FL/FR, C, SL/SR, SBL/SBR, SW)? What does it do when SB amps are assigned to Zone 2 or Front B (does it fall back to 5 channels, or is the mode unavailable)? Is it available for a 2-channel PCM input on optical and on analog? Can the user set a per-channel level (surround L/R lower than front) that applies in 7CH STEREO — are channel levels global, per surround mode, or per input? Does Audyssey / Dynamic EQ / speaker config (surround "None" / "Small" / "Large") affect it? Does Speaker A/B selection change what 7CH STEREO does (e.g. Front B in use)? Do surround channels get delay applied? Use the manual first, then forums (AVS Forum, Audioholics, Reddit) for real user reports of 7CH STEREO used for multi-room. Not in scope: Amp Assign and Zone 2 power (amp-assign-and-zone2), serial command syntax (serial-control-of-modes).

### amp-assign-and-zone2

From the AVR-888 owner's manual and the service manual in the repo: what Amp Assign options exist (Zone 2, Front B, Bi-amp, Normal / surround back)? Which physical amp channels drive Speaker B terminals on this model — are Front B and Zone 2 both on the SB amps, so they conflict? Which combinations of JBLs on Front B, kitchen on surround L/R, and outdoor on Zone 2 powered output are possible at the same time? If the user's layout is impossible, list the layouts that work (e.g. JBLs move to Front A, kitchen on surround, outdoor on Zone 2 via SB amps; or Zone 2 pre-out to the existing vintage amp). Zone 2: input restrictions (analog only, confirmed), can it play a different source from main at the same time, its volume range and fixed/variable level, its own channel level. Power: rated output with all channels driven, impedance minimums (6 Ω?), heat and protection risk with 6 speakers, long speaker runs outdoors. Not in scope: 7CH STEREO mode details (7ch-stereo-and-levels), serial commands (serial-control-of-modes), the X-Fi / DAC path (audio-path-xfi-and-dac).

### serial-control-of-modes

Read the existing serial research in the repo first (`stereo_v2/software/specs/projects/serial_driver/research/denon-serial/`), then the Denon RS-232 / IP protocol documents for the 2007-2008 models (AVR-2308CI / 3808 era). Answer: commands and responses for surround mode (`MS7CH STEREO`, `MSSTEREO`, `MSDIRECT`, query `MS?`), channel levels (`CV` set/query, ranges), Speaker A/B (`PSFRONT SPA/SPB/A+B` or similar), Zone 2 on/off, source, volume (`Z2...`), and whether Amp Assign can be set over serial (`SSP`/`PS` setup commands?). Behaviour: is the surround mode stored per input (so a mode change on one input does not affect another)? Is the mode remembered after standby? Does a mode change mute or cause an audio dropout, and for how long? Are channel levels stored per surround mode? Field reports of using a mode switch as a "zone on/off" toggle. Propose how the Kitchen Speakers switch could map to commands (e.g. 7CH STEREO = on, STEREO = off; or CV surround level to minimum). Not in scope: what 7CH STEREO sends where (7ch-stereo-and-levels), amp assign hardware limits (amp-assign-and-zone2).

### audio-path-xfi-and-dac

Read the existing repo research first (`stereo_v2/software/specs/projects/ir_poc/research/architecture-unknowns/proxmox-lxc-usb-audio/xfi-hd-linux.md` and `shairport-sync-integration/`). Answer: can the Sound Blaster X-Fi HD (USB) play two independent streams at the same time on Linux / ALSA, one on optical (S/PDIF) and one on analog — or are they the same mix / mirrored, or one at a time? Sample rates on the optical out (44.1 kHz pass through?). Two shairport-sync instances on the two outputs of one card. If the X-Fi cannot do it, what is a cheap alternative (second USB DAC, USB to optical adapter)? Quality: the AVR-888's DAC (chip, specs) vs the X-Fi HD's DAC for the main zone — is optical to the Denon really better? Sync: if "Stereo" (optical, main) and "Outdoor Speakers" (analog, Zone 2) are in one AirPlay 2 group, is there a latency difference between the Denon's digital input path (DSP for 7CH STEREO) and the analog Zone 2 path that is audible between kitchen/indoor and outdoor? Can shairport-sync offset compensate? Not in scope: Denon modes, amp assign, serial commands.
