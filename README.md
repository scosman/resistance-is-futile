# denon_hack

Making an old Denon AVR-888 (plus an outdoor vintage amp) a great AirPlay 2 / Siri / Home Assistant system.

## Current direction

**IR proof of concept** — spec: [`software/specs/projects/ir_poc/`](software/specs/projects/ir_poc/) (active spec project).
shairport-sync AirPlay receivers on the Proxmox host, USB DACs, and a Python service that drives the Denon over IR (thin ESP32 transmitter) and the outdoor amp via a Home Assistant smart plug. No case opening.

## Parked for later

- **RS-232 mod** (tap CX901 on the main CPU board for exact serial control): [`PLAN.md`](PLAN.md), evidence in [`docs/FINDINGS.md`](docs/FINDINGS.md). Upgrade path if IR's UX isn't good enough.
- **RS-232-based validation spec**: [`software/specs/projects/validation/`](software/specs/projects/validation/) (superseded by `ir_poc`).

## Layout

| Path | What |
| --- | --- |
| `software/` | Code + spec-driven specs (`software/specs/projects/`) |
| `docs/research/` | Web research notes (IR volume, UX of the stack, prior art, dock port, buy-instead alternatives) |
| `docs/images/` | Annotated service-manual drawings and photos |
| `docs/reference/` | AVR-2308CI/AVR-888 service manual |
| `PLAN.md` | RS-232 mod plan (parked) |
