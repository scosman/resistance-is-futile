# Research: All Speakers on the Denon AVR-888

## Bottom Line

The proposed layout works. The AVR-888 can power all three speaker pairs (JBLs, kitchen, outdoor) with the vintage amp removed. JBLs stay on Front L/R (A or B terminals -- electrically identical), kitchen speakers go on Surround L/R, and outdoor speakers go on the Surround Back terminals reassigned to Zone 2 (Amp Assign = ZONE2, the factory default). The main zone runs 5.1, which is fine for stereo music. The Kitchen Speakers switch works by toggling between 5CH STEREO (kitchen on) and STEREO (kitchen off) over serial, with per-mode channel trims giving the kitchen a persistent volume offset. Zone 2 runs the outdoor speakers independently with its own source, volume, and on/off. The X-Fi HD can feed both paths at the same time: optical to the Denon's main zone, analog to Zone 2. A short bench test at the amp (listed below) is needed before writing a spec. The chosen design is recorded in `stereo_v2/software/BACKLOG.md` ("All speakers on the Denon").

## Answers to the Four Questions

**1. Can SB amps be assigned to Zone 2 and still use 5CH/7CH STEREO in the main zone?**
Yes. With Amp Assign = ZONE2, the surround back speakers are set to "None" automatically. The 7CH STEREO mode downgrades to **5CH STEREO** (FL, FR, C, SL, SR, SW). It stays available and selectable. The serial command `MS7CH STEREO` still works -- the amp accepts it and responds with `MS5CH STEREO`. ([7ch-stereo](./7ch-stereo-and-levels/summary.md), [amp-assign](./amp-assign-and-zone2/summary.md), [serial](./serial-control-of-modes/summary.md))

**2. Can the kitchen speakers get a volume trim?**
Yes. Channel levels (CV) are stored per surround mode, range +/-12 dB in 0.5 dB steps. Set CVSL and CVSR lower (e.g. -6 dB) in 5CH STEREO; this trim survives standby and does not affect STEREO mode's levels. The trim is set once and remembered by the amp. Audyssey room EQ also applies per mode -- disable it in 5CH STEREO, since the surround corrections were calibrated for the main room, not the kitchen. ([7ch-stereo](./7ch-stereo-and-levels/summary.md), [serial](./serial-control-of-modes/summary.md))

**3. Can the Kitchen Speakers switch keep working?**
Yes, by switching the surround mode instead of toggling Zone 2:
- Kitchen ON: send `MS7CH STEREO` (amp responds `MS5CH STEREO`)
- Kitchen OFF: send `MSSTEREO`

The main risk is a brief audio gap (~0.5-1.5 s, unmeasured) while the DSP reconfigures -- both the kitchen and the main speakers experience this. The service must also re-send the correct mode after any input change, because the amp recalls mode per input (Personal Memory Plus). The alternative (setting CV surround to minimum) does not work: -12 dB is not silence. ([serial](./serial-control-of-modes/summary.md))

**4. Other options or problems?**
- **Front A vs Front B for JBLs**: Electrically identical (parallel-wired, same amp channels). If nothing else is connected to Front A, using A is simpler (default selection). ([amp-assign](./amp-assign-and-zone2/summary.md))
- **Center speaker with no physical center**: If set to "None", the mono L+R sum phantom-mixes into FL/FR. No signal is lost; the stereo image widens slightly. Not a problem. ([7ch-stereo](./7ch-stereo-and-levels/summary.md))
- **X-Fi HD analog path is 48 kHz only**: shairport-sync must resample AirPlay's 44.1 kHz to 48 kHz for the Zone 2 / outdoor output. The optical path supports 44.1 kHz natively. ([audio-path](./audio-path-xfi-and-dac/summary.md))
- **Optical is 16-bit only on the X-Fi HD** (per the ALSA wiki; unverified on the real unit). This does not matter for AirPlay content (AAC 256 kbps or 16-bit ALAC). ([audio-path](./audio-path-xfi-and-dac/summary.md))
- **Latency between indoor and outdoor**: ~5-10 ms difference (optical DSP path vs analog bypass). Below the ~20-30 ms audibility threshold. shairport-sync can compensate with `audio_backend_latency_offset_in_seconds` if needed. ([audio-path](./audio-path-xfi-and-dac/summary.md))
- **Power and impedance**: 6 speakers on a 7-channel amp is within spec at normal listening levels with 6+ ohm speakers. Use 12 AWG for long outdoor runs. ([amp-assign](./amp-assign-and-zone2/summary.md))
- **Zone 2 pre-out fallback**: If the layout changes later, the Zone 2 pre-out RCA jacks can still feed the vintage amp regardless of Amp Assign setting. ([amp-assign](./amp-assign-and-zone2/summary.md))

