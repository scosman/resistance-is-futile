---
status: complete
---

# Architecture: IR LIRC transmitter

## Package layout (standalone, uv, Python 3.14+)

```
irtx/
  model.py        IrFrame, IrSequence, Capabilities, Health (frozen dataclasses)
  transmitter.py  Transmitter Protocol: capabilities(), health(), send(seq)
  shaping.py      flatten(seq) -> list of chunks; chunk at frame boundaries within caps
  backends/
    lirc.py       LircTransmitter (uses LircDevice)
    lirc_device.py  thin wrapper: open, ioctl (GET_FEATURES, SET_SEND_CARRIER,
                    SET_SEND_DUTY_CYCLE, SET_TRANSMITTER_MASK, SET_SEND_MODE), write
    fake.py       FakeTransmitter (records sequences; decode/pretty-print)
  codes.py        code file load/save (TOML or JSON: name -> carrier + timings)
  cli.py          irtx doctor | send | send-code | timing-test
  config.py       ir.transmitter, ir.lirc.device, ir.lirc.emitters, defaults
tests/
deploy/
  host/  udev rule, modules-load conf, notes
  lxc/   device passthrough snippet for the container script
```

## Key decisions

- **No lircd**: write straight to the LIRC device. LIRC raw TX format: array of uint32 durations (µs), odd count, starting and ending with a pulse; carrier/duty set via ioctl before the write. ioctl numbers from `linux/lirc.h`; wrap with `fcntl.ioctl` + `struct`.
- **Gaps inside one write**: repeats and inter-press gaps become long spaces inside one buffer so the hardware times them; the shared layer splits only if a buffer exceeds the backend's max (discover the mceusb limit in phase 1 and set it in Capabilities; mceusb may also cap long spaces, so split at gaps longer than the limit and sleep in software for those).
- **Blocking send**: LIRC write returns after transmission; the backend reports the elapsed time so tests can compare expected vs actual duration.
- **Capabilities-driven shaping** keeps backends tiny and lets the ESP32 backend (main plan) reuse `shaping.py`.
- **Stable device**: udev symlink `/dev/lirc-mce` matched on `ATTRS{idVendor}=="0471", ATTRS{idProduct}=="0815"`; config defaults to it, falls back to the first `/dev/lirc*` with send support.
- **Emitter selection**: transmitter mask (bit per jack); default both.
- **Code files** live in the repo (e.g. `codes/denon_avr888.toml`), holding the main plan's verified Denon codes as raw timings, so standalone testing needs no encoder.

## Testing

- `lirc_device` is the only module touching the kernel; tests inject a fake device recording ioctls and writes.
- Contract tests run against every backend (fake, lirc-with-fake-device; esphome later in the main plan).
- `rc-loopback` end-to-end test marked optional/skipped when the module isn't available.

## Integration shape (for the later phase)

The main plan keeps its own code table/encoder producing frames; it depends on the `Transmitter` protocol only. If its interface differs, add a small adapter in the main repo rather than changing either side.
