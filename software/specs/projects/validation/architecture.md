---
status: complete
---

> **PARKED (2026-11-29):** superseded by `../ir_poc/` (IR-based proof of concept). Kept for the RS-232 path later. Do not implement unless the user asks.

# Architecture: Validation (proof of concept)

## Production shape being validated

```
iPhone / Siri ──AirPlay 2──► shairport-sync (LXC on Proxmox) ──USB DAC optical──► Denon main zone
                                   │ MQTT: active start/end, volume
                                   ▼
                             Mosquitto broker
                                   ▼
                     Home Assistant automations + scripts
                                   │ media_player / select / switch services
                                   ▼
                     HA Denon RS-232 integration (model AVR-2308CI)
                                   │ serial 9600 8N1
                                   ▼
                     USB-TTL 5V ──► CX901 ──► AVR-888
```

Home Assistant owns the serial port and all policy (power timing, volume curve, cap). shairport-sync is a pure receiver that reports events over MQTT with `ignore_volume_control = "yes"` (bit-perfect output, volume reported only).

## Test harness (replaces the hardware)

```
pyatv (scripted AirPlay sender) ──► shairport-sync container ──MQTT──► Mosquitto ──► Home Assistant container
                                                                                         │
                                                                     Denon RS-232 integration
                                                                                         │ /dev/pts/N (or TCP via serial proxy)
                                                                                         ▼
                                                                                   fake_denon
```

- Everything runs in Docker Compose on a Linux host (dev box or the Proxmox host). shairport-sync uses its official AirPlay 2 image with the `dummy` or `pipe` audio backend, so no sound hardware is needed.
- pyatv streams a short audio file and sets volume over AirPlay. If pyatv cannot drive the AirPlay 2 build, fall back to a classic-AirPlay shairport-sync build for the harness (same MQTT events) and note it in RESULTS.md.
- fake_denon exposes a pty; the HA container gets it as a device (bind the pty, or bridge with `socat` to a TCP port and use HA's serial-over-network / ESPHome serial proxy path if a pty can't cross the container boundary). Choose the simplest that works and document it.
- Tests drive the sender and read fake_denon's state through a small HTTP/JSON or file-based inspection API.

## Components

| Component | Language / tool | Responsibility |
| --- | --- | --- |
| `fake_denon/` | Python 3.12, `pty` + `pyserial`-compatible framing | Emulate AVR-888 protocol subset: PW, ZM, MV (incl. `MVxx`, `MVxx5`, `MVUP/DOWN`, `MV?`, `MVMAX` reply), MU, SI, Z2 (on/off, volume, source), `?` queries; CR-terminated; echo status lines like the real unit; configurable power-on delay; state dump endpoint. Behaviour per research R4. |
| `ha_config/` | Home Assistant YAML | MQTT sensors/events from shairport-sync, automations (on start, delayed standby, volume mapping), script holding the volume curve + cap, Zone 2 switch. Single source of truth for the curve. |
| `shairport/` | shairport-sync config | AirPlay 2 name "Stereo", MQTT enabled, `ignore_volume_control`, active-state timeout, hooks if needed. |
| `harness/` | Docker Compose + Python (pytest, pyatv, paho-mqtt) | Bring up broker, shairport-sync, HA, fake_denon; scenario tests. |
| `research/` | Markdown | R1–R7 findings, sources, verdicts. |
| `RESULTS.md` | Markdown | Go/no-go table. |

## Key decisions

- **Volume mapping**: Denon dB = cap - span * (1 - p)^k style curve over AirPlay range, defined once in an HA script; default span 50 dB, cap -20 dB (both configurable). Values rounded to 0.5 dB and clamped to [floor, cap]. AirPlay mute (-144) maps to Denon mute or floor.
- **Delayed standby**: HA automation with a `for: "00:05:00"` trigger on the "not playing" state (survives restarts better than delay actions); restart behaviour verified in tests.
- **No relative volume**: never issue MVUP/MVDOWN from automations.
- **Repo layout**: Python managed with `uv`; `pytest` for unit (fake_denon, curve) and scenario tests; tests that need Docker are marked and skippable.
- **Where it runs**: any Linux machine with Docker. The Proxmox host is acceptable; production layout (LXC per service) is not part of this PoC.

## Risks

- pyatv vs shairport-sync AirPlay 2 compatibility (fallback above).
- Passing a pty into the HA container (fallback: socat TCP + network serial).
- HA Denon RS-232 integration may lack absolute volume or Zone 2 (research R6); fallback: a small custom integration or direct serial script, recorded as a finding.
