---
status: complete
---

# Architecture: IR proof of concept

One Python service, `stereo`, in one Proxmox LXC. It supervises shairport-sync instances, reads their events, decides what the Denon and the outdoor plug should be doing, and drives the Denon over IR through a swappable transmitter: an MCE USB IR transceiver on the Proxmox host (LIRC, through the `irtx` package) or a thin ESPHome transmitter on an ESP32. Home Assistant sees it through MQTT discovery entities.

Inputs: `project_overview.md`, `functional_spec.md`, research in [`research/architecture-unknowns/summary.md`](research/architecture-unknowns/summary.md). Component detail:

- [`components/ir.md`](components/ir.md): Denon codec, code table, transports (ESPHome, LIRC, fake), fake amp, ESPHome firmware action.
- [`components/controller.md`](components/controller.md): state model, reconciler, volume curve, anchor/repair, standby, record player, nightly reset, safety.
- [`components/receivers.md`](components/receivers.md): shairport-sync config generation, process supervision, metadata pipe parsing, NQPTP/Avahi.

## Overview

```
 iPhone ──AirPlay 2──▶ shairport-sync ×N ──metadata FIFO──▶ ReceiverSupervisor ─┐
                         (children of stereo)                                   │ ReceiverEvent
 Home Assistant ◀──MQTT (discovery, state, commands)──▶ HaBridge ───HaCommand───┤
                                                                                ▼
                                                       Controller (single owner of policy state)
                                                         │ desired zone state      │ plug on/off
                                                         ▼                         ▼
                                                   AmpReconciler           OutdoorController ──Homebridge REST──▶ smart plug
                                                         │ AmpDriver ops
                                                         ▼
                                                   IrAmpDriver ──timings──▶ IrTransport ─┬─LIRC write──▶ MCE USB transceiver ──IR──▶ AVR-888
                                                                                         └─ESPHome API──▶ ESP32 ──────────────IR──▶
```

Key choices:

- **One asyncio process.** Everything is I/O bound. One event loop, a `TaskGroup` per subsystem, no threads (except one worker inside `LircTransport`, because a LIRC write blocks until it has been transmitted). The Controller is the only writer of policy state, so there are no locks.
- **Desired-state reconciliation, not command queues.** The Controller computes what each zone *should* be (on/off, input, level). The AmpReconciler drives the tracked amp state toward it in short IR chunks and re-reads the desired state between chunks. "Latest wins" and cancellation fall out of this: a newer target replaces the old one and the next chunk heads for it.
- **The amp driver is the seam for RS-232.** `AmpDriver` exposes zone power, input, volume steps and anchors, plus its believed state. `IrAmpDriver` implements it now. An RS-232 driver later implements the same protocol (with exact set and real state queries) and nothing above it changes.
- **The IR transport is the seam for the transmitter.** `IrTransport` takes raw timings and a carrier. `LircTransport` (MCE USB transceiver, via `irtx`) and `EsphomeTransport` (ESP32) implement it with the same error contract, and `ir.transport` in config picks one; swapping is a one-line config change plus a restart. Codec, driver, reconciler and everything above are unchanged.
- **Every hardware dependency has a fake.** `FakeIrTransport` decodes timings back to Denon codes and feeds `FakeDenonAmp`, a model of the amp. Receivers, HA and the clock are injectable. The whole service runs and is tested in the cloud VM with no hardware.
- **Config is data, not code.** Option 1 / Option 2, network layout, audio path, anchors and timings are all TOML. Final choices are made in the Final decisions phase by editing config, not code.

## Repo layout

All paths relative to `stereo_v2/software/` unless noted.

