# Live test results

Findings from the live stage (L1–L3 in [`specs/projects/ir_poc/implementation_plan.md`](specs/projects/ir_poc/implementation_plan.md)), on the real hardware. The bench test before the build is in [`../docs/bench_ir_presets.md`](../docs/bench_ir_presets.md).

## Setup (L1, 2026-11-29)

- Proxmox host `cellar`, kernel 6.17.2-1-pve. Container 120 (`stereo`, Debian 13.1) at 192.168.1.37, made with `create-container.sh --lirc`. HA at 192.168.1.31.
- `install.sh`: NQPTP 1.2.9, shairport-sync 5.6.3 (AirPlay 2, smi11).
- `stereo doctor` clean, with the service running too (AirPlay advertising, NQPTP start order).
- Config `config/live.toml`: Option 1 without the outdoor target, AirPlay name "New Stereo" while the old system still uses "Stereo".
- Outdoor target deferred: no outdoor DAC plugged in yet, and the plug is a TP-Link in Homebridge, not in HA.
- X-Fi HD is ALSA card `HD` (`hw:CARD=HD,DEV=0..2`). Container root can't open `/dev/snd` (unmapped host owner), the `stereo` user (audio group) can; `stereo doctor` now checks outputs as that user.
- HA shows the "Stereo" MQTT device with all 11 entities once HA's MQTT integration is added.

## USB IR transceiver (MCE OVU4003, mceusb)

`irtx doctor` ok: 2 selectable emitters, carrier 20–100 kHz settable, unmodulated supported, blocking send.

### Write limits

The same as the kernel's; mceusb adds none. The defaults in `[ir.lirc]` and irtx stand.

| Test | Result |
| --- | --- |
| 1023 timings | accepted |
| 1025 timings | EINVAL |
| 499 ms air time | accepted |
| 501 ms air time | EINVAL |
| one 498 ms space | accepted (no `max_space_us` needed) |
| even number of timings | EINVAL (a write must end on a mark) |
| write duration | air time + 1–7 ms (blocks until sent) |

### Emitter jacks

The jack marked 2 on the transceiver is emitter 2 in software (`--emitter 2`).

### Paths

| Code | Path A: cable in REMOTE CONTROL IN (emitter 2) | Path B: LED on the front IR window (emitter 1) |
| --- | --- | --- |
| MAIN_VOL_DOWN / MAIN_VOL_UP | works, 38 kHz and unmodulated | |
| ZONE2_ON / ZONE2_OFF | works | |
| MAIN_OFF | works | works |
| POWER_OFF | works | |
| MAIN_ON from standby | **ignored** (38 kHz and unmodulated) | works |
| POWER_ON from standby | **ignored** | |

- **REMOTE CONTROL IN works, but not for the ON commands:** the amp ignores it in standby, so path A alone can't wake the amp.
- The front IR sensor stays active with the cable plugged in (the handheld remote works).

### Decision (for now)

LED only: `ir.lirc.emitters = "1"`. It is the only path that wakes the amp, and one transmitter never sends a frame twice. Not yet tested on the LED: volume up/down and Zone 2 on/off. If the LED is unreliable for those, see the emitter split in [`BACKLOG.md`](BACKLOG.md).
