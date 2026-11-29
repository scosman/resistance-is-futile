---
status: complete
---

# Implementation Plan: IR LIRC transmitter

## Phases

- [ ] Phase 1 (parallel with the main build, standalone): `irtx` package: model, Transmitter protocol, shaping, fake backend, LIRC backend over a fake-able device layer, code files, CLI (doctor, send, send-code, timing-test), host/LXC setup files, unit + contract tests (optional rc-loopback test). No hardware needed.
- [ ] Phase 2 (manual, on the Proxmox host/container): `irtx doctor`; find mceusb max buffer/space limits and record them in Capabilities; send the verified Denon codes (volume up/down, power, Zone 2) via path A (REMOTE CONTROL IN, modulated, then `--carrier 0`) and path B (emitter LED); record which works.
- [ ] Phase 3 (integration, waits for the main plan's build-out): implement/adapt the main plan's transmitter interface with `irtx`, add `lirc` as a config-selectable backend, add its checks to `stereo doctor`, `--transmitter lirc` in the main CLI tools.
- [ ] Phase 4 (main plan test/tune): run the main plan's timing tests on both backends, compare speed and reliability, choose. LIRC is the first choice if it works.