```
pyproject.toml              uv project, Python >=3.14, entry point `stereo = stereo.cli:app`
uv.lock
config/
  option1.toml              one "Stereo" target → main + Zone 2 (default)
  option2.toml              "Front Room" → main, "Kitchen Speakers" → Zone 2
  common.toml               shared sections (amp, ir, ha, schedule), included by both
.env.example                secrets template; real .env is git-ignored
src/stereo/
  cli.py                    typer app: run, doctor, status, ir send, ir test-volume, ir decode
  app.py                    builds components from config, runs them (TaskGroup), signal handling
  config.py                 pydantic models, TOML loading (+ include), validation
  logs.py                   logging setup (journal vs --dev)
  clock.py                  Clock protocol (monotonic, sleep, now) + real impl
  events.py                 ReceiverEvent, HaCommand, TimerEvent dataclasses
  ir/
    codec.py                Denon 15-bit + Denon-K encoders and decoders
    codes.py                named command table (Command enum → code)
    transport.py            IrTransport protocol, EsphomeTransport
    lirc.py                 LircTransport (adapter over irtx's LIRC backend)
    fake.py                 FakeIrTransport, FakeDenonAmp
  amp/
    model.py                Zone, Level (half-dB int), AmpState, ZoneState
    driver.py               AmpDriver protocol, ZoneCaps
    ir_driver.py            IrAmpDriver
    reconciler.py           AmpReconciler
  control/
    controller.py           Controller (policy state machine)
    curve.py                VolumeCurve
    store.py                StateStore (JSON file + MQTT mirror)
    scheduler.py            nightly reset + one-shot timers
  receivers/
    shairport_conf.py       render per-target shairport-sync.conf
    metadata.py             FIFO reader + item parser → ReceiverEvent
    supervisor.py           spawn/restart children, stderr capture
  outdoor.py                OutdoorController
  homebridge.py             HomebridgeRest (plug On/off, doctor check)
  ha/
    bridge.py               HaBridge: discovery, state publish, command subscribe
    mqtt.py                 MqttClient protocol + aiomqtt impl + fake
  doctor.py                 environment checks
tests/                      see Testing
irtx/                       standalone uv package: LIRC transmitter, its CLI (`irtx doctor`, ...),
                            host/LXC deploy scripts (irtx/deploy/); own spec and checks
install.sh                  in-container installer (idempotent)
proxmox/create-container.sh host-side container creation
systemd/stereo.service      unit installed by install.sh
systemd/nqptp-override.conf drop-in for NQPTP in an unprivileged LXC
```

Outside `software/`:

