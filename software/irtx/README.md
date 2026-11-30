# irtx

Send raw IR through a Linux LIRC device (the MCE USB transceiver, `mceusb`) without `lircd`,
behind a backend-neutral `Transmitter` interface shared with the main stereo plan's ESPHome
backend. Specs: `../specs/projects/ir_lirc_transmitter/`.

## Layout

- `irtx.model`: `IrFrame` (carrier Hz, pulse/space µs, optional duty), `IrSequence` (frames ×
  repeat, gap ms between every two frames), `Capabilities`, `Health`, `SendResult`.
- `irtx.transmitter`: the `Transmitter` protocol: `capabilities()`, `health()`, `send(seq)`.
- `irtx.shaping`: flattens repeats and gaps into timing buffers and splits them at frame
  boundaries within a backend's capabilities; gaps between buffers are timed in software.
- `irtx.backends`: `lirc` (`/dev/lircN` via ioctl + write, the only kernel-facing code is
  `lirc_device.py`) and `fake` (records sends; used in tests and the cloud VM).
- `irtx.codes` + `src/irtx/codes/denon_avr888.toml`: named raw codes (converted from the
  ESPHome-verified Pronto codes).
- `irtx.config`: TOML `[ir]` / `[ir.lirc]`, path from `--config` or `$IRTX_CONFIG`.
- `deploy/`: host (mceusb, udev), LXC passthrough and container setup; see `deploy/README.md`.

## CLI

```sh
uv run irtx doctor
uv run irtx send --raw "9000 4500 560" [--carrier 38000 | --carrier 0] [--repeat N --gap MS]
uv run irtx send-code volume_up [--repeat N --gap MS]
uv run irtx timing-test --gap 150 --pattern reverse --count 5 --start -40
```

Common flags: `--transmitter lirc|fake|esphome`, `--device PATH`, `--emitter 1|2|both`,
`--codes FILE`, `--config FILE`.

## Config

```toml
[ir]
transmitter = "lirc"            # lirc | esphome | fake
# codes = "my_codes.toml"       # default: bundled Denon codes

[ir.lirc]
# device = "/dev/lirc-mce"      # default: /dev/lirc-mce, else first /dev/lircN that can send
emitters = "both"               # 1 | 2 | both
max_timings = 1023              # kernel limit per write (odd)
max_send_duration_us = 500000   # kernel limit per write; 0 = no limit
# max_space_us = 0              # split at longer gaps and time them in software; 0 = no limit
```

## Checks

```sh
uv run ruff format --check . && uv run ruff check . && uv run mypy && uv run pytest
```

`tests/test_loopback.py` runs a real send/receive against the kernel's `rc-loopback` device
(`sudo modprobe rc-loopback`) and is skipped when none is accessible.
