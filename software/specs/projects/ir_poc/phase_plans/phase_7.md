---
status: complete
---

# Phase 7: Firmware and install

## Overview

Everything needed to stand the system up on real hardware in the live stage (L1), built and checked without hardware. A new thin ESP32 config (`esphome/stereo-ir-thin.yaml`) for current ESPHome adds the `send_raw` action the Python transport already calls, keeps the legacy switches and bench buttons, and drops the web UI. The container side gets `install.sh` (pinned NQPTP and shairport-sync builds, Avahi/IPv6/resolved setup, uv, users, systemd units), the two unit files, the Proxmox host script and a README with the L1 bring-up steps. `esphome/stereo-ir.yaml` is not touched: it stays on the 2023.6 syntax the device runs until L1 flashes the thin config.

All new install files live under `stereo_v2/software/` (architecture repo layout); the firmware lives with the user's other ESPHome devices in the repo-root `esphome/`.

## Steps

1. **`esphome/stereo-ir-thin.yaml`** (current ESPHome, validated with `esphome config` on 2026.11.1):
   - Same `esphome: name: stereo-ir` (so `ir.expected_name` and HA's existing device entry still match), same `esp32` board/variant/framework, `logger: baud_rate: 0`.
   - `api:` with no password (removed in current ESPHome) and an `actions:` list holding `send_raw` exactly as in `components/ir.md#firmware`: variables `timings: int[]`, `carrier_hz: int`, `repeat: int`, `gap_us: int`; `remote_transmitter.transmit_raw` with `code: !lambda "return {timings.begin(), timings.end()};"`, lambda carrier and repeat; then `api.respond: success: true`. Commented-out `encryption:` line pointing at `ESPHOME_NOISE_PSK`.
   - `ota: - platform: esphome` (new list syntax).
   - No `web_server` (user's request); a comment says so.
   - `remote_transmitter:` pin GPIO39, 50 % duty, `non_blocking: false` (so `api.respond` fires after the chunk's last idle gap).
   - Legacy `switch:` entries and the bench `button:` entries copied verbatim from `stereo-ir.yaml`; the `wifi:` block copied verbatim.
   - Header comment: what the file is, that L1 flashes it (`esphome run esphome/stereo-ir-thin.yaml`), that `stereo-ir.yaml` is the 2023.6 config the device runs until then, and that L3 removes the switches and buttons.

2. **`src/stereo/ir/transport.py`**: point the module docstring and the "action missing" error at `esphome/stereo-ir-thin.yaml` (and the matching assertion in `tests/ir/test_transport.py`).

3. **`systemd/stereo.service`** (a template; `install.sh` substitutes `@SOFTWARE_DIR@` and `@UV@`):
   ```ini
   [Unit]
   Description=stereo: AirPlay receivers and Denon IR control
   After=network-online.target nqptp.service avahi-daemon.service
   Wants=network-online.target avahi-daemon.service
   Requires=nqptp.service
   [Service]
   User=stereo
   Group=stereo
   SupplementaryGroups=audio
   WorkingDirectory=@SOFTWARE_DIR@
   Environment=UV_PYTHON_INSTALL_DIR=/opt/stereo/python UV_CACHE_DIR=/var/cache/stereo/uv
   ExecStartPre=+@UV@ sync --frozen --no-dev        # as root: picks up dependency changes after git pull
   ExecStart=@UV@ run --frozen --no-sync --no-dev stereo run
   StateDirectory=stereo
   RuntimeDirectory=stereo
   CacheDirectory=stereo
   Restart=always
   RestartSec=2
   [Install]
   WantedBy=multi-user.target
   ```
   The service user only reads the venv; the root `ExecStartPre` keeps `git pull && systemctl restart stereo` working when dependencies change.

4. **`systemd/nqptp-override.conf`**: drop-in for upstream's unit: `DynamicUser=no`, `User=nqptp`, `Group=nqptp`, keeps `AmbientCapabilities=CAP_NET_BIND_SERVICE`.

5. **`install.sh`** (bash, `set -euo pipefail`, root only, idempotent; flag `--no-systemd`):
   - Constants: `NQPTP_VERSION=1.2.9`, `SHAIRPORT_VERSION=5.6.3`, `UV_VERSION` (pinned), install prefix `/usr/local`, build dir `/usr/local/src/stereo-build`, `UV_PYTHON_INSTALL_DIR=/opt/stereo/python`.
   - Checks the repo is readable by the `stereo` user (fails with "clone under /opt" otherwise).
   - `apt-get install` build deps (research list) plus runtime: `avahi-daemon avahi-utils dbus alsa-utils git curl ca-certificates iproute2`.
   - `build_nqptp`: skipped when `nqptp -V` reports the pinned version; else clone the tag, `autoreconf -fi && ./configure --with-systemd-startup && make && make install`.
   - `build_shairport`: skipped when `shairport-sync -V` starts with the pinned version; else clone the tag and configure with `--sysconfdir=/etc --with-airplay-2 --with-ssl=openssl --with-alsa --with-soxr --with-avahi --with-metadata --with-pipe --with-dummy --with-stdout`.
   - `install_uv`: pinned release tarball from GitHub, checked against its published `.sha256`, into `/usr/local/bin`; skipped when the version matches.
   - Users: system user `nqptp`; system user `stereo` with supplementary group `audio`.
   - `uv sync --frozen --no-dev` in the software directory (Python goes to the shared `UV_PYTHON_INSTALL_DIR`).
   - `.env`: copy `.env.example` if absent; `root:stereo`, mode 640.
   - Avahi: in `/etc/avahi/avahi-daemon.conf` set `use-ipv6=no` and `allow-interfaces=` every non-loopback NIC present (re-run after adding NICs).
   - `/etc/systemd/resolved.conf.d/90-stereo.conf`: `MulticastDNS=no`, `LLMNR=no`.
   - `/etc/sysctl.d/90-stereo-ipv6.conf`: IPv6 off on all/default; applied with `sysctl --system` unless `--no-systemd`.
   - Units: `stereo.service` rendered to `/etc/systemd/system/`, `nqptp-override.conf` to `/etc/systemd/system/nqptp.service.d/override.conf`.
   - Unless `--no-systemd`: `daemon-reload`, `enable --now dbus avahi-daemon nqptp`, `restart nqptp` (picks up a rebuilt binary), `enable stereo`; start/restart `stereo` only when `.env` was already there, else print "fill in .env, then systemctl start stereo".
   - Ends by printing both version strings and the next step (`stereo doctor`).

6. **`proxmox/create-container.sh`** (host side, bash): `--ctid N --ip A.B.C.D/24 --gw A.B.C.D [--extra-nics N] [--bridge vmbr0] [--storage local-lvm] [--template <volid>] [--hostname stereo]`.
   - Finds (or `pveam download`s) the newest `debian-13-standard` template.
   - Adds `root:29:1` to `/etc/subgid` if missing.
   - `pct create` unprivileged, `nesting=1`, `onboot=1`, net0 with `gw`, plus `--extra-nics` NICs eth1..ethN on consecutive addresses after `--ip` (no gateway).
   - Appends the `/dev/snd` bind, `c 116:* rwm` and the gid-29 idmap lines to `/etc/pve/lxc/<ctid>.conf`.
   - Starts the container; with extra NICs, writes `/etc/sysctl.d/90-stereo-multihome.conf` (arp_ignore, arp_announce, rp_filter) inside it via `pct exec`.
   - Refuses to run if the CTID exists; prints the next steps.

7. **`stereo_v2/software/README.md`**: what's in the directory; L1 bring-up: prerequisites (HA MQTT integration, `stereo` HA user + token, smart plug entity), flash `esphome/stereo-ir-thin.yaml` (ESPHome upgrade on the Mac; first flash over OTA from the old firmware), host steps (USB autosuspend off, `create-container.sh`), container steps (`apt install git`, clone into `/opt`, `install.sh`, fill `.env`, `systemctl start stereo`, `stereo doctor`), updates, dev workflow (`uv run stereo run --dev` with `ir.transport = "fake"`, checks), and the install test command.

8. **`tests/install/install_test.sh`**: the manual install test. On the host it runs `debian:trixie` (override with `INSTALL_TEST_IMAGE`) under Docker with host networking and the repo mounted read-only, copies the repo to `/opt/stereo-repo` inside, and runs itself with `--inside`. Inside: `install.sh --no-systemd`; asserts `shairport-sync -V` contains `5.6.3`, `AirPlay2`, `smi11` and `nqptp -V` contains `1.2.9`, `smi11`; starts dbus, avahi-daemon and nqptp by hand; renders the Option 1 configs for its two targets with `stereo.receivers.shairport_conf.render` (address = the container's IP), runs both with `-o dummy` (CLI overrides the ALSA backend); asserts both are still running after a few seconds, listen on their ports (7000, 7002) and have created their metadata FIFOs; runs `stereo --help` as the `stereo` user through the installed venv. Exits non-zero with a message on the first failure.

## Tests

- `tests/test_firmware.py`:
  - `test_send_raw_action_matches_transport`: the `send_raw` variables in `stereo-ir-thin.yaml` (names and ESPHome types) equal `SEND_RAW_ARGS` (`int[]` ↔ `INT_ARRAY`, `int` ↔ `INT`).
  - `test_transmitter_is_blocking`: `non_blocking: false` under `remote_transmitter`, and the action ends with `api.respond`.
  - `test_no_web_server`: no `web_server:` key.
  - `test_device_name_matches_config`: `esphome: name:` equals `ir.expected_name` in `config/common.toml`.
  - `test_legacy_captures_kept`: the Pronto captures in the thin config equal those in `tests/fixtures/stereo_ir_pronto.yaml` (the codec's golden source).
- `tests/test_install.py`:
  - `test_pinned_versions_match_doctor`: `NQPTP_VERSION` / `SHAIRPORT_VERSION` in `install.sh` equal `doctor.NQPTP_VERSION` / `SHAIRPORT_VERSION`.
  - `test_scripts_parse`: `bash -n` on `install.sh`, `proxmox/create-container.sh`, `tests/install/install_test.sh`.
  - `test_service_unit_matches_app`: `stereo.service` has `StateDirectory=stereo`, `RuntimeDirectory=stereo`, `Requires=nqptp.service`, `User=stereo`, runs `stereo run`, and `@SOFTWARE_DIR@` is the only placeholder besides `@UV@`.
- Manual (not pytest): `esphome config esphome/stereo-ir-thin.yaml` on the current ESPHome release; `tests/install/install_test.sh` in `debian:trixie`.
