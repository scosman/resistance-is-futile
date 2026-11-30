---
status: complete
---

# Serial driver

Control the Denon AVR-888 over serial (USB → 5V TTL serial into the CX901 header, UART1) instead of IR. Background: `../../../../PLAN.md` (the RS-232 mod), `../../../../docs/FINDINGS.md` (CX901 pins 3/4 = TX/RX strongly confirmed from the drawings, pin 5 = ground and pin 7 = 5V pretty sure), `../../../TEST_RESULTS.md` (IR live results). Research: [`research/denon-serial/`](research/denon-serial/).

## Why

Main goal is speed. IR is reliable enough, but changing volume takes ~20 s for large swings (~1 dB/s on main in Option 1). Serial has "set to X dB", for instant changes on both main and Zone 2.

## Phases

- **Validate research:** check we have everything we need to build the desired end project (protocol, library, container passthrough).
- **Coding:** write everything we need, including probes and tests, all at once, using mocks (a fake amp) as needed. Includes the integration into the core project: a setting to switch from the IR controller (USB IR transmitter) to the USB → serial one. Off to start: keep pointing at USB → IR until validated.
- **Live testing:** check assumptions, check it works. All commands and the plan are ready; it's a matter of chatting with Claude (running locally, SSH'd into the container) while I watch the amp and its display to see if power on, volume setting, etc. work. It starts with the hardware go/no-go (meter checks, listen, talk) when the cable arrives.
- **Switch over:** change settings to switch over to the new controller. The shipped default changes only after I approve, in a later phase.

## Decisions

- **Hardware:** a 5V FTDI USB-TTL cable (ordered) and a JST PH kit (ordered); 1 kΩ resistors in hand. Never connect the cable's VCC. The FTDI plugs into the Proxmox host `cellar` and is passed into container 120 the same way as the IR transceiver.
- **Full switch:** volume, power and inputs all over serial. The goal is to unplug IR if we can. IR stays in the code as the rollback.
- **No IR wake fallback** unless live testing shows `PW ON` doesn't wake the amp from standby.
- **Instant jumps,** not fast ramps.
- **Two-way sync:** changes made at the amp (knob, remote, power, input) are real signals: update our state to match, never fight them. The next AirPlay volume change sets an exact level again (which also recovers anything odd, like a reading above the curve's 100%).
- **Driver interface:** the IR-specific logic (presses, chunking, -40/-20 dB anchors, range tracking, standby repair, nightly reset) moves below a goal-level amp interface (set desired on/input/level per zone, state, resync, maintain). The IR side becomes `ButtonAmp`; the serial side is a simpler `SerialAmp`. The refactor is its own first phase, with no IR behaviour change.
- **Own thin protocol layer** over an async serial library, not the `denon-rs232` library (its timeouts and re-query waits fit HA polling, not instant volume).
- **The volume cap** stays in policy (the controller never asks above it); knob changes at the amp are out of scope.
- **Project name:** `serial_driver`.

## P2

- HA read-only sensors for the amp's real state (main and Zone 2 dB, power, input).
- Push knob changes back to the iPhone's volume slider (shairport-sync remote control), if AirPlay 2 allows it.
