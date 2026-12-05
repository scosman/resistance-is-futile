---
status: complete
---

# Phase 3: Tools and deploy

## Overview

Everything needed to bring the serial driver up on the real amp: the `stereo serial` bench
tools, the serial checks in `stereo doctor`, the Proxmox host and container passthrough for
the FTDI adapter (option C: a host-maintained node in `/var/lib/stereo-serial/`, bound as a
directory), the container's `dialout` access, and the README bring-up. The live runbook is
checked against the commands as built. The shipped default stays `amp.driver = "ir"`.

## Steps

1. **`src/stereo/serial/tools.py`** (new): the bench and the tools.
   - `ToolError`, `Out = Callable[[str], None]`, `SAFE_DB = -30.0`, `OPEN_TIMEOUT_S`,
     `WAKE_TIMEOUT_S = 10.0`, `SETTLE_POLL_S = 0.25`, `SETTLE_LIMIT_S`.
   - `class Bench` (implements `Link`, so a `SerialAmp` can run on it): wraps the tool's link;
     prints every `tx`/`rx` line and `link up`/`link down` as `+12.345s  ...` from the start
     (`raw=True` adds the bytes in hex); each `rx` line also shows how `protocol.parse` reads
     it. Paces sends at `min_gap_ms`. `start`/`stop` are no-ops (the tool owns the port);
     `subscribe` replays `on_state(True)` if the port is already open.
     - `async open(timeout_s)`: start the link, wait until it's up, else `ToolError` with the
       link's last open error.
     - `async ask(cmd | None, matches, timeout_s) -> Reply | None`: send, wait for the first
       matching message after the send; `Reply(msg, after_s)`.
     - `say(text)`: a stamped line. `power`: the last `Power` line seen.
   - `check_command(cmd, amp_cfg)`: rejects empty, CR/LF and non-printable/non-ASCII; an
     `MV`/`Z2` + digit command must parse as a level within range and at or below the zone's
     cap.
   - `check_level(amp_cfg, zone, db, *, allow_above)`: granularity/range (`encode_level`),
     cap, and `SAFE_DB` unless `allow_above`; returns `(level, cmd)`.
   - `async listen(bench, seconds | None)`, `async send(bench, cfg, cmd, wait_ms)`,
     `async query(bench, cfg) -> AmpState` (a `SerialAmp` on the bench with no desired state,
     so it only reads; waits idle; prints amp power and each zone),
     `async set_level(bench, cfg, zone, db) -> float | None` (send, confirm by the amp's
     `Volume` line, else one query, print latency or "not confirmed (queried: ...)"),
     `async test_volume(bench, cfg, zones, pattern, *, allow_above, hold_s)` (validate every
     level first; amp and zones must be on; one `set_level` per jump; then `query`),
     `async test_power(bench, cfg) -> PowerTest` (from standby only: `PWON`, time to the `PWON`
     line, `MV?` every 250 ms until answered = the settle, `MV` set to the current level,
     `PWSTANDBY`).
   - `async probe_power(serial_cfg, open_port=open_serialx) -> str | None` for the doctor:
     open (raises on failure), `PW?`, the `Power` line or None.
   - `describe_zone(zone_state)`, `fake_summary(model)` for output.
2. **`src/stereo/serial/link.py`**: `DenonLink.problem` (the last open error, or None) for the
   tools' "can't open" message.
3. **`src/stereo/cli.py`**: `serial_app` (`stereo serial ...`): `listen [--seconds]`,
   `send CMD [--wait-ms 500]`, `query`, `set ZONE DB` (negative numbers allowed),
   `test-volume [--zone main|zone2|both] [--pattern] [--allow-above] [--hold-s]`,
   `test-power`; common `--config`, `--device` (overrides `amp.serial.device`; `fake`
   allowed), `--force`. `_guard(force, *, when, reason, forced)`: the serial tools guard only
   when `amp.driver == "serial"`. `_run_bench(cfg, raw, body)`: link from
   `amp.factory.serial_link`, `Bench`, `ToolError` → exit 1, Ctrl-C → exit 0, a fake amp's
   state printed at the end. `doctor` passes `probe_serial`.
