# Project overview

Making an old Denon AVR-888 a great AirPlay 2 / Siri / Home Assistant system. For the story, see [`README.md`](README.md). This copy is not maintained and is hardcoded to one home.

## Current direction

shairport-sync AirPlay receivers in a Proxmox container, a USB DAC, and a Python service (`software/`) that drives the Denon.

- **Serial driver (live since 2026-12-05):** the amp's UART at CX901, through an FTDI USB-TTL cable, with the SET_OPTION strap (R118) bridged so the 888 runs its serial port. Exact volume, power and input, and real state reads. Hardware: [`PLAN.md`](PLAN.md), evidence in [`docs/FINDINGS.md`](docs/FINDINGS.md); spec: [`software/specs/projects/serial_driver/`](software/specs/projects/serial_driver/).
- **IR: legacy, no longer maintained** (spec: [`software/specs/projects/ir_poc/`](software/specs/projects/ir_poc/)): the first working version, through an MCE USB IR transceiver. The code is still there (`amp.driver = "ir"`), but it is not maintained or tested against the current setup (no surround mode, so no Kitchen switch); the transceiver is unplugged. Don't build on it.
- **All speakers on the Denon (deployed 2026-12-07):** the Denon powers all three speaker pairs; the outdoor vintage amp, its smart plug and the second USB DAC are removed. The kitchen is on the surround channels (the Kitchen Speakers switch selects main's surround mode, 7CH STEREO / STEREO), the outdoor speakers on Zone 2 with their own AirPlay receiver "Outdoor Speakers" (X-Fi analog → CD) and an HA "Outdoor volume" slider; indoor audio goes optical (X-Fi → DVD). Spec: [`software/specs/projects/all_speakers_denon/`](software/specs/projects/all_speakers_denon/); default config `software/config/all_denon.toml`.

## Superseded

- **RS-232-based validation spec**: [`software/specs/projects/validation/`](software/specs/projects/validation/) (superseded by `ir_poc`).

## Layout

| Path | What |
| --- | --- |
| `AGENTS.md` | Stop notice for agents: this shared copy is not the live repo |
| `AGENTS.original.md` | The original agent guide: boundaries, how to reach the live container, deploy, talk to the amp, test |
| `software/` | Code + spec-driven specs (`software/specs/projects/`) |
| `ha/` | Home Assistant automations for the stereo (the live copies are in HA): `record_player_plug.yaml` |
| `volume_buttons/` | Physical up / down remotes: HA blueprint and how to add a remote |
| `docs/research/` | Web research notes (IR volume, UX of the stack, prior art, dock port, buy-instead alternatives) |
| `docs/images/` | Annotated service-manual drawings and photos |
| `PLAN.md` | RS-232 (serial) mod plan: done, cable wired permanently |

Manuals (not in the repo): [AVR-2308CI/AVR-888 service manual](https://www.manualslib.com/manual/947822/Denon-Avr-2308ci.html), [AVR-888 owner's manual](https://www.denon.com/on/demandware.static/-/Library-Sites-denon_apac_shared/default/dwcf23f0ee/downloads/archived/avr-888-owners-manual-global.pdf).
