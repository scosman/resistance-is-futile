---
status: complete
---

# IR LIRC transmitter (MCE USB)

Replace (or offer an alternative to) the ESP32/ESPHome IR blaster with a USB IR transceiver plugged straight into the Proxmox host: a Philips eHome MCE transceiver (OVU4003/00, USB 0471:0815, Linux `mceusb` driver, `/dev/lircN`). No ESPHome, no WiFi: faster and more reliable. Signal goes to the Denon either through a 3.5 mm cable into REMOTE CONTROL IN, or through my existing 3.5 mm IR emitter ("broadcaster") LED stuck on the front IR window. REMOTE CONTROL IN compatibility is not a blocker, since the emitter LED works either way.

Design goal: swapping between the ESP32 and this is easy and the rest of the system stays static. One transmitter interface, interchangeable backends (`lirc`, `esphome`, `fake`) chosen by config. Everything above it (code table, encoder, sequencing, amp driver, policy, CLI tools) hands over the same thing: IR frames (carrier + pulse/space timings).

## Context and plan

- The main IR proof-of-concept plan (`ir_poc`) is being built in parallel on another branch/repo (up to its phase 7). I can't see its code from here, so this project is standalone and gets integrated later.
- Phases:
  1. Build the standalone IR transmitter component (in parallel with the main build).
  2. Integrate it into the bigger plan as a new phase (planned here, but waits for that build-out).
  3. Continue with the main plan's test/tune stages, including choosing ESP32 vs this. This is the first choice if it works.
- Python, uv, Python 3.14+ (same as the main plan). This spec will be copied into another repo.
