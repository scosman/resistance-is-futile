# Backlog: IR proof of concept

Open items found during the build, to review with the user in the Backlog phase.

- [ ] EsphomeTransport send timeout is a fixed `timeout_s`, not timeout plus the chunk's air time (`src/stereo/ir/transport.py`, the `execute_service` call). With `non_blocking: false` the ESP32 replies only after the whole chunk plays; if L2 tuning raises `press_gap_ms` or `chunk_presses` (e.g. 1000 ms gap × 4 presses ≈ 4.8 s), sends become false `IrSendUnknown` and the amp re-anchors repeatedly. Fix: timeout = `timeout_s + sum(abs(t) for t in timings) / 1e6`, or a config rule tying `timeout_s` to chunk air time. Departs from the literal spec, so decide with the user.
- [ ] Accepted licence exception: `zeroconf` (LGPL-2.1-or-later) comes in transitively via the architecture-mandated `aioesphomeapi`. Used unmodified in a private, undistributed home service. Confirm with the user.