## Key Findings

- **The layout has no conflicts** -- Front A/B, Surround L/R, and Zone 2 (via SB amps) all use separate amp channel groups. 6 of 7 amp channels are in use. ([amp-assign](./amp-assign-and-zone2/summary.md))
- **5CH STEREO sends L to all left speakers and R to all right speakers**, with no artificial delay or reverb. Speaker distance compensation still applies. ([7ch-stereo](./7ch-stereo-and-levels/summary.md))
- **Per-mode channel trims are the volume mechanism for the kitchen.** The service sets CVSL/CVSR once; the amp stores them per surround mode. Switching between 5CH STEREO and STEREO automatically switches between the two trim sets. ([7ch-stereo](./7ch-stereo-and-levels/summary.md), [serial](./serial-control-of-modes/summary.md))
- **Amp Assign cannot be changed over serial** -- it is a menu-only setting, but only needs to be set once. The default is already ZONE2. ([serial](./serial-control-of-modes/summary.md))
- **X-Fi HD dual output works**: optical and analog are independent ALSA PCM devices. Two shairport-sync instances, no ALSA plugin needed. ([audio-path](./audio-path-xfi-and-dac/summary.md))
- **Optical to the Denon is the right choice** for the main zone: avoids the ADC round-trip needed for DSP modes, provides galvanic isolation, and the DAC quality difference (AK4396 vs DSD1608) is academic for AirPlay content. ([audio-path](./audio-path-xfi-and-dac/summary.md))

## Implications for the Spec

The service changes are:
1. **Kitchen Speakers switch** becomes a surround-mode toggle (`MS7CH STEREO` / `MSSTEREO`) instead of `Z2ON`/`Z2OFF`. The service must handle `MS5CH STEREO` as "kitchen on" and re-send the mode after input changes.
2. **Outdoor Speakers** gets a new shairport-sync instance on the X-Fi HD analog output, and new Zone 2 serial control (`Z2ON`/`Z2OFF`, `Z2CD`, `Z2**` volume).
3. **Kitchen trim** is a one-time CV setup (CVSL/CVSR in 5CH STEREO), stored by the amp.
4. **Audyssey** should be disabled in 5CH STEREO mode (kitchen speakers are in a different room from the calibration).
5. **Wiring changes at the amp**: kitchen speakers move from Zone 2 terminals to Surround L/R terminals; outdoor speakers connect to the Surround Back / Zone 2 terminals.
6. **shairport-sync indoor instance** switches from analog (`DEV=0`) to optical (`DEV=1`). The analog output rate must be set to 48 kHz for the outdoor instance.

## Conflicts and Uncertainty

**5CH vs 7CH naming:** The serial-control agent proposes sending `MS7CH STEREO` for "kitchen on." The 7ch-stereo agent confirms the mode runs as 5CH STEREO when SB amps are on Zone 2. These are consistent: `MS7CH STEREO` is the *command* (the only one available -- there is no `MS5CH STEREO` command), and `MS5CH STEREO` is the *event/response*. The AVR-5805CI protocol confirms: "5CH STEREO / 7CH STEREO -- Both are received as '5CH/7CH/9CH STEREO', the surround mode which changed return as EVENT." The service must send `MS7CH STEREO` and accept `MS5CH STEREO` in the response. This needs bench verification but the protocol documentation is clear.

