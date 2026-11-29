---
status: complete
---

> **PARKED (2026-11-29):** superseded by `../ir_poc/` (IR-based proof of concept). Kept for the RS-232 path later. Do not implement unless the user asks.

# Validation: Denon AVR-888 AirPlay control stack

Verify the software plan before buying any hardware for the RS-232 mod. Is this really going to work from the software side? Getting a working serial connection, only to not have it work, would suck.

This folder becomes the repo for the real software; the validation work is its seed. Background and hardware findings: ../PLAN.md and ../docs/FINDINGS.md.

## UX goals (what "great" means)

From the original ask:

- Best quality audio I can get. Ideally lossless streams from Apple Music.
- "Hey Siri, play X on the stereo" works (used twice a day).
- Control it from my iPhone via AirPlay in the Apple Music app.
- iPhone volume up/down (and Siri/Apple volume controls) change the amp's real volume.
- Auto on/off: the amp runs 24/7 at significant wattage today. When music plays it turns on; when it stops it goes to standby.

Added:

- "Siri, set volume to 80" or "Siri, turn it up" just works. No guessing the current level: exact, absolute volume.
- The plan is solid: reboots (Proxmox, shairport-sync, Home Assistant, the amp, USB re-plug) recover without manual fixes.
- Zone 2 (my outdoor stereo) can be switched on and off. P2: setting Zone 2 volume.

## Validations to perform

1. AirPlay works and streaming quality is good, split in two:
   - Early (web research): shairport-sync AirPlay 2 capabilities, Home app/Siri support, what format Apple Music sends, and audio output on the MacBook Pro running Debian (optical S/PDIF vs built-in analog DAC).
   - Late (manual): it shows in the Home app, Siri "play X on the stereo" works, Music app control works.
2. Start and stop signals are reliable, and can drive amp power on/off. Turn off after a delay: standby only once music has been paused/stopped for 5+ minutes.
3. Exact volume levels work end to end ("set volume to 80", "turn it up"), with no level guessing, and recover after reboots.
4. The needed commands exist over the UART protocol: power (standby on/off), exact volume at good granularity, Zone 2 on/off, and P2 Zone 2 volume.
5. Volume safety: a cap and a volume curve (phone 0-100 mapped onto a fixed Denon dB range, never above the cap, including "set volume to 100").
6. Zone 2 audio path (research): can the AVR-888's Zone 2 play an optical source? Likely not. Fallbacks: a USB DAC with both optical and analog outputs (analog into an input Zone 2 can select), or chaining a line/rec out into that input.
7. Volume ownership in AirPlay 2 (research): does the receiver keep its own volume, or does the sending device push its stored volume at session start? Design the mapping to match.
8. A fake Denon receiver speaking the protocol on a virtual serial port, so everything on the Denon side is testable without hardware.

## Hardware context

- Proxmox host "cellar": MacBookPro14,3 (15-inch 2017), kernel 6.17.2-1-pve. No built-in optical out.
- Audio output, plan A: a USB DAC with optical (S/PDIF) out, class-compliant; I have a few on hand.
- Plan B: built-in headphone jack. Codec is Cirrus Logic CS8409 (detected); Apple models historically need the out-of-tree `snd_hda_macbookpro` driver for sound.
- Plan C: HDMI audio from the Radeon GPU via a USB-C-to-HDMI adapter into a Denon HDMI input.

## Priorities and non-goals

- P2: shairport-sync holding playback until the amp is ready (losing the first few seconds is acceptable today).
- P2/P3, manual, last phase: confirm the format the Denon actually receives.
- Later (not a blocker): "Patio" as its own AirPlay speaker for Zone 2.
- P3, not in this proof of concept: a status view in Home Assistant.
- Not a concern: amp knob/remote changes (the amp lives in a closet), input conflicts (dedicated music amp).

## Approach

- Do as much as possible agentically: web research validations (docs, source code, issue trackers) and automated tests against the fake Denon.
- Manual validation steps (anything needing the iPhone, Siri, the Home app or real hardware) go in the last phase and must not block the earlier phases.
