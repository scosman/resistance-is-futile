# stereo

The `stereo` service: AirPlay 2 receivers (shairport-sync) for the Denon AVR-888 and the outdoor amp, with the Denon driven over its serial port (an FTDI USB-TTL adapter on the amp's UART header; `amp.driver = "serial"`, the default, live since 2026-12-05) or over IR (an MCE USB IR transceiver on the Proxmox host; `amp.driver = "ir"`, the rollback), and the outdoor amp switched by a TP-Link smart plug in Homebridge. Specs: [`specs/projects/ir_poc/`](specs/projects/ir_poc/), [`specs/projects/serial_driver/`](specs/projects/serial_driver/), [`specs/projects/all_speakers_denon/`](specs/projects/all_speakers_denon/) (the outdoor speakers on the Denon's Zone 2, replacing the outdoor amp and plug: `config/all_denon.toml`, below).

| Path | What |
| --- | --- |
| `src/stereo/` | The service and CLI (`stereo run`, `status`, `doctor`, `ir ...`, `serial ...`) |
| `config/` | `option1.toml` (one "Stereo" target for both zones; `live.toml` includes it), `all_denon.toml` (all speakers on the Denon: "Stereo" on main, "Outdoor Speakers" on Zone 2), shared `common.toml` |
| `.env.example` | Secrets template; `install.sh` copies it to the git-ignored `.env` |
| `install.sh` | In-container installer (idempotent) |
| `systemd/` | `stereo.service` and the `nqptp` drop-in, installed by `install.sh` |
| `proxmox/create-container.sh` | Creates the container on the Proxmox host |
| `proxmox/serial/` | Host udev rule and container passthrough for the Denon serial adapter (`create-container.sh --serial`) |
| `irtx/` | The LIRC (MCE USB) transmitter package `stereo` uses for `ir.transport = "lirc"`, with its own checks; `irtx/deploy/` sets up the host and the container passthrough |
| `TEST_RESULTS.md` | Live-stage findings and measured values (transmitter paths, limits, timings) |
| `BACKLOG.md` | Enhancements and known minor issues, not scheduled |
| `tests/` | `uv run pytest`; `tests/install/install_test.sh` is the slow Docker install test |

## Bring-up (live stage L1)

### 1. Home Assistant (once)

- Enable the MQTT integration for the Mosquitto broker app, if HA hasn't already offered it.
- Create a local HA user `stereo`. Mosquitto accepts HA users, so its username and password are the MQTT login.

### 1b. Homebridge (once, after step 3)

The outdoor plug is switched through the Homebridge UI's REST API (`homebridge.url`). Its tokens last `sessionTimeout` (25 years on this Homebridge). Make one in the container, typing the Homebridge login, so the token only goes into `.env`:

```sh
cd /opt/scosman-home/stereo_v2/software
sed -i '/^HOMEBRIDGE_TOKEN=/d' .env
read -r -p 'Homebridge user: ' HB_U; read -r -s -p 'Homebridge password: ' HB_P; echo
HB_U="$HB_U" HB_P="$HB_P" python3 - >> .env <<'EOF'
import json, os, sys, urllib.request
req = urllib.request.Request("http://192.168.1.28:8581/api/auth/login",
    data=json.dumps({"username": os.environ["HB_U"], "password": os.environ["HB_P"]}).encode(),
    headers={"Content-Type": "application/json"})
r = json.load(urllib.request.urlopen(req))
print(f"HOMEBRIDGE_TOKEN={r['access_token']}")
print(f"ok, expires in {r['expires_in']} s", file=sys.stderr)
EOF
unset HB_U HB_P
```

Then find the plug's `uniqueId` for `plug_accessory` in the config (lists every accessory with an `On` switch):

```sh
set -a && . ./.env && set +a && curl -s -H "Authorization: Bearer $HOMEBRIDGE_TOKEN" http://192.168.1.28:8581/api/accessories \
  | python3 -c 'import json,sys; [print(a["uniqueId"], a.get("serviceName")) for a in json.load(sys.stdin) if any(c.get("type") == "On" for c in a.get("serviceCharacteristics", []))]'
```