- `esphome/deprecated-stereo-ir.yaml` (repo root, with the user's other ESPHome devices): gains the `send_raw` action (see [components/ir.md](components/ir.md#firmware)). Bench-test buttons are removed in the Final decisions phase.
- `stereo_v2/docs/bench_ir_presets.md`: the prerequisite bench test.

Runtime paths (never in git): `/var/lib/stereo/state.json` (systemd `StateDirectory`), `/run/stereo/` (generated shairport configs and FIFOs, `RuntimeDirectory`). In `--dev` mode both default to `software/.state/` and `software/.run/`, which are git-ignored.

## Dependencies

| Package | Use | Why this one |
|---|---|---|
| `irtx` (path dependency, `irtx/`) | LIRC transmitter (MCE USB) | Built for this ([ir_lirc_transmitter](../ir_lirc_transmitter/architecture.md)); writes `/dev/lirc-mce` directly, no `lircd` |
| `aioesphomeapi` (pin ≥46.32) | ESP32 native API | Official client; awaitable `execute_service` with `api.respond` ([research](research/architecture-unknowns/esphome-raw-transmitter/summary.md)) |
| `aiomqtt` | HA MQTT discovery + commands | Thin asyncio wrapper over paho; maintained |
| `httpx` | Homebridge REST for the outdoor plug | Async, simple, timeouts |
| `pydantic` v2 | Config validation | Clear errors for a hand-edited TOML file |
| `typer` | CLI | Subcommands with little code |
| stdlib `tomllib`, `asyncio`, `logging`, `json` | | |
| dev: `pytest`, `pytest-asyncio`, `hypothesis`, `ruff` | Tests, property tests, lint/format | |

System (installed by `install.sh`, built from pinned tags): shairport-sync 5.6.3, NQPTP 1.2.9, plus `avahi-daemon`, `dbus`, `alsa-utils`.

## Data model

Volume is stored as an integer number of **half-dB** (`Level = int`; -40.0 dB = -80). This avoids float drift when stepping. Each zone has a step size in half-dB (main 1 = 0.5 dB, Zone 2 2 = 1 dB per the research; confirmed by the bench test).

```python
class ZoneId(StrEnum): MAIN = "main"; ZONE2 = "zone2"

@dataclass(frozen=True)
class LevelRange:           # the real level is somewhere in [lo, hi] (controller.md)
    lo: Level
    hi: Level

@dataclass(frozen=True)
class ZoneState:            # what the software believes the amp is doing
    on: bool | None         # None = unknown: a power send failed after it started
    input: str | None       # input name from the code table, e.g. "dvd", "cd", "phono"; None = unknown
    level: LevelRange       # fully unknown = [floor, top] (needs an anchor before relative steps)

@dataclass(frozen=True)
class AmpState:
    zones: dict[ZoneId, ZoneState]
    ready_at: float         # monotonic time the amp accepts commands (power-on settle)
    @property
    def standby(self) -> bool: return not any(z.on is True for z in self.zones.values())

@dataclass
class ZoneDesired:          # what the Controller wants
    on: bool
    input: str
    level: Level            # already curved, capped and quantized
```

`on` is `bool | None`, not a plain bool: if a zone ON/OFF send fails after it started, assuming either outcome could leave presses going to a zone that is really off, so the believed level would drift from the real one and a later up-sequence could exceed the cap. Unknown makes the reconciler resend the discrete code first; it counts as off for `standby`, so the settle delay is waited for whenever the amp might be waking.

Persisted state (`state.json`, schema version 1), written atomically (temp file + rename) after every change, at most every 0.5 s:

```json
{"version": 1, "updated": "2026-11-29T21:03:11Z",
 "amp": {"main": {"on": false, "input": "dvd", "level": -70},
         "zone2": {"on": false, "input": "cd", "level": -76}},
 "targets": {"stereo": {"airplay_db": -12.5}},
 "record_player": {"on": false, "since": null},
 "last_nightly": "2026-11-29"}
```

The same JSON is published retained to `stereo/state` on MQTT. On startup, if `state.json` is missing (rebuilt container), `stereo` waits up to 3 s for the retained message and seeds from it. If neither exists, every zone's power, input and level are unknown (level range `[floor, top]`).

`targets.<key>.airplay_db` is used when (re)spawning shairport-sync: it becomes `default_airplay_volume`, so the receiver offers its real last level after a restart rather than a default ([receivers.md](components/receivers.md#volume-continuity)).

## Configuration

TOML, validated by pydantic. `config/option1.toml` and `config/option2.toml` each `include = "common.toml"` and add their `[[targets]]`. The active file is chosen by `STEREO_CONFIG` in `.env` (default `config/option1.toml`) or `--config`.

```toml
# common.toml
[amp]
driver = "ir"
settle_s = 7.0                 # wait after standby → on; bench measured ~6 s, refine in live tests
power_on_level = "last"        # documents the amp setting this design assumes

[amp.zones.main]
step = 1                       # half-dB per press (0.5 dB)
min_db = -67.5                 # "0%": AirPlay -30 (and mute) maps here
cap_db = -7.5                  # "100%": AirPlay 0 maps here; nothing ever exceeds it. Old system's 100% was -9.5
anchor = "preset"              # "preset" | "floor"; bench: presets work
presets_db = [-20.0, -40.0]    # usable anchors; 0 dB deliberately excluded
floor_db = -80.5               # level after stepping down past the bottom ("---"), bench test
range_presses = 200            # presses guaranteed to reach the floor from the top
airplay_input = "dvd"          # input the main zone uses for AirPlay (Option 2: optical)

[amp.zones.zone2]
step = 2
min_db = -70.0                 # "0%" (Zone 2 bottom is -70)
cap_db = -19.0                 # "100%"; old system's 100% was -21
anchor = "preset"             # bench: Zone 2 presets work
presets_db = [-20.0, -40.0]
floor_db = -70.0
range_presses = 100
airplay_input = "cd"

[ir]
transport = "lirc"             # "lirc" (MCE USB transceiver) | "esphome" (ESP32) | "fake"
host = "192.168.1.229"         # esphome only
expected_name = "stereo-ir"    # esphome only
press_gap_ms = 300             # idle time after each press; IR timing test sets the real value
chunk_presses = 4              # presses per transmit call; bounds cancel latency
timeout_s = 5.0                # margin on top of each chunk's air time

[ir.lirc]                      # lirc only; defaults shown
# device = "/dev/lirc-mce"     # default: /dev/lirc-mce (udev symlink), else first /dev/lircN that can send
emitters = "both"              # "1" | "2" | "both"
max_timings = 1023             # per write (odd); kernel limit
max_send_duration_us = 500000  # air time per write; kernel limit; 0 = no limit
max_space_us = 0               # longer spaces are timed in software; 0 = no limit

[record_player]
input = "phono"
zones = ["main"]
auto_off_h = 4.0

[schedule]
standby_delay_s = 300
nightly_reset = "04:00"        # local time; "" disables
debounce_ms = 200

[network]
layout = "ports"               # "ports" (A: one IP, port per target) | "nics" (B: one NIC per target)
address = "192.168.1.37"       # container IP (layout A)

[ha]
mqtt_host = "192.168.1.31"
mqtt_port = 1883
discovery_prefix = "homeassistant"

[homebridge]
url = "http://192.168.1.28:8581"
```

```toml
# option1.toml
include = "common.toml"

[amp.zones.main]
airplay_input = "cd"           # audio path A: both zones fed analog (see Option 1 audio path)

[[targets]]
key = "stereo"
name = "Stereo"
kind = "denon"
zones = ["main", "zone2"]
zone2_offset_db = -11.5        # Zone 2 = main + offset (Option 1 only); -11.5 = the two caps' difference
port = 7000
device_id = "0x02A1B2C3D4E0"   # pinned so a rename isn't a new speaker
output = "hw:CARD=HD,DEV=0"    # X-Fi analog out (DEV=1 is optical)

[[targets]]
key = "outdoor"
name = "Outdoor Speakers"
kind = "outdoor"
port = 7002
device_id = "0x02A1B2C3D4E2"
output = "hw:CARD=OUTDOOR,DEV=0"
plug_accessory = "<Homebridge uniqueId>"
volume_max_db = -10            # whole dB; shairport software volume cap
volume_range_db = 50
```

Option 2 differs only in targets: `front_room` (`zones = ["main"]`, `output = "hw:CARD=HD,DEV=1"`, main `airplay_input = "dvd"`), `kitchen` (`zones = ["zone2"]`, `output = "hw:CARD=HD,DEV=0"`), and `outdoor`. In layout B each target also gets `address` and `interface`, and all ports may be 7000.

Validation rules (startup fails with a clear message): every zone is driven by at most one target; `cap_db > min_db`; preset/floor values are multiples of the zone step; no preset above -20 dB; `zone2_offset_db` only when a target drives both zones; `output` uses `CARD=` (never a bare index); ports/addresses unique per layout; `kind = "outdoor"` has `plug_entity` and no `zones`; `ir.lirc.max_timings` odd and at most 1023, limits non-negative, `emitters` one of 1, 2, both.

**Option 1 audio path.** Default (A): the "Stereo" target writes to the X-Fi analog out, and both zones select the analog input. The later-phase alternative (B) sets the target's `output` to an ALSA `multi` PCM (`stereo_both`) that writes the same stream to optical (DEV=1) and analog (DEV=0); main then uses `airplay_input = "dvd"`. For B, `stereo` renders an `asound.conf` fragment into `/run/stereo/` and points `ALSA_CONFIG_PATH` at it for that child. B is built in its own phase and only enabled by config.

Secrets in `.env` (git-ignored, template `.env.example`): `MQTT_USERNAME`, `MQTT_PASSWORD`, `HOMEBRIDGE_TOKEN`, optional `ESPHOME_NOISE_PSK`, `STEREO_CONFIG`.

## Component interfaces

Full signatures and algorithms are in the component docs; the boundaries are:

```python
# events.py — everything that flows into the Controller
@dataclass(frozen=True)
class ReceiverEvent:
    target: str
    kind: Literal["active_start", "active_end", "pause", "resume", "volume",
                  "process_started", "process_exited"]
    airplay_db: float | None = None      # kind == "volume" only; -144.0 = mute

@dataclass(frozen=True)
class HaCommand:
    kind: Literal["fix_volume", "record_player", "record_volume", "zone2_volume"]
    on: bool | None = None               # record_player
    pct: float | None = None             # record_volume / zone2_volume, 0..100

# amp/driver.py
class AmpDriver(Protocol):
    state: AmpState
    def caps(self, zone: ZoneId) -> ZoneCaps: ...
    async def zone_power(self, zone: ZoneId, on: bool) -> None: ...
    async def select_input(self, zone: ZoneId, name: str) -> None: ...
    async def step(self, zone: ZoneId, presses: int) -> None: ...      # signed, |presses| <= chunk
    async def preset(self, zone: ZoneId, level: Level) -> None: ...
    async def wait_ready(self) -> None: ...                            # power-on settle

# ir/transport.py
class IrTransport(Protocol):
    async def send(self, timings: Sequence[int], carrier_hz: int) -> None: ...  # returns when on air; raises IrError
    @property
    def connected(self) -> bool: ...
```

The Controller talks to the reconciler through `reconciler.set_desired(zone, ZoneDesired)` and `reconciler.request(job)` for maintenance jobs (fix, repair, nightly). The reconciler reports back through callbacks (`on_state_changed`, `on_job_done`) that the Controller turns into store writes and HA state publishes.

## Main flows

**AirPlay start (fast path).** Amp in standby, state exact, main tracked `input == airplay_input` and `level == desired`. On `active_start`: Controller sets main desired `on=True`. Reconciler sends MAIN ZONE ON (one press, about 0.5 s with the gap) and is done. Nothing waits for the settle delay, because nothing else needs sending. Audio is heard as soon as the amp is up.

**AirPlay start (slow path).** Any mismatch: zone on, `wait_ready()` (settle), select input, then step volume. Volume events that arrived before or during start have only updated the desired level, so the steps go straight to the latest one.

**Volume change.** `volume` event → curve → desired level. Reconciler debounces 200 ms, then steps in chunks of `chunk_presses`, re-reading desired between chunks.

**Stop and standby.** `pause` or `active_end` starts the zone's standby timer (5 min). `resume`/`active_start` cancels it. On expiry, if nothing else needs the zone: repair job (anchor, step back to the last level, select `airplay_input`), then zone off. When the last zone goes off the amp is in standby.

**Record player.** HA switch on → main desired `on`, `input = phono`, level unchanged; the Volume slider moves the main level. The record player wins over AirPlay (AirPlay plays on Zone 2 while it is on). Switch off or 4 h auto-off → back to AirPlay handling (input CD; if the AirPlay target is playing, main returns to AirPlay, else standby).

**Nightly reset (04:00).** If every zone is off and no target is active: zones on, settle, repair each, off.

Details, including the anchor rules, in [controller.md](components/controller.md).

## Technical challenges and decisions

1. **No feedback over IR.** State is believed, not read. Every IR send updates the believed state only after the transmitter confirms the frame went out (`execute_service` with `api.respond`; the blocking LIRC write returning). A timeout or error mid-sequence widens that zone's believed level range; the next silent adjustment anchors first, while playing it steps from the top of the range (never above the target) and leaves the anchor to the standby repair. Only a fully unknown range (state lost) is anchored while playing, with the normal anchor rule (the -40 dB preset, never above it or a lower cap), so the session doesn't stay near-silent. The standby repair and the 04:00 reset bound drift to one day.
2. **Never too loud.** Enforced in three places: the curve clamps to `[min_db, cap_db]`; the reconciler refuses to step a zone above `cap_db` (assertion plus test); anchors may only move up to a "safe" level, -40 dB or the cap if that is lower. Malformed or missing volume is "no change". See [controller.md](components/controller.md#safety).
3. **Held-key acceleration.** Each press is N, I, N frames followed by `press_gap_ms` of idle, all inside the timings sent to the transmitter, so Wi-Fi jitter can only lengthen gaps, never shorten them. The ESP32 serializes transmits, so two calls can't overlap. LIRC writes are limited to 500 ms, so `LircTransport` splits a chunk at its press gaps and sleeps them out between writes; a software-timed gap can only come out longer. One worker thread runs every write in order, so a cancelled send still finishes before the next one starts ([ir.md](components/ir.md#press-and-chunk-format)).
4. **Cancel latency vs efficiency.** A transmit can't be stopped once it starts. Chunks of 4 presses (about 2 s at a 300 ms gap) bound how long a stale target keeps moving. Tunable.
5. **shairport event quirks.** Volume can arrive before `active_start`; the first volume after a process restart is `default_airplay_volume`; AP2 pause starts shairport's own timeout. Handled by: desired state accepting volume any time, writing `default_airplay_volume` from saved state, and `stereo` owning standby with `active_state_timeout = 20` ([receivers.md](components/receivers.md)).
6. **Two zones, one IR transmitter.** One reconciler task owns the transmitter. It alternates chunks between zones that need work, so a long Zone 2 repair can't starve a main-zone volume change for more than one chunk.
7. **Amp power semantics.** The design uses per-zone ON/OFF codes (02-121/122, 02-123/124), not POWER ON/OFF. Confirmed on the bench: a zone ON from standby wakes the amp with only that zone on, turning off the last zone returns it to standby, and zones switch independently. POWER OFF (02-226) is used only by `stereo ir send` and as a "make sure everything is off" step at the end of the nightly reset.

## Error handling

| Failure | Behaviour |
|---|---|
| Config invalid | Fatal at startup, message names the key. `stereo doctor` prints the same. |
| LIRC device missing, unplugged or failing | Not connected while irtx's health checks fail (device, permissions, open, send mode, emitters); checked again every 5 s. A failure before the first write is `IrNotConnected`, after it `IrSendUnknown`. Same reconciler pause and HA sensor as below. |
| ESP32 unreachable | `ReconnectLogic` retries (backoff to 60 s). Reconciler pauses; desired state keeps updating; work resumes on reconnect. HA `stereo/ir_connected` sensor shows it. |
| IR transmit timeout/error | Retry once if the error says nothing was sent (not connected); otherwise mark the zone's level unknown, log a warning, continue. |
| shairport-sync exits | Supervisor emits `process_exited` (Controller treats the target as inactive, starting standby), restarts with backoff 1 s → 30 s. Deliberate stops emit nothing. |
| DAC missing | Child exits on ALSA open failure → same as above; `doctor` reports the card. |
| MQTT down | aiomqtt reconnect loop. AirPlay control works without it; HA entities show unavailable (LWT on `stereo/status`). Commands sent while down are lost (HA doesn't queue). |
| Homebridge REST down (outdoor plug) | Retry 3× with backoff, then log an error; retried on the next activity change. |
| state.json corrupt | Logged, renamed to `state.json.bad`, start with levels unknown. |
| Unexpected exception in a task | Logged with traceback; the TaskGroup ends, `stereo` exits non-zero, systemd restarts it (`Restart=always`, `RestartSec=2`). State is on disk, so a restart is safe. |

Logging: stdlib `logging`. Under systemd, plain `level component message key=value` lines to stdout (journal adds timestamps). `--dev`: timestamps, colour, DEBUG for `stereo.*`. shairport children's stderr lines are re-logged as `stereo.shairport.<target>`. Every IR press sequence is logged at INFO with zone, command and count; state changes at INFO; event details at DEBUG.

## Install and operations

- **`proxmox/create-container.sh`** (run on the host): args `--ctid --ip --gw [--extra-nics N]`. Creates a Debian 13 unprivileged LXC with `nesting=1`, `onboot=1`, net0 (+ N extra NICs on the same bridge for layout B), appends the `/dev/snd` bind mount, `c 116:* rwm` and the gid-29 idmap to the container config, and adds `root:29:1` to `/etc/subgid`. Recipe from [Proxmox research](research/architecture-unknowns/proxmox-lxc-usb-audio/summary.md). For layout B it also writes the ARP sysctls into the container (`/etc/sysctl.d/90-stereo.conf`). `--lirc` runs `irtx/deploy/host/install-host.sh` (mceusb at boot, udev symlink `/dev/lirc-mce`, mode 0666) and `irtx/deploy/lxc/lirc-passthrough.sh` (cgroup allow for the lirc major + bind mount of `/dev/lirc-mce`) before the first start.
- **`install.sh`** (in the container, idempotent, re-runnable): apt build deps; build NQPTP 1.2.9 then shairport-sync 5.6.3 from pinned tags into `/usr/local` (skipped when `shairport-sync -V` already reports the pinned version); configure flags from [research](research/architecture-unknowns/shairport-sync-integration/summary.md) (`--with-airplay-2 --with-ssl=openssl --with-alsa --with-soxr --with-avahi --with-metadata --with-pipe --with-dummy`); install uv; `uv sync`; create the `stereo` user (groups `audio`); Avahi config (`allow-interfaces`, `use-ipv6=no`); disable systemd-resolved mDNS; disable IPv6 on the container NICs; install NQPTP unit + `nqptp-override.conf`, and `stereo.service`; copy `.env.example` to `.env` if absent; `v4l-utils` (`ir-ctl`) for checking the transceiver by hand, and `/usr/local/bin/irtx`. Flag `--no-systemd` for testing in a plain Docker container.
- **`stereo.service`**: `User=stereo`, `WorkingDirectory=<repo>/stereo_v2/software`, `ExecStart=uv run stereo run`, `After=network-online.target nqptp.service avahi-daemon.service`, `Requires=nqptp.service`, `StateDirectory=stereo`, `RuntimeDirectory=stereo`, `Restart=always`.
- **Updates**: `git pull && sudo systemctl restart stereo` (`stereo update` wraps it and re-runs `install.sh` when the pinned versions changed).
- **`stereo doctor`**: config valid; `.env` keys present; `shairport-sync -V` / `nqptp -V` versions and `smi11`; nqptp and avahi active; each `output` card opens (`aplay -L`); the configured IR transmitter: ESP32 connects and lists `send_raw` (`esphome`), or irtx's LIRC health checks, one line each, driver as a warning only (`lirc`), skipped for `fake`; MQTT login; Homebridge token works and `plug_accessory` exists; with the service running, `avahi-browse -rt _airplay._tcp` shows each target on its own hostname/port; prints the effective config. Exit code non-zero if anything fails.

## Testing strategy

All tests run in the cloud VM with no hardware. `uv run pytest` and `uv run ruff check && uv run ruff format --check` are the project checks.

| Layer | What | How |
|---|---|---|
| Codec | Encode/decode round trip for every code in the table; golden test against the Pronto captures already in `esphome/deprecated-stereo-ir.yaml` (decoded to the same device/OBC); Denon-K check bytes match Denon's printed bytes | pytest, fixtures copied into `tests/fixtures/` |
| Curve | AirPlay dB → level: endpoints, mute, rounding to step, clamping, offset; inverse for HA display; Volume pct mapping | pytest + hypothesis (monotonic, always within [min, cap]) |
| Config | Both option files load; each validation rule rejects a bad example | pytest |
| shairport conf | Rendered config per target matches golden files for layouts A and B | pytest, golden files |
| Metadata parser | Real byte streams (from the 5.6.3 format) split across arbitrary read boundaries; unknown codes ignored; malformed base64 and bad `pvol` → no event | pytest + hypothesis for chunking |
| LIRC transport | `plan_writes` (presses kept whole, writes within limits, property test that writes replay the timings); `LircTransport` against a fake kernel: writes and gaps, missing device → `IrNotConnected` then reconnect, failure before/after the first write, timeout, cancelled send finishes before the next | pytest, hypothesis |
| IR driver + reconciler | Against `FakeIrTransport` → `FakeDenonAmp`: stepping, chunking, latest-wins, cancel mid-sequence, two zones interleaved, transmit error → unknown → anchor, settle handling, press gaps never below `press_gap_ms` | pytest-asyncio |
| Controller scenarios | Injected events and a fake clock: fast and slow start, volume bursts, pause → standby → repair → off, resume cancels, record player on/off/auto-off, record player wins over AirPlay, nightly reset skip/run, fix button, restart with saved state, Option 1 offset | pytest-asyncio; after each scenario the fake amp equals the tracked state |
| Safety properties | Random event sequences (hypothesis stateful testing) never drive `FakeDenonAmp` above any zone's cap and never jump above max(current, min(-40 dB, cap)) during an anchor | hypothesis |
| Supervisor | Spawns `tests/fake_shairport.py` (writes scripted items to the FIFO, exits on cue); checks events, restart with backoff, stderr capture, no events from deliberate stops | pytest-asyncio |
| HA bridge | Discovery payloads (golden), state publish, command handling, retained commands ignored, LWT | fake `MqttClient` |
| Install | `install.sh --no-systemd` in a `debian:trixie` container: builds, `shairport-sync -V` shows AirPlay 2 and the pinned version; two instances with the dummy backend start on different ports and create their FIFOs | shell test, run manually in the VM (slow) |

Coverage target: 90% lines for `ir/`, `amp/`, `control/`, `receivers/metadata.py`; the rest best effort. No test touches the network except the install test.

`FakeDenonAmp` is the test oracle. It models: per-zone power, input and level; clamping at the range ends, including the floor behaviour; ignoring commands during settle; configurable preset support (so both bench outcomes are tested); and a "held key" rule that fails the test if two presses arrive closer than a configured minimum gap.

## Phasing notes for the implementation plan

The implementation plan should keep these dependencies: config + codec + fakes first; then driver and reconciler; then controller; then receivers; then HA; then install and container scripts; then the live-hardware phase (in-container testing, IR timing test, manual validation); then the audio path B phase; then Final decisions (pick config, remove bench buttons and legacy switches from `stereo-ir.yaml`).