**Audio gap on mode switch:** Every agent flags this, none has measured it. Expected 0.5-1.5 seconds. This is the main UX risk of the Kitchen switch. If it proves too long, there is no clean alternative -- CV minimum (-12 dB) is not silence, and per-channel mute does not exist. The gap happens on both main speakers and kitchen speakers.

**PSFRONT over serial:** The `PSFRONT SPA/SPB/A+B` command is not in the v5.4.0 protocol but was observed as an event from a real AVR-2308. This does not block the design (the Kitchen switch uses mode toggling, not Speaker A/B toggling), but it matters if the service needs to programmatically select Speaker A vs B. **Closed (user, 2026-12-06):** Speaker A/B and Amp Assign are set once at the amp, so the service needs no serial command for either. The v5.4.0 PDF has neither (checked).

## Gaps

| Gap | What would close it | Priority |
|---|---|---|
| Audio gap duration on mode switch | Bench test: send `MS7CH STEREO`, then `MSSTEREO`, measure silence | High -- affects UX of the Kitchen switch |
| `MS7CH STEREO` command accepted when SB=Zone2 | Bench test: send `MS7CH STEREO` with Amp Assign=ZONE2, observe event (`MS5CH STEREO` expected) | High -- confirms the core mechanism |
| Relay click on mode change | Bench test: listen for a physical click during the mode switch | Medium |
| DSP latency on the AVR-888 (optical path) | Bench test per method in [latency-and-sync.md](./audio-path-xfi-and-dac/latency-and-sync.md) | Low -- estimated 5-10 ms, below audibility |
| X-Fi HD S/PDIF actual bit depth | Check `cat /proc/asound/HD/stream1` on the real unit | Low -- 16-bit is fine for AirPlay |
| ~~`PSFRONT SPA` on the 888 firmware~~ | Closed: Speaker A/B is set once at the amp | -- |
| X-Fi HD DEV=2 purpose | Check `aplay -l` on the real unit | Low |

## Bench Tests (Grouped for One Trip to the Amp)

Stop the service first (`systemctl stop stereo`). All commands run as the `stereo` user.

**Mode switching (the core Kitchen mechanism):**
1. Confirm Amp Assign is ZONE2 (check OSD, or query `MS7CH STEREO` and see if `MS5CH STEREO` comes back).
2. Send `MS7CH STEREO` -- record the response events. Expect `MS5CH STEREO`.
3. Send `MSSTEREO` -- record the response events. Time the audio gap (play music, use a stopwatch or count).
4. Send `MS7CH STEREO` again -- time the audio gap in the other direction.
5. Listen for relay clicks during steps 3 and 4.
6. Send `CV?` in each mode -- confirm surround L/R trims are independent.

**X-Fi HD (at the container, not the amp):**
7. Check `cat /proc/asound/HD/stream1` for S/PDIF format descriptors.
8. Check `aplay -l` for DEV=2 identity.

Restart the service when done (`systemctl start stereo`).

## Subtopics

- [7ch-stereo-and-levels](./7ch-stereo-and-levels/summary.md) -- 5CH/7CH STEREO signal routing, per-mode channel trims, Audyssey interaction, Speaker A/B independence. Headline: 5CH STEREO works with Zone 2 assigned; trims are stored per mode.
- [amp-assign-and-zone2](./amp-assign-and-zone2/summary.md) -- Amp Assign options, Speaker A/B architecture, Zone 2 powered output, power/impedance. Headline: proposed layout has no conflicts; 6 of 7 channels in use.
- [serial-control-of-modes](./serial-control-of-modes/summary.md) -- Serial commands for mode switching, CV levels, Zone 2, PSFRONT; event rules; Kitchen switch proposal. Headline: mode toggle is the right approach; audio gap is the main unknown.
- [audio-path-xfi-and-dac](./audio-path-xfi-and-dac/summary.md) -- X-Fi HD dual output, DAC comparison, latency and sync between indoor/outdoor. Headline: dual output works; optical to Denon is correct; latency difference is inaudible.
