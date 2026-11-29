---
status: complete
---

# IR proof of concept

Build out a proof of concept using IR control of the Denon instead of the RS-232 mod. The UX might be good enough, and I never have to open up the amp. It eliminates most unknowns either way: the DAC works, the AirPlay receiver software on Proxmox works, etc. Background: ../../../../PLAN.md, ../../../../docs/FINDINGS.md, ../../../../docs/research/ (especially ir_volume.md, ux_stack.md). The earlier `validation` project (RS-232 based) is superseded by this one for now.

## Setup and design decisions

**Outdoor speakers**: separate vintage amp (how it runs today).
- New: a separate AirPlay target called "Outdoor Speakers".
- On/off based on whether audio is playing on that target, by calling a Home Assistant smart plug on/off.
- Volume: digital volume in the AirPlay receiver into line out, vintage amp knob fixed (same trick as today's Belkin hack).

**Inside**: 2 sets of speakers running off the Denon AVR-888.
- Set 1: JBL L82s on the main zone.
- Set 2: Dali Oberons on Zone 2 (probably powered by the Denon via amp assign; to confirm).
- Zone 2 cannot play digital (optical/coax) sources (AVR-888 manual), so Zone 2 needs an analog feed.
- AirPlay target(s): TBD, one or two. I want to be able to try both and choose.
  - Option 1: one "Stereo" target shared by both zones. Its volume controls both, with a fixed difference between them. P2 (later phase): a separate Zone 2 volume control in Home Assistant (not the official AirPlay one, but we own the software, so we can add a slider).
  - Option 2: "Kitchen Speakers" and "Front Room" targets, each one's volume mapped to its zone.
  - Either way, both in a Home room called "Stereo" so "play on stereo" works for both (manual setup). A "Stereo" receiver in a "Stereo" room already works today with a Belkin Soundform.
- Open question: do the IR volume presets (0 / -20 / -40 dB) work on the AVR-888, including Zone 2?

**DAC**: Sound Blaster X-Fi HD USB, which has optical out and line out. Research (search is enough) whether it plays both at the same time, or exposes them separately so we can control them. Not a blocker: I have many DACs, and a separate analog DAC is the fallback.

**IR**: keep the existing ESP32 IR blaster (ESPHome, taped to the front of the Denon) as is for now. Make the ESP32 thin: reflash it once with firmware that has no codes, just a generic action (roughly `transmit_raw(timings, carrier_hz, repeat, gap_ms)`) that plays whatever pulse/space timings it's given, repeated with a gap. The ESP32 does the timing, so WiFi jitter doesn't matter. All code knowledge (Denon code table, encoding to timings, building sequences like "3 up, 1 down") lives in the Python software. Long sequences get chunked to stay within ESPHome message/transmit buffer limits. A future wired USB transmitter (e.g. Pico) takes the same input, so only the transport changes. Missed codes aren't a big worry, but wired is simply better. If we go wired, it should be sent from the same container, not over WiFi: probably USB (if I need to start soldering anyway). Linux can't produce IR timing directly from USB, so "USB" means a small USB microcontroller (e.g. Raspberry Pi Pico) wired to REMOTE CONTROL IN, or an off-the-shelf LIRC USB IR transmitter. Leave it open.

**Record player** (added 2026-11-29): a record player is also hooked up to the Denon. IR input switching already works, but there has never been volume control for it.
- Home Assistant switch: "turn record player on" turns the receiver on and changes input; software volume control still works. "Turn record player off" sets the input back and turns the amp off (unless AirPlay is playing).
- Shutdown repair also sets the input back to AirPlay. AirPlay is used 99.9% of the time, so fast AirPlay startup is the goal.
- Volume in record player mode: a new "Record Volume" slider. It drives the same main zone control and shares its state, but works when AirPlay isn't playing.

## Install and maintenance (goal)

- Everything lives in the repo: config and all software.
- The Proxmox container gets little custom config: more like `git pull && uv run stereo`, and one command in services.
- An agent can try new things and restart easily. All state needed to spin up a new container lives in the repo, not only in the container.
- First install is easy.
- Development flow: the first build happens in a cloud VM (the container doesn't exist yet), so the first run should build everything in one go, ready for me to create the container. A later phase does in-container testing, where I start an agent inside the container (or SSH in).

## Technical ideas

- Custom software, not Home Assistant YAML. Python, managed with uv, Python 3.14+. Reasons: ESPHome's official client library (aioesphomeapi) is Python, and the AirPlay test sender (pyatv) is Python.
- Flexible: a few well-designed components I can combine in different ways and use to try more ideas over time, not one big hard-coded system.
- Swappable amp driver: IR now, RS-232 later, behind the same interface.
- "Fix stereo volume" command in Home Assistant: sets the amp to the preset (0 / -20 / -40) lower than or equal to the current level, so volume never jumps up, then steps back to the tracked level and aligns the tracked state.
- On shutdown it "repairs volume": when not playing, set to one of the presets, do the right number of up/down clicks to get back to the last volume, then turn off. This prevents long-term drift, so the manual "fix stereo volume" is probably never needed, while keeping my last volume working.
- IR signal timing test app: a CLI like `--test-volume-ir 150` that sends a series of tight commands with a 150 ms gap. Test both single direction (all up, all down) and reversing direction (3 up, 1 down, repeated). Check: set a known starting point, play a known pattern at speed, and visually check that the real end point (shown on the amp's display) matches the expected end point.

## Non-concerns

- Knob / remote changes: the amp is in a server room; no one touches it.
- iPhone slider can't be corrected from the receiver side (AirPlay is one-way): accepted.