The shipped default is the serial driver (section 5). The IR steps below (the USB IR transceiver, `ir.transport = "lirc"`) are for an IR install or the rollback (`amp.driver = "ir"`).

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

Then fill in `/opt/scosman-home/stereo_v2/software/.env` (MQTT login, `STEREO_CONFIG`; `HOMEBRIDGE_TOKEN` is step 1b) and:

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

The ESP32 IR blaster is out (see `BACKLOG.md`); the `esphome` transport code stays, unused.

L2 (IR timing and settle tests, AirPlay checks) and L3 (final config, cutover) are in [`implementation_plan.md`](specs/projects/ir_poc/implementation_plan.md).

### 5. Serial adapter (`amp.driver = "serial"`)

The serial driver talks to the Denon's UART (CX901 header, 9600 8N1, 5 V TTL) through an FTDI FT232R USB-TTL adapter (`lsusb -d 0403:6001`) plugged into the host. Only ground and the amp's TX/RX pins are wired (the adapter's TX through 1 kΩ); the adapter's VCC stays unconnected. Wiring and pin numbers: [`../PLAN.md`](../PLAN.md). The full live checklist (L0 to L3) is [`live_runbook.md`](specs/projects/serial_driver/live_runbook.md).

**L0, before any project code** (case open; on the host or a Mac on the bench; find the pins, then listen, then queries only). [`proxmox/serial/l0.sh`](proxmox/serial/l0.sh) opens and configures the port on every call (bash, `stty`, `od`, `perl`; Linux or macOS):

```sh
./proxmox/serial/l0.sh find         # device and the adapter's USB serial number
./proxmox/serial/l0.sh listen 20    # turn the knob: expect lines like "M V 4 5 5 \r"
./proxmox/serial/l0.sh query        # PW? ZM? MV? SI? Z2? MU? and each reply
```

No lines on either pin, or no replies after swapping TX/RX once: stop and stay on IR. The runbook has the set, standby/wake and settle steps.

**Host setup and passthrough.** For a new container add `--serial` to `create-container.sh` (with `--serial-number X` if the adapter isn't plugged in yet). For the existing one, from the directory `proxmox/` was copied to:

```sh
./proxmox/serial/host/install-host.sh          # udev symlink /dev/denon-serial, node refresh on every plug
./proxmox/serial/lxc/serial-passthrough.sh 120 && pct reboot 120
```

The container sees the adapter at `/dev/stereo-serial/denon-serial` (owned by its root:dialout). Unplugging and replugging needs no container restart; the container also starts without the adapter. Details: [`proxmox/serial/README.md`](proxmox/serial/README.md).

**In the container**, re-run `install.sh` (adds `stereo` to `dialout`; the unit gets `SupplementaryGroups=audio dialout`), then with the service stopped, or still on IR:

```sh
runuser -u stereo -- stereo serial query                 # the amp's state, as the service reads it
runuser -u stereo -- stereo serial listen --seconds 20   # every line the amp sends; sends nothing
stereo serial send 'PW?'                                 # one raw command (CR appended)
stereo serial set main -40                               # one exact level, with the time to the amp's echo
stereo serial test-power                                 # from standby: wake, measure the settle, standby
stereo serial test-volume --zone both                    # jumps -50, -40, -60, -45 dB per zone; check the display
```

The tools read `[amp.serial]` whatever `amp.driver` says. They refuse to run while `stereo.service` is active only under `amp.driver = "serial"` (the service holds the port), unless `--force`. Levels are never sent above a zone's cap, and the test patterns stay at or below -30 dB unless `--allow-above`.

The shipped default is `amp.driver = "serial"` (since 2026-12-05). To switch, set `amp.driver` in the config the service uses (`STEREO_CONFIG`), `systemctl restart stereo`, and run `stereo doctor`: under serial it checks the device node, the `stereo` user's access, that the port opens and that the amp answers `PW?` (a warning, not a failure, when it doesn't; L2 found the amp answers in standby too: [`backlog.md`](specs/projects/serial_driver/backlog.md)), and skips the IR checks. Back to IR: set `"ir"`, plug in the transceiver, `pct reboot 120` (its node is captured at container start).

## All speakers on the Denon (`config/all_denon.toml`)

The Denon powers all three speaker pairs: JBLs on Front L/R (Speaker B), the kitchen on Surround L/R, the outdoor speakers on the SB terminals as Zone 2 (Amp Assign = ZONE2). Speaker A/B and Amp Assign are set once in the amp's menu. Spec: [`specs/projects/all_speakers_denon/`](specs/projects/all_speakers_denon/); live test: its [`live_runbook.md`](specs/projects/all_speakers_denon/live_runbook.md).

- **Audio paths.** "Stereo" (port 7000) plays on the X-Fi **optical** out (`hw:CARD=HD,DEV=1`) to the Denon's DVD input and drives main only. "Outdoor Speakers" (port 7002) plays on the X-Fi **analog** out (`hw:CARD=HD,DEV=0`) to CD and drives Zone 2 (Zone 2 takes no digital signal). Both play at once, independently. Outdoor starts and stops Zone 2 like any target (standby after `standby_delay_s`); its AirPlay volume sets Zone 2 through the Zone 2 curve (cap -12 dB).
- **Kitchen Speakers switch** (`[amp.surround]`): main's surround mode, `kitchen_on = "7CH STEREO"` (JBLs + kitchen; the amp runs and reports it as `5CH STEREO`) or `kitchen_off = "STEREO"` (JBLs only). Same session rules as before (AirPlay session or record player on/off turns it back on). The mode is sent only while main is on and only where the amp reports another mode; after every input change and power-on the service reads it (`MS?`), since the amp keeps one mode per input. Before main goes to standby it sets `kitchen_on` again (the park mode), so the next power-on has no mode change. A mode changed at the amp (remote) is shown in HA but not undone until the service's next edge. Without `[amp.surround]` (`option1.toml`) the switch gates Zone 2, as before.
- **Amp settings and Fix.** `[amp.surround.modes."<MODE>"]` holds each mode's channel levels (`levels_db`, e.g. the kitchen trim `SL = -6.0`) and Room EQ. Only **Fix** ("Fix stereo volume", main on) sends them: the other mode's first, then the desired mode's, each value only where the amp differs, ending in the desired mode (two short audio gaps when the mode has to change). Main off: skipped ("amp settings need main on").
- **Tuning (D6).** Stop the service, play a record (Phono), and set the mode and trim by hand: `runuser -u stereo -- stereo serial send "MS7CH STEREO"`, `send "CVSL 44"` (-6 dB; `CV<ch> <50 + dB>`, a trailing `5` for a half step: `445` = -5.5), `send "CV?"`, `send "PSROOM EQ: ?"` / `send "PSROOM EQ:OFF"`. Levels are kept per mode, not per input. Put the final values into `all_denon.toml` and start the service.
- **Home Assistant.** "Main surround mode" (`sensor.stereo_main_surround`) shows the mode the amp reports. **"Outdoor volume"** (`number.stereo_outdoor_volume`, 0–100 %) sets the Zone 2 level like "Volume" sets main's: sent at once while "Outdoor Speakers" has Zone 2, the next outdoor AirPlay volume change takes over, nothing is sent while Zone 2 is off. It exists only when Zone 2 has its own target (not with `option1.toml`). There is no outdoor switch: outdoor on/off is AirPlay.
- **Journal.** `surround mode` (`mode`, `reason`: `switch`, `input`, `power-on`, `park`, `fix`) when a mode is sent; `amp settings` (`mode`, `sent`) per mode in Fix; `set not confirmed` / `channel level not confirmed` / `room eq not confirmed` warnings. `stereo serial query` and the `amp state read` line show main's mode (`main=on,dvd,-40.0dB,5CH STEREO`).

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

For the serial driver, a model amp runs in-process with `device = "fake"` (it starts in standby):

```toml
# .state/dev-serial.toml
include = "../config/option1.toml"

[amp]
driver = "serial"

[amp.serial]
device = "fake"
```

```sh
uv run stereo run --dev --config .state/dev-serial.toml
uv run stereo serial test-power --device fake
```

Without shairport-sync installed the receivers log errors and retry; everything else runs.

Install test (Docker; builds from source, so it takes several minutes):

```sh
tests/install/install_test.sh
```
