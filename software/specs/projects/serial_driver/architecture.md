---
status: complete
---

# Architecture: Serial driver

Functional spec: [`functional_spec.md`](functional_spec.md). Research: [`research/denon-serial/summary.md`](research/denon-serial/summary.md). Existing design this changes: [`../ir_poc/architecture.md`](../ir_poc/architecture.md), [`../ir_poc/components/controller.md`](../ir_poc/components/controller.md).

Two component docs carry the detail:

- [`components/amp_interface.md`](components/amp_interface.md): the goal-level `Amp` interface and the refactor that moves today's IR logic under it as `ButtonAmp` (no behaviour change).
- [`components/serial.md`](components/serial.md): the `stereo.serial` package: protocol codec, link (serialx), `SerialAmp`, the fake amp, and the `stereo serial` tools.

## Shape

```
Controller (policy: ownership, curve, cap, offset, standby timers, record player, nightly schedule)
   │  set_desired(zone, ZoneDesired, playing) · adopt(zone, ZoneDesired) · request(FixJob | NightlyJob)
   │  ◄ on_change(AmpState) · on_external(zone, ZoneState) · on_job_done(job, outcome) · on_connection(bool)
   ▼
Amp (Protocol, stereo/amp/amp.py)
   ├── ButtonAmp  (stereo/amp/button.py)  = AmpReconciler + IrAmpDriver + IrTransport, moved, unchanged
   │                                        presses, chunking, anchors, ranges, settle, standby repair, nightly reset
   └── SerialAmp  (stereo/serial/amp.py)  = edge-triggered desired→commands, state from the amp's lines
                     └── DenonLink (stereo/serial/link.py)   serialx port, line framing, reconnect
                           └── protocol.py (pure: encode commands, parse lines)
                     FakeDenon (stereo/serial/fake.py)      model amp, as an in-process link or on a pty
```

`make_amp(cfg, clock, saved, callbacks) -> Amp` (`stereo/amp/factory.py`) picks the implementation from `cfg.amp.driver`. Everything above it (Controller, HA bridge, app) sees only `Amp`.

## Key decisions

| Decision | Choice | Why |
| --- | --- | --- |
| Interface cut | Goal-level `Amp` (desired state per zone + Fix/Nightly jobs); IR press logic below it | User's call: the anchors, ranges, repair and nightly reset are IR-specific and lived above `AmpDriver`. |
| `AmpState` type | Unchanged (`ZoneState.level: LevelRange`; exact = known) | Controller, store and HA bridge keep working; serial always reports exact or the full unknown range. |
| Serial reconcile model | **Edge-triggered:** send only when the Controller's desired value changes (plus Fix, plus forced fields on a power-on); never because the amp's state changed | Two-way sync without fighting the knob/remote, without the Controller having to adopt power or input changes. |
| Adoption of knob levels | Controller clamps to the curve and calls `Amp.adopt` (records, sends nothing) | User: knob updates the saved level, max 100%. |
| Serial library | `serialx` `>=1.15.1,<2` | Research: maintained, HA's replacement for the pyserial family; clean `OSError(EIO)` on unplug; async `tcdrain`; exclusive lock; FTDI low latency. The overview said pyserial-asyncio-fast; research superseded it (frozen since 3/2025, classifiers stop at 3.13). |
| Protocol layer | Own (`stereo/serial/protocol.py`), volume codec modelled on denon-rs232 (MIT) | Instant sets need our own pacing, confirmation and settle; denon-rs232 is fire-and-forget with HA-polling timeouts. |
| Container passthrough | Host-maintained node in `/var/lib/stereo-serial/`, directory bind at `/dev/stereo-serial/` | Research: a `/dev` file bind (the `--lirc` way) dies on unplug; `devN:` blocks container start without the adapter. |
| Shipped default | `amp.driver = "ir"` | Functional spec: flip only after the user approves. |

## Config (`config.py`)

```toml
[amp]
driver = "ir"                  # "ir" | "serial"
settle_s = 7.0                 # IR: wait after standby -> on (unchanged meaning)
power_on_level = "last"

[amp.serial]                   # optional; all keys have these defaults
device = "/dev/stereo-serial/denon-serial"   # or "fake": in-process FakeDenon (dev, tests)
settle_s = 4.0                 # hold after PWON before any other command (protocol rule K)
reply_timeout_s = 1.0          # wait for a reply/echo (doc: "within 200ms"; field ~100 ms)
min_gap_ms = 50                # between sends (not in the 5.4.0 doc; later docs and prior art)
retries = 2                    # extra attempts for an unconfirmed absolute set
keepalive_s = 30.0             # PW? after this much RX silence while the amp is on
reopen_s = 2.0                 # port reopen interval
z2_collect_ms = 300            # window for the multi-line Z2? reply
```