4. **`src/stereo/doctor.py`**: `check_amp(cfg, runner, check_ir, lirc_health, probe_serial,
   service_running)` replaces the IR-only call: IR → today's checks; serial → "IR
   transmitter" skip plus `check_serial`: `fake` → skip; node exists, char device major 188;
   `test -r -a -w` as the `stereo` user (runuser under root); while `stereo.service` runs the
   open and `PW?` are skipped; open error → fail (ENXIO hint: adapter unplugged); `PW?`
   answered → ok, no reply → warn. `stat` injectable.
5. **`proxmox/serial/`** (new, mirrors `irtx/deploy/`):
   - `host/70-stereo-denon-serial.rules.in`, `host/stereo-denon-serial-node`,
     `host/stereo-denon-serial-node.service`, `host/install-host.sh [--serial-number X]`
     (finds the one `0403:6001` adapter's `ID_SERIAL_SHORT`, installs, reloads, triggers,
     settles, runs the node unit once, warns on modemmanager/brltty, missing `ftdi_sio`,
     `console=ttyUSB`, clone serials; prints `ls -l`).
   - `lxc/serial-passthrough.sh CTID`: creates the host node directory, adds the cgroup and
     directory-bind lines before any snapshot section (`PVE_LXC_DIR` override as in
     `lirc-passthrough.sh`).
   - `README.md`: what each file does, the replug behaviour.
6. **`proxmox/create-container.sh`**: `--serial [--serial-number X]`: `install-host.sh` before
   `pct create`, `serial-passthrough.sh` after the idmap; help text (existing-container path);
   the idmap comment about host gid 100020 = container `dialout`. `usage` prints the whole
   header comment.
7. **`install.sh`**: `usermod -a -G audio,dialout stereo`. **`systemd/stereo.service`**:
   `SupplementaryGroups=audio dialout`.
8. **`README.md`**: serial bring-up (host install, passthrough, install.sh, doctor,
   `stereo serial listen/query`), the L0 host-only commands, the dev fake (`device = "fake"`),
   and the table/command list updated.
9. **`live_runbook.md`**: check every command against the tools as built; fix what differs.

## Tests

`tests/serial/test_serial_tools.py` (FakeDenon + FakeLink + FakeClock unless noted):
- `test_listen_prints_lines_and_sends_nothing`: knob and remote lines printed with hex and
  parse; nothing sent; `link down`/`link up` on unplug/replug.
- `test_open_fails_with_the_link_problem`.
- `test_send_prints_the_replies`; `test_check_command_refusals` (CR, LF, empty, non-ASCII,
  above-cap `MV`/`Z2`, malformed level); `test_send_refuses_before_opening`.
- `test_query_reads_the_state_and_sends_only_queries` (amp on); `test_query_in_standby`.
- `test_set_confirms_with_latency`; `test_set_refuses_above_the_cap`;
  `test_set_not_confirmed_reports_the_query` (`ignore`); `test_set_reports_a_limited_level`.
- `test_test_volume_jumps_both_zones_then_queries`; `test_test_volume_refusals` (above -30 dB
  without `--allow-above`, above cap even with it, half dB on Zone 2, empty pattern);
  `test_test_volume_needs_the_zone_on`.
- `test_test_power_measures_the_settle`; `test_test_power_needs_standby`.
- `test_probe_power_on_a_pty` (Linux): answers, silent amp → None, missing device raises.
- `test_query_over_a_pty` (Linux): the real `DenonLink` path.

`tests/test_cli.py`:
- `test_serial_send_and_query_on_the_fake`; `test_serial_guard_only_under_the_serial_driver`
  (IR config + service active → runs; serial config → refuses; `--force` runs with the note);
  `test_serial_set_refuses_above_the_cap`; `test_serial_open_failure_exits_1`;
  doctor passes `probe_serial`.

`tests/test_doctor.py`:
- `test_serial_checks_all_good`, `test_serial_device_missing_or_not_usb_serial`,
  `test_serial_access_denied`, `test_serial_port_skipped_while_the_service_runs`,
  `test_serial_open_error`, `test_serial_no_reply_warns`, `test_serial_fake_device_skipped`.

`tests/test_install.py`:
- the new scripts parse and are executable; the unit has `SupplementaryGroups=audio dialout`;
  `install.sh` adds `dialout`; the udev rule, node script and unit name each other
  consistently; `serial-passthrough.sh` on a temp `PVE_LXC_DIR` inserts both lines before a
  snapshot section, once; `install-host.sh --help`/bad option and `create-container.sh
  --help` mention `--serial`.
