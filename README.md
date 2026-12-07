# denon_hack

Making an old Denon AVR-888 (plus an outdoor vintage amp) a great AirPlay 2 / Siri / Home Assistant system.

## Current direction

shairport-sync AirPlay receivers in a Proxmox container, USB DACs, and a Python service (`software/`) that drives the Denon and the outdoor amp (via a smart plug in Homebridge).

- **Serial driver (live since 2026-12-05):** the amp's UART at CX901, through an FTDI USB-TTL cable, with the SET_OPTION strap (R118) bridged so the 888 runs its serial port. Exact volume, power and input, and real state reads. Hardware: [`PLAN.md`](PLAN.md), evidence in [`docs/FINDINGS.md`](docs/FINDINGS.md); spec: [`software/specs/projects/serial_driver/`](software/specs/projects/serial_driver/).
- **IR** (spec: [`software/specs/projects/ir_poc/`](software/specs/projects/ir_poc/)): the first working version, through an MCE USB IR transceiver. Kept in the code as the rollback (`amp.driver = "ir"`).
- **All speakers on the Denon (coded on the branch `all-speakers-denon`, live test next):** the Denon powers all three speaker pairs; the outdoor vintage amp, its smart plug and the planned second USB DAC go. The kitchen moves to the surround channels (the Kitchen Speakers switch selects main's surround mode, 7CH STEREO / STEREO), the outdoor speakers to Zone 2 with their own AirPlay receiver "Outdoor Speakers" (X-Fi analog → CD) and an HA "Outdoor volume" slider; indoor audio goes optical (X-Fi → DVD). Spec: [`software/specs/projects/all_speakers_denon/`](software/specs/projects/all_speakers_denon/); config `software/config/all_denon.toml`.

## Superseded

- **RS-232-based validation spec**: [`software/specs/projects/validation/`](software/specs/projects/validation/) (superseded by `ir_poc`).

## Layout

| Path | What |
| --- | --- |
| `AGENTS.md` | For agents: boundaries, how to reach the live container, deploy, talk to the amp, test |
| `software/` | Code + spec-driven specs (`software/specs/projects/`) |
| `ha/` | Home Assistant automations for the stereo (the live copies are in HA): `record_player_plug.yaml` |
| `volume_buttons/` | Physical up / down remotes: HA blueprint and how to add a remote |
| `docs/research/` | Web research notes (IR volume, UX of the stack, prior art, dock port, buy-instead alternatives) |
| `docs/images/` | Annotated service-manual drawings and photos |
| `docs/reference/` | AVR-2308CI/AVR-888 service manual |
| `PLAN.md` | RS-232 (serial) mod plan: done, cable wired permanently |
