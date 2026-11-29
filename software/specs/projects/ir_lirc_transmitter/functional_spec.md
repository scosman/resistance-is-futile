---
status: complete
---

# Functional Spec: IR LIRC transmitter

## Scope

A standalone Python package (working name `irtx`) that sends raw IR through Linux LIRC devices, with a backend-neutral transmitter interface, a fake backend, a CLI, and host/container setup for the MCE transceiver. Later integrated into the `ir_poc` system as its `lirc` backend.

## Hardware

- Philips eHome MCE transceiver OVU4003/00, USB ID `0471:0815`, kernel driver `mceusb` (supports transmit). Two emitter jacks (3.5 mm, modulated LED drive). Its receiver is not used.
- Output path A: 3.5 mm mono cable from an emitter jack into the Denon's REMOTE CONTROL IN.
- Output path B (fallback): the existing 3.5 mm IR emitter LED stuck over the Denon's front IR window.
- Host: Proxmox (kernel 6.17.2-1-pve). Runs in the `stereo` LXC alongside the rest of the system.

## Transmitter interface (backend-neutral contract)

- **Input**: an `IrSequence` = list of `IrFrame`s plus repeat count and gap (ms). An `IrFrame` = carrier frequency in Hz (0 = unmodulated) + duty cycle (optional) + alternating pulse/space durations in microseconds (starting with a pulse).
- **Capabilities** each backend declares: max timings per single send, supported carrier range, unmodulated support, duty-cycle support, number of emitters / emitter selection, whether a send blocks until finished.
- **Operations**: `send(sequence)` (blocking until the IR has been emitted, or raising), `capabilities()`, `health()` (device present, permissions, driver features) for `doctor`.
- **Shared layer** above backends: flattens repeats and gaps into timings, splits into chunks within the backend's limits at frame boundaries (never mid-frame), and passes them to the backend. Backends stay tiny.
- **Backends**:
  - `lirc`: writes to `/dev/lircN` directly (ioctl for carrier, duty cycle, transmitter mask; write of pulse/space values). No `lircd` daemon. Configurable device path (prefer a stable udev symlink) and emitter mask (jack 1, jack 2, both).
  - `fake`: records every sequence sent and can decode/print it; used in tests and the cloud VM.
  - `esphome`: not built here (it belongs to the main plan); the interface must fit it so the main plan's ESP32 backend can implement the same contract.
- Backend chosen by config (`ir.transmitter: lirc | esphome | fake`) or CLI flag.

## CLI

- `irtx doctor`: device present, driver `mceusb` loaded, LIRC features (send mode, carrier/duty/mask support), permissions, configured emitter.
- `irtx send --raw "<timings>" [--carrier 38000 | --carrier 0] [--repeat N --gap MS] [--emitter 1|2|both]`.
- `irtx send-code <name> [--repeat N --gap MS]`: sends a named code from a code file. Codes come from the main plan's verified Denon codes (already tested with ESPHome), copied in as raw timings; no capture/learning in this project.
- `irtx timing-test --gap <ms> --up <code> --down <code> [--pattern up|down|reverse]`: from a user-set start point, sends all-up, all-down, or reversing (3 up, 1 down, repeated) at that gap, as one hardware-timed sequence where possible; prints the expected end point for the user to compare with the amp's display. Same patterns as the main plan's timing test so results are comparable across backends.

## Host and container setup (repo scripts + docs)

- Host: ensure `mceusb` loads at boot; udev rule giving a stable name (e.g. `/dev/lirc-mce`).
- LXC: pass the LIRC character device into the unprivileged container (cgroup device allow + bind mount), same pattern as the USB DACs. Scripted in the repo's Proxmox container script.
- Container: `v4l-utils` (`ir-ctl`) installed for manual debugging; the package itself doesn't depend on it.

## Testing

- Unit tests with no hardware: interface contract, chunking/flattening, code-file format, CLI parsing, `lirc` backend against a fake device layer (ioctl/write calls recorded).
- Optional on Linux hosts that allow it: kernel `rc-loopback` module (virtual LIRC device that loops transmit back to receive) for an end-to-end send/receive test.
- Manual, on real hardware (in-container): `doctor`; send verified volume up/down codes; path A (REMOTE CONTROL IN, modulated, then `--carrier 0`); path B (emitter LED); timing test to find the fastest reliable gap.

## Integration (later phase, after the main build reaches it)

- Implement the main plan's transmitter interface with this package (or adopt this package's interface there if equivalent), register `lirc` as a selectable backend, add its checks to `stereo doctor`, wire `--transmitter lirc` into the main CLI tools.
- Swapping ESP32 ↔ MCE is a one-line config change plus restart.

## Out of scope

Denon code table and encoder (main plan), amp driver/policy (main plan), ESPHome firmware (main plan), wired Pico transmitter.
