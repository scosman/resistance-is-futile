# Serial control of modes

## Bottom Line

The Kitchen Speakers switch can work by toggling the surround mode between `MS7CH STEREO` (kitchen on) and `MSSTEREO` (kitchen off) over serial. Both commands are single sends and are confirmed in the AVR-888's v5.4.0 protocol. Channel levels are stored per surround mode, so the kitchen speakers (surround L/R) can have a persistent trim in 7CH STEREO without affecting STEREO mode's levels. The main risk is a brief (~0.5-1.5s) audio gap during the mode switch -- the DSP must reconfigure -- and the service must re-send the correct mode after any input change, because the amp recalls mode per input (Personal Memory Plus). There is no serial command for changing Amp Assign (menu only), no per-channel mute, and no way to set surround channel volume to true silence (CV minimum is -12dB). The mode switch is the only clean approach.

## Key Findings

- **`MS7CH STEREO<CR>` and `MSSTEREO<CR>` are the commands.** Both are in the AVR-888 v5.4.0 command table. Query with `MS?<CR>`. The event table also lists `MS5CH STEREO` (the amp may auto-select 5CH if surround back amps are assigned elsewhere). Source: [ManualOwl page 7](https://www.manualowl.com/m/Denon/AVR-888/Manual/170519?page=7).

- **Channel volume (CV) range is 38-62, with 50=0dB (plus or minus 12dB).** Commands: `CVSL **<CR>`, `CVSR **<CR>`, etc. CV for all channels fires as events after every surround mode change (rule B). CV levels are stored per surround mode: setting CVSL to 44 (-6dB) in 7CH STEREO does not affect STEREO's levels. Sources: [v5.4.0 p.5](https://www.manualowl.com/m/Denon/AVR-888/Manual/170519?page=5), [AVR-2803 manual](http://assets.denon.com/DocumentMaster/us/avr2803_ownersmanual.pdf).

- **Speaker A/B (`PSFRONT SPA/SPB/A+B`) is not in the v5.4.0 protocol** but was seen as a `PSFRONT A` event from a real AVR-2308 ([core#172692](https://github.com/home-assistant/core/issues/172692)). The command first appears in v6.5.0 (AVR-2310CI). The 888 may support it, but it's not needed for the Kitchen switch if kitchen speakers are on surround L/R.

- **Zone 2 commands (`Z2ON`, `Z2OFF`, `Z2<source>`, `Z2**`) are well-documented** in v5.4.0. Zone 2 is whole-dB volume only (10-98, 99=---). These continue to work for outdoor speakers in the proposed design.

- **Amp Assign cannot be changed over serial.** No `SSP`, `PS`, or other prefix exists for it in any Denon protocol document from any generation. It is a menu-only setting. The 888 ships with Amp Assign = Zone 2 by default.

- **Surround mode is stored per input ("Personal Memory Plus").** Confirmed for the AVR-888 (manual TOC) and all same-generation models. When the input changes, the amp recalls the last mode used on that input. The service must re-send the desired MS command after every input change. Source: [AVR-788 manual](https://downloads.denon.com/documentmaster/us/avr-788-om-e_108.pdf).

- **Channel levels are stored per surround mode.** Explicit in multiple manuals: "you can then activate the individual surround modes and adjust channel levels that will be remembered for each of those modes." This means the kitchen trim (-6dB on CVSL/CVSR) set in 7CH STEREO survives power cycles and does not leak into STEREO mode. Source: [AVR-2803 manual](http://assets.denon.com/DocumentMaster/us/avr2803_ownersmanual.pdf).

- **Mode settings survive standby ("Last function memory").** Confirmed across all Denon generations. After PWON, the amp returns to the last mode on the last input. Source: [AVR-S770H manual](https://www.denon.com/on/demandware.static/-/Library-Sites-denon_europe_shared/default/dwb1551b3b/downloads/AVR-S770H_owners-manual-en.pdf), and implied by Personal Memory Plus on the 888.

- **Mode change produces an event burst (rules B, G).** The old mode is sent first, then the new mode, then CV for all channels. The driver must treat the last MS line as current, and wait ~500ms for the burst to finish before sending the next command. Source: [v5.4.0 p.4](https://www.manualowl.com/m/Denon/AVR-888/Manual/170519?page=4).

- **Audio dropout during mode change is undocumented.** The protocol says nothing about it. Expected duration is roughly 0.5-1.5 seconds based on event timing and DSP reconfiguration. Relay clicks may occur. This needs bench testing.

- **No field reports of mode switching as a zone toggle.** The unconventional approach (7CH STEREO vs STEREO to simulate kitchen on/off) has no documented precedent. Standard multi-room uses Zone 2 or Front B.

## Details

- [commands-and-responses.md](./commands-and-responses.md) -- Full command and event tables for MS, CV, PSFRONT, Z2, and Amp Assign. Read when writing the serial command encoder for mode switching.
- [mode-storage-and-behavior.md](./mode-storage-and-behavior.md) -- Personal Memory Plus, Auto Surround Mode, mode-change event rules (B/C/D/E/F/G), Last Function Memory, and audio-gap analysis. Read when designing the Kitchen switch state machine.
- [kitchen-switch-proposal.md](./kitchen-switch-proposal.md) -- Four options (mode switch, CV minimum, hybrid, per-channel mute) evaluated. Mode switch is recommended. Includes safeguards, command sequences, and open questions for bench testing. Read when implementing the Kitchen switch.

## Open Questions / Gaps

- **Audio gap duration**: How long is the silence when switching between STEREO and 7CH STEREO? Is there a relay click? Bench test needed.
- **5CH vs 7CH interaction with Amp Assign**: If Amp Assign is Zone 2 (SB amps go to outdoor speakers), does `MS7CH STEREO` result in `MS5CH STEREO`? Or is the mode unavailable? (This belongs partly to the amp-assign subtopic.)
- **PSFRONT on the 888**: Does `PSFRONT SPA<CR>` work on the 888 firmware? The event was seen on a 2308 but the command is not documented for v5.4.0.
- **Input-change race**: If the service sends `SICD` and then `MS7CH STEREO`, does the user hear the amp's recalled mode (from Personal Memory Plus) briefly before the override takes effect?
- **Relay behavior during mode change**: Does the mode change cause the full-mute relay to click? Can setting Mute Level to -40dB help (it helps for explicit mute, but mode changes may use a different internal path)?
- **CV=00 for surround channels**: The v5.4.0 document says `00=OFF` only for subwoofer in DIRECT mode. Is `CVSL 00` accepted on the 888? Would it silence the surround channels? Unlikely but worth testing.

## Sources

- [AVR-888 serial protocol v5.4.0 (ManualOwl)](https://www.manualowl.com/m/Denon/AVR-888/Manual/170519?page=1) -- primary command/event reference
- [AVR-2308CI serial protocol v5.4.0 (Denon PDF)](https://downloads.denon.com/documentmaster/us/avr-2308ciserialprotocol_ver540.pdf) -- same document as 888
- [AVR-888 owner's manual (ManualsLib)](https://www.manualslib.com/manual/38391/Denon-Avr-888.html) -- Personal Memory Plus, Amp Assign defaults, surround modes
- [AVR-788 owner's manual (Denon PDF)](https://downloads.denon.com/documentmaster/us/avr-788-om-e_108.pdf) -- Personal Memory Plus and Auto Surround Mode details (same generation)
- [AVR-988 owner's manual (Denon PDF)](https://assets.denon.com/documentmaster/us/avr-988-om-e_101.pdf) -- Personal Memory Plus verbatim
- [AVR-2803 owner's manual (Denon PDF)](http://assets.denon.com/DocumentMaster/us/avr2803_ownersmanual.pdf) -- channel levels stored per surround mode
- [AVR-2808CI serial protocol v5.3.0](https://downloads.denon.com/documentmaster/us/avr-2808ciserialprotocol_ver530.pdf) -- neighboring protocol reference
- [AVR-5805CI serial protocol v4372-1](https://downloads.denon.com/documentmaster/us/avr-5805ci_5805up_serialprotocol_v4372-1.pdf) -- 5CH/7CH STEREO event note
- [AVR-2310CI protocol v6.5.0](http://assets.denon.com/DocumentMaster/DE/413_AVR2310CI_2310_890_AVC2310_PROTOCOL_V650.pdf) -- first PSFRONT documentation
- [alsak0de Marantz/Denon telnet protocol](https://github.com/alsak0de/marantz-denon-mqtt/blob/main/docs/telnet/MARANTZ_DENON_TELNET_PROTOCOL.md) -- timing recommendations, modern command reference
- [AI4AV Denon command spec](https://ai4av.net/devices/denon/denon_unknown_series_serial) -- PSFRONT SPA/SPB/A+B commands
- [home-assistant/core#172692](https://github.com/home-assistant/core/issues/172692) -- PSFRONT A field observation on AVR-2308
- Existing repo research: `stereo_v2/software/specs/projects/serial_driver/research/denon-serial/`
- [AVR-S770H owner's manual (Denon PDF)](https://www.denon.com/on/demandware.static/-/Library-Sites-denon_europe_shared/default/dwb1551b3b/downloads/AVR-S770H_owners-manual-en.pdf) -- Last function memory
- [YouTube Denon AVR-2113 review](https://www.youtube.com/watch?v=Pq-FINk5-s0) -- relay click on full mute
- [AVS Forum Denon 2011/2012 FAQ](https://www.avsforum.com/threads/denon-2011-and-2012-avr-faq-setup-and-troubleshooting-guide.1550945) -- Quick Select and Personal Memory Plus interaction, Front B for multi-room