- `AmpConfig.driver: Literal["ir", "serial"] = "ir"`; `AmpConfig.serial: SerialConfig = SerialConfig()` (pydantic model, all defaults above, validated: `settle_s >= 0`, `reply_timeout_s > 0`, `0 <= min_gap_ms <= 1000`, `0 <= retries <= 5`, `keepalive_s >= 5`, `reopen_s > 0`).
- `Config.ir` becomes `IrConfig | None`; a validator requires it when `amp.driver == "ir"`. `common.toml` keeps `[ir]` (IR is still the default), so nothing changes for existing configs.
- Input validation: `airplay_input` per zone and `record_player.input` must be in the active driver's inputs for that zone (`Amp`-independent helper `driver_inputs(cfg, zone)`: IR → `ir/codes.py` `INPUTS`; serial → `serial/protocol.py` `INPUTS`). The configs in use (`dvd`, `cd`, `phono`) exist in both.
- `amp.zones.*` keep their fields. `step`, `cap_db`, `min_db`, `airplay_input` apply to both drivers; `anchor`, `presets_db`, `floor_db`, `range_presses` are IR-only (ignored by serial; `floor_db`/top still define the serial unknown range). A validator under serial requires main `step == 1` and Zone 2 `step == 2` (Zone 2 is whole dB only over serial; research ambiguity 8).

## App wiring (`app.py`)

- Replace the transport/driver/reconciler construction with `amp = make_amp(cfg, self._clock, saved, callbacks)` and `await amp.start()` / `await amp.stop()` (start opens the transport/port; stop closes it, idempotent).
- Callbacks: `on_change → controller.on_amp_state`, `on_external → controller.on_amp_external`, `on_job_done → controller.on_job_done`, `on_connection → bridge.on_amp_connection`.
- `Controller(cfg, amp, clock, amp_state=amp.state, ...)`; task `"amp"` runs `amp.run()` (replaces `"reconciler"`).
- `App.fake_amp` (IR `FakeDenonAmp`) stays for `ir.transport = "fake"`; new `App.fake_serial: FakeDenon | None` for `amp.serial.device = "fake"`.

## HA bridge (`ha/bridge.py`)

- `IR connected` → `Amp connected`: object id `amp_connected`, state topic `stereo/amp_connected`, method `on_amp_connection(connected)`. On `start()` the bridge also publishes an empty retained payload to the old `.../binary_sensor/stereo/ir_connected/config` topic, so HA removes the old entity.
- `DEVICE["model"]`: `"AVR-888 over IR"` or `"AVR-888 over serial"` from `cfg.amp.driver`.
- Nothing else changes (the existing per-zone level JSON already comes from `status.amp`).

## Store (`control/store.py`)

Unchanged format. Under serial, `make_amp` ignores `saved.zones` (the amp is read at startup); policy state still restores.

## Doctor (`doctor.py`)

- `check_amp(cfg, ...)` replaces the IR-only call site: under `"ir"` it runs today's `check_ir_transport`; under `"serial"`, `check_serial(cfg)`:
  1. `device == "fake"` → `skip`.
  2. Path exists and is a character device with major 188 → else `fail` ("plug in the FTDI adapter; see README").
  3. Readable and writable by the `stereo` user (`runuser -u stereo -- test -r … -a -w …`, as the outputs check runs) → else `fail` (dialout group / node owner).
  4. Opens with serialx (exclusive) → `fail` with the error (e.g. busy: `stereo.service` holds it, so skip this and 5 with `"service running"` when the unit is active).
  5. `PW?` with `reply_timeout_s`: `PWON`/`PWSTANDBY` → `ok` with the answer; no reply → `warn` ("no reply: no power, unplugged, or TX/RX swapped").
- `stereo doctor` stops checking LIRC/ESP32 under serial.

## Deploy

All per [`research/denon-serial/lxc-serial-passthrough/proposed-serial-steps.md`](research/denon-serial/lxc-serial-passthrough/proposed-serial-steps.md) (option C), files in `stereo_v2/software/proxmox/serial/` mirroring `irtx/deploy/`:

- `host/70-stereo-denon-serial.rules.in` (`@SERIAL@` filled in): matches `0403:6001` + serial, `SYMLINK+="denon-serial"`, `ENV{ID_MM_DEVICE_IGNORE}="1"`, `TAG+="systemd"`, `ENV{SYSTEMD_WANTS}+="stereo-denon-serial-node.service"`.
- `host/stereo-denon-serial-node` (→ `/usr/local/sbin/`): the idempotent `mknod` script from the research doc (node `/var/lib/stereo-serial/denon-serial`, `100000:100020`, 0660).
- `host/stereo-denon-serial-node.service`: oneshot running it.
- `host/install-host.sh [--serial-number X]`: finds the one `0403:6001` adapter's `ID_SERIAL_SHORT` (or uses `--serial-number`; dies if neither), installs the three files, reloads udev/systemd, triggers, settles; warns if `modemmanager`/`brltty` are installed, if `modinfo ftdi_sio` fails, or if the serial is a known clone value (`A50285BI`, `00000000`); prints `ls -l /dev/denon-serial /var/lib/stereo-serial/denon-serial`.
- `lxc/serial-passthrough.sh CTID`: adds (before any snapshot section, the `lirc-passthrough.sh` helper pattern) `lxc.cgroup2.devices.allow: c 188:* rwm` and `lxc.mount.entry: /var/lib/stereo-serial dev/stereo-serial none bind,optional,create=dir`.
- `create-container.sh --serial [--serial-number X]`: runs `install-host.sh` before `pct create` (does **not** die without the adapter if `--serial-number` is given) and `serial-passthrough.sh` after the idmap; help text documents the existing-container path. A comment by the idmap lines notes that host gid 100020 = container `dialout` depends on `g 0 100000 29`.
- `install.sh`: `usermod -a -G audio,dialout stereo`; `systemd/stereo.service`: `SupplementaryGroups=audio dialout`.
- `pyproject.toml`: add `serialx>=1.15.1,<2`.
- README: bring-up section for the serial adapter (host install, passthrough, `stereo doctor`, `stereo serial listen`), and the L0 host-only commands.

## Error handling

| Failure | Where | Handling |
| --- | --- | --- |
| Port missing / unplugged / open error | `DenonLink` | `connected = False` (→ `on_connection(False)`), fail pending waits with `LinkDown`, reopen every `reopen_s`; on reopen `SerialAmp` re-reads the state. Any `OSError` on open counts (`FileNotFoundError`; `ENXIO` from the persistent container node with no adapter behind it; `EACCES`; `EBUSY`). |
| Amp silent while it should answer | `SerialAmp` | No line after a `PWON` + settle, or a query unanswered while the amp is on or in standby → state unknown, `on_connection(False)`; `PW?` every 5 s until a reply, then full read. The amp answers `PW?` in standby, so silence means no power or a link problem. |
| Set not confirmed | `SerialAmp` | Query once (`MV?`/`Z2?`), retry the absolute set up to `retries`, then log a warning and treat it as done (state shows the amp's truth; Fix retries). |
| Unknown or garbage line | `protocol.parse` | `Unknown(raw)`, logged at debug, ignored. NUL bytes and LF stripped. |
| Level above cap requested | `SerialAmp` | `SafetyError` (fail-stop, like `IrAmpDriver`). |
| Bug in the amp task | `Amp.run()` | Raises → app task group fails → systemd restarts (as today). |

Logging: logger `stereo.serial`; every line sent and received at debug (`tx`/`rx` with ms timestamps), state changes and link transitions at info.

## Testing strategy

- **Refactor guard (Phase 1):** every existing test passes; tests that drove `AmpReconciler` through the Controller now go through `ButtonAmp`; new `ButtonAmp` tests cover the repair trigger that moved out of the Controller.
- **Protocol:** table-driven golden tests (components/serial.md).
- **SerialAmp:** scenario tests on `FakeDenon` + `FakeClock` (in-process link; virtual time), and a hypothesis stateful test (invariants in components/serial.md).
- **Link:** real pty pairs (`os.openpty`), Linux only (`skipif` elsewhere): framing, exclusive open, unplug (close master) → reconnect, replug via re-pointed symlink.
- **Tools:** CLI tests on the in-process fake (`--device fake`) and one pty test.
- **End to end:** `test_app.py` gains a serial run (`amp.driver = "serial"`, `device = "fake"`): play → power on, input, exact volume in both zones within one `min_gap`-paced burst; knob event adopted; pause → standby.
- Commands: the project's usual checks (`uv run ruff`, `uv run pytest`, pyright/mypy as configured in `software/`).
