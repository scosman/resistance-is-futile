# stereo

The `stereo` service: AirPlay 2 receivers (shairport-sync) for the Denon AVR-888 and the outdoor amp, with the Denon driven over IR (through an MCE USB IR transceiver on the Proxmox host, or a thin ESP32 transmitter; `ir.transport` in the config picks one) and the outdoor amp switched by a Home Assistant smart plug. Spec: [`specs/projects/ir_poc/`](specs/projects/ir_poc/).

| Path | What |
| --- | --- |
| `src/stereo/` | The service and CLI (`stereo run`, `status`, `doctor`, `ir ...`) |
| `config/` | `option1.toml` (one "Stereo" target for both zones), `option2.toml` (one target per zone), shared `common.toml` |
| `.env.example` | Secrets template; `install.sh` copies it to the git-ignored `.env` |
| `install.sh` | In-container installer (idempotent) |
| `systemd/` | `stereo.service` and the `nqptp` drop-in, installed by `install.sh` |
| `proxmox/create-container.sh` | Creates the container on the Proxmox host |
| `irtx/` | The LIRC (MCE USB) transmitter package `stereo` uses for `ir.transport = "lirc"`, with its own checks; `irtx/deploy/` sets up the host and the container passthrough |
| `../../esphome/stereo-ir-thin.yaml` | Firmware for the ESP32 IR transmitter |
| `TEST_RESULTS.md` | Live-stage findings and measured values (transmitter paths, limits, timings) |
| `BACKLOG.md` | Enhancements and known minor issues, not scheduled |
| `tests/` | `uv run pytest`; `tests/install/install_test.sh` is the slow Docker install test |

## Bring-up (live stage L1)

### 1. Home Assistant (once)

- Enable the MQTT integration for the Mosquitto broker app, if HA hasn't already offered it.
- Create a local HA user `stereo`. Mosquitto accepts HA users, so its username and password are the MQTT login. Log in as it once and create a long-lived access token (profile, Security).
- Check the outdoor smart plug's entity ID matches `plug_entity` in the config (`switch.outdoor_amp`).

The USB IR transceiver (`ir.transport = "lirc"`, the shipped default) is brought up and tested first; the ESP32 comes after it (step 5).

### 2. Proxmox host

- The X-Fi HD and the outdoor DAC each go on their own USB port. If a DAC doesn't show up in `cat /proc/asound/cards`, add `usbcore.autosuspend=-1` to the kernel command line (a 2017 MacBook Pro on kernel 6.17 needed it for USB devices to enumerate).
- Check the DACs' ALSA card IDs with `cat /proc/asound/cards`. The config addresses them by ID: `CARD=HD` (X-Fi) and `CARD=OUTDOOR`. Either change `output` in the config to the real ID, or pin the ID on the host (`snd-usb-audio` `id=` option, or a udev rule).
- Plug the MCE USB IR transceiver (Philips OVU4003, `lsusb -d 0471:0815`) into the host. Its emitter goes into the Denon's REMOTE CONTROL IN (3.5 mm cable) or, as the fallback, an emitter LED over the front IR window.
- Copy `proxmox/` and `irtx/deploy/` to the host, keeping their layout, and run the container script with `--lirc`. From `stereo_v2/software` on the Mac:

  ```sh
  rsync -aR proxmox irtx/deploy root@cellar:stereo/
  ssh root@cellar stereo/proxmox/create-container.sh --ctid 120 --ip 192.168.1.37/24 --gw 192.168.1.1 --lirc
  ```

  This uses the address in `config/common.toml` (`network.address`). For network layout B, add `--extra-nics N`; see `--help`. `--lirc` runs `irtx/deploy/host/install-host.sh` (loads `mceusb` at boot, udev symlink `/dev/lirc-mce`) and passes `/dev/lirc-mce` into the container (`irtx/deploy/lxc/lirc-passthrough.sh`). For a container created without it, run those two scripts by hand and `pct reboot 120`. The device node is captured at container start: after replugging the transceiver, restart the container.

### 3. In the container

```sh
pct enter 120
apt-get update && apt-get install -y git
git clone https://github.com/scosman/scosman-home /opt/scosman-home
/opt/scosman-home/stereo_v2/software/install.sh
```

The clone must be world-readable (`/opt` is), because the service runs as the `stereo` user.

The repo is private: when `git clone` asks, give your GitHub username and a read-only fine-grained personal access token as the password. Run `git config --global credential.helper store` first so later `git pull`s reuse it.

`install.sh` builds NQPTP 1.2.9 and shairport-sync 5.6.3 from source, which takes a few minutes the first time.

Then fill in `/opt/scosman-home/stereo_v2/software/.env` (MQTT login, HA token, `STEREO_CONFIG`) and:

```sh
systemctl start stereo
stereo doctor                    # repeat until everything is ok (LIRC device, driver, permissions, emitters)
journalctl -u stereo -f
```

### 4. USB IR transmitter checks

With the service stopped (`systemctl stop stereo`; the IR tools refuse to run while it is active):

```sh
irtx doctor                      # device, mceusb, features; prints the capabilities
stereo ir send MAIN_VOL_UP       # through the configured transport (lirc)
irtx send-code volume_up         # irtx's own copy of the code, bypassing stereo
ir-ctl -d /dev/lirc-mce --features  # independent of irtx (v4l-utils)
```

The full list (mceusb limits, path A vs B) is L1 in [`implementation_plan.md`](specs/projects/ir_poc/implementation_plan.md); `irtx/deploy/README.md` has the device details.

### 5. ESP32 (after the USB tests)

Flash it on the Mac. The device still runs `esphome/stereo-ir.yaml` on ESPHome 2023.6. The thin config needs current ESPHome:

```sh
pip3 install -U esphome          # or: uv tool install esphome
esphome config esphome/stereo-ir-thin.yaml
esphome run esphome/stereo-ir-thin.yaml
```

`esphome run` offers OTA to 192.168.1.229. If OTA from the old firmware fails, plug the S2 mini into the Mac and pick its serial port instead. The thin firmware has no web UI. Home Assistant keeps the legacy switches and bench buttons (same device name); they are removed in L3.

The IR tools take `--transport esphome` to use it without changing the config. To run the service on it, set `ir.transport = "esphome"` in `config/common.toml` and `systemctl restart stereo`; swapping back is the same one-line change.

L2 (IR timing and settle tests on both transmitters, AirPlay checks) and L3 (choose the transmitter, final config) are in [`implementation_plan.md`](specs/projects/ir_poc/implementation_plan.md).

## Updates

```sh
cd /opt/scosman-home && git pull && systemctl restart stereo
```

The service runs `uv sync` before it starts, so dependency changes are picked up. Re-run `install.sh` when it changes (new pinned versions, units or settings); it skips the work that is already done.

## Development

```sh
uv sync
uv run ruff check . && uv run ruff format --check . && uv run pytest
```

To run the service with no hardware, make a git-ignored config that switches to the fake IR transport (a model amp that logs what it would do):

```toml
# .state/dev.toml
include = "../config/option1.toml"

[ir]
transport = "fake"
```

```sh
uv run stereo run --dev --config .state/dev.toml
uv run stereo ir test-volume --gap-ms 150 --transport fake
```

Without shairport-sync installed the receivers log errors and retry; everything else runs.

Install test (Docker; builds from source, so it takes several minutes):

```sh
tests/install/install_test.sh
```
