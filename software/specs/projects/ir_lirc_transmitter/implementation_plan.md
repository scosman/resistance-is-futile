---
status: complete
---

# Implementation Plan: IR LIRC transmitter

## Phases

- [x] Phase 1 (parallel with the main build, standalone): `irtx` package: model, Transmitter protocol, shaping, fake backend, LIRC backend over a fake-able device layer, code files, CLI (doctor, send, send-code, timing-test), host/LXC setup files, unit + contract tests (optional rc-loopback test). No hardware needed.
- Phases 2 (manual mceusb and path A/B checks) and 4 (timing tests on both backends, choose): moved into the `ir_poc` live stage (L1–L3 in [its plan](../ir_poc/implementation_plan.md)), tracked only there.
- [x] Phase 3 (integration): done as `ir_poc` Phase 9. `stereo`'s `LircTransport` adapts `LircTransmitter` to its `IrTransport`, `ir.transport = "lirc"` selects it, `stereo doctor` runs the LIRC health checks, and the `stereo ir` tools take `--transport lirc`.
