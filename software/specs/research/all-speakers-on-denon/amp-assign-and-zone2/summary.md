# Amp Assign and Zone 2 — Denon AVR-888

## Bottom Line

The proposed layout (JBLs on Front B, kitchen on Surround L/R, outdoor on Zone 2 powered output) works without conflicts. Speaker A/B terminals share the same Front L/R amplifier channels (wired in parallel) and are independent of the Amp Assign setting. Zone 2 uses the Surround Back amp channels (Amp Assign = ZONE2, the factory default on the AVR-2308CI). This means 6 of 7 amp channels are in use, the main zone is limited to 5.1 (no surround back — fine for stereo music), and Zone 2 operates independently with its own source, volume, and on/off control. The vintage amp can be dropped.

## Key Findings

- **Amp Assign has four modes**: ZONE2 (default), 7.1ch, FrontA Bi-Amp, FrontB Bi-Amp. All four control what the Surround Back amp channels do. Only one mode can be active. — [AVR-2308CI Owner's Manual, pages 30/57-58](https://www.manualslib.com/manual/38366/Denon-Avr-2308ci.html?page=57)

- **Speaker A and B share the same Front L/R amp channels** (parallel wired). They are NOT driven by separate amplifiers. The front panel SPEAKERS button selects A, B, or A+B. This means Front B and Zone 2 do not conflict — they use different amp channels. — [AVR-2308CI Owner's Manual page 29](https://www.manualslib.com/manual/38366/Denon-Avr-2308ci.html?page=29), [AVS Forum](https://www.avsforum.com/threads/speaker-impedance.1231683/)

- **A+B simultaneous use requires 12–16 ohm speakers** per pair (parallel halves the impedance; 6 ohm minimum for the amp). With only one set selected (A or B, not both), the standard 6–16 ohm range applies. — [AVR-2308CI Owner's Manual](https://www.manualslib.com/manual/38366/Denon-Avr-2308ci.html)

- **Zone 2 is analog only**: "Digital audio signals input from the COAXIAL or OPTICAL connectors cannot be played in multi-zone." Zone 2 can play a different source from the main zone simultaneously. — [AVR-2308CI Owner's Manual page 60](https://www.manualslib.com/manual/38366/Denon-Avr-2308ci.html?page=60)

- **Zone 2 volume range**: -70 dB to +18 dB, with configurable Volume Limit (OFF / -20 / -10 / 0 dB), Power On Level, and Mute Level. Zone 2 has its own L/R channel level trims (-12 to +12 dB). — [AVR-2308CI Owner's Manual page 33](https://www.manualslib.com/manual/38366/Denon-Avr-2308ci.html?page=33)

- **Zone 2 volume requires Amp Assign = ZONE2**: Manual states "The ZONE2 volume can be adjusted only when 'ZONE2' is selected at Amp Assign." This matters for the service's serial-command volume control. — [AVR-2308 Owner's Manual page 62](https://www.manualslib.com/manual/38436/Denon-Avr-2308.html?page=62)

- **Zone 2 pre-out RCA jacks exist** on the rear panel and work with an external amplifier even when Amp Assign is set to 7.1ch. This is the fallback if the vintage amp is kept. — [AVR-2308 Owner's Manual page 61](https://www.manualslib.com/manual/38436/Denon-Avr-2308.html?page=61)

- **Power**: 100 W x 7 channels at 8 ohm (rated, not all-channels-driven). 135 W at 6 ohm (1 kHz). Speaker impedance minimum 6 ohm. Protection circuit shuts off speakers and flashes red on overcurrent, short, or overheating. — [AVR-2308CI Specifications page 73](https://www.manualslib.com/manual/38366/Denon-Avr-2308ci.html?page=73)

- **6 speakers simultaneously is safe** at normal listening levels with 6+ ohm speakers and adequate ventilation. The receiver was designed for 7.1 operation. For long outdoor wire runs (50+ ft), use 12 AWG cable. — [Denon Support](https://support-eu.denon.com/app/answers/detail/a_id/20453/~/recommended-gauge-for-speaker-wire)

## Details

- [amp-assign-options.md](./amp-assign-options.md) — Full breakdown of all four Amp Assign modes, the four manual "Settings" (wiring scenarios), and the Speaker A/B architecture. Read this to understand why Front B and Zone 2 coexist.
- [zone2-details.md](./zone2-details.md) — Zone 2 powered vs. pre-out, analog-only restriction, volume/level/mute settings, and the volume-control restriction tied to Amp Assign. Read this for Zone 2 operational details.
- [power-and-impedance.md](./power-and-impedance.md) — Rated and measured power output, impedance limits, protection circuit behavior, known failure points, and wire gauge for outdoor runs. Read this for safety assessment.
- [feasible-layouts.md](./feasible-layouts.md) — All feasible and infeasible speaker-layout combinations, with rationale. Read this for a decision matrix of wiring options.

## Open Questions / Gaps

- **Zone 2 pre-out volume when Amp Assign is not ZONE2**: The manual says Zone 2 volume "can be adjusted only when ZONE2 is selected." I could not confirm whether the Zone 2 pre-out outputs a fixed-level signal or no signal at all when Amp Assign is not ZONE2. This matters only if the vintage amp is kept (Alternative Layout B).
- **Service manual amplifier topology**: The service manual PDF in the repo could not be rendered (missing poppler-utils). The amplifier uses discrete transistors on a 1U-3854F Power Amp board (not STK hybrid modules), with a known thermal weakness on the front-left channel. I could not verify the exact circuit that routes SB amps to Zone 2 terminals.
- **All-channels-driven power**: The 100 W rating is per channel, likely 2-channel driven. Real all-channels-driven power is lower. I could not find an official ACD specification. Audioholics measured ~130 W at 8 ohm with 2 channels driven, so 6-channel operation will be meaningfully below 100 W each. At typical listening levels this does not matter.

## Sources

- [Denon AVR-2308CI Owner's Manual (PDF)](https://assets.denon.com/documentmaster/us/avr-2308ci-om-e_109.pdf) — Primary source for all Amp Assign, Zone 2, Speaker A/B, and specification details.
- [Denon AVR-888 Owner's Manual (PDF)](https://www.denon.com/on/demandware.static/-/Library-Sites-denon_europe_shared/default/dw58fe1c03/downloads/archived/avr-888-owners-manual-global.pdf) — Same platform as AVR-2308CI.
- [Denon AVR-2308 Owner's Manual (PDF)](https://www.denon.com/on/demandware.static/-/Library-Sites-denon_northamerica_shared/default/dw3f76b8b1/downloads/archived/avr-2308-owners-manual-global.pdf) — European variant; same hardware, different Setting numbering.
- [ManualsLib AVR-2308CI](https://www.manualslib.com/manual/38366/Denon-Avr-2308ci.html) — Searchable HTML version of the owner's manual.
- [ManualsLib AVR-2308](https://www.manualslib.com/manual/38436/Denon-Avr-2308.html) — European variant HTML manual.
- [ManualsLib AVR-2308CI Specifications page 73](https://www.manualslib.com/manual/38366/Denon-Avr-2308ci.html?page=73) — Power and impedance specifications.
- [Denon Support — Wire Gauge](https://support-eu.denon.com/app/answers/detail/a_id/20453/~/recommended-gauge-for-speaker-wire) — Official wire gauge recommendations.
- [AVS Forum — Speaker Impedance](https://www.avsforum.com/threads/speaker-impedance.1231683/) — Forum discussion confirming A/B parallel wiring.
- [AVS Forum — AVR-2308CI/888 Owners Thread](https://www.avsforum.com/threads/the-official-denon-avr-2308ci-avr-888-owners-thread.944567/) — User reports and configuration experiences (could not fetch directly due to redirect).
