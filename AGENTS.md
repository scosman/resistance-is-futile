# Agent guide: stereo_v2

How an agent works on this project and manages the live stereo. For what the system is, read `README.md`; for the service, `software/README.md`; for the specs, `software/specs/projects/`.

## Boundaries

- **Container 120 only.** The live service runs in Proxmox LXC container 120 (`192.168.1.37`). Do not SSH to the Proxmox host (`cellar`) or any other machine. For a host step (`pct …`, udev, USB passthrough), give the user the exact commands and ask them to run them.
- **Home Assistant, Homebridge, HomeKit: the user makes the changes.** You can read state that the user gives you (a Homebridge JSON Config copy, an HA diagnostics download). Compare it with the repo before you change or delete anything.
- **Ask before you deploy or restart.** The user often listens to the stereo; a restart stops the music. "Push" does not mean "deploy".
- **Group the hardware checks.** Some checks need a person at the amp (basement). Do those first and together. Tell the user when they can leave.

## Reach the container

From the Mac (run SSH outside the sandbox):

```sh
ssh -o BatchMode=yes root@192.168.1.37 '<command>'
```

| What | Where / value |
| --- | --- |
| Repo checkout | `/opt/scosman-home` (tracks `main`; a branch only during a live test, see Branches) |
| Service | `stereo.service`, runs as user `stereo`, `uv run --frozen --no-sync stereo run` |
| Config | `STEREO_CONFIG` in `.env` → `config/live.toml` (includes `option1.toml`, `common.toml`) |
| Secrets | `/opt/scosman-home/stereo_v2/software/.env`: `MQTT_USERNAME`, `MQTT_PASSWORD`, `HA_TOKEN`, `HOMEBRIDGE_TOKEN`. Do not print the values. |
| Serial device | `/dev/stereo-serial/denon-serial` (FTDI on the amp's CX901 UART) |
| Home Assistant / MQTT | `192.168.1.31` |
| Homebridge UI / REST | `http://192.168.1.28:8581` (the outdoor plug) |

## Look at the live system

```sh
stereo status | grep -v httpx      # what the service believes: zones, levels, inputs, last nightly reset
stereo doctor                      # every dependency; non-zero exit if a check fails
journalctl -u stereo --since "-10min" --no-pager -o short-precise \
  | grep -vE "httpx|realtime|metadata buffer|stream type|output format|source format"
```

- The service logs its own power commands at INFO ("sending PWON", "settle", "sending PWSTANDBY"); a change made at the amp shows as "… at the amp".
- The nightly job runs at 04:00. `stereo status` shows the last nightly reset.
- To watch live while the user tests: `timeout 60 journalctl -u stereo -f -n 0 --no-pager -o short-precise | grep --line-buffered -vE "httpx|realtime|metadata buffer"`.

## Deploy (after the user says yes)

```sh
cd /opt/scosman-home && git pull --ff-only && systemctl restart stereo
cd stereo_v2/software && stereo doctor
```

- Run `./install.sh` (in `stereo_v2/software`) when it changed (pins, units, settings). It skips work already done.
- After a deploy, check `stereo doctor` and the journal for `WARN`, `ERROR` or `Traceback`.
- If only docs changed, a pull is enough: no restart.

### Branches

The container tracks `main`. To test a change live before it merges, you can deploy a branch:

```sh
cd /opt/scosman-home && git fetch origin && git checkout -B <branch> origin/<branch> && systemctl restart stereo
```

- A branch deploy is for the test only. After the test, always put the container back on `main`: preferably with the change merged (`git checkout main && git pull --ff-only && git branch -D <branch>`). If the change failed, go back to `main` without it, and restart.
- Do not leave the container on a branch for a long time. Tell the user when it is on a branch and why.
- If `main` then has the same code as the tested branch, no restart is necessary.

## Talk to the amp directly

The service holds the serial port. The bench tools refuse to run while it is active (`--force` exists, but two writers on one port give wrong state). Stop the service, run the tool as the `stereo` user, start the service again:

```sh
systemctl stop stereo
runuser -u stereo -- stereo serial send "MS?"      # also: listen, query, set, test-volume, test-power
systemctl start stereo
```

- `proxmox/serial/l0.sh` does the same with no project code: `DEV=/dev/stereo-serial/denon-serial ./l0.sh query` (also stop the service first).
- **Safety:** do not set a level above -30 dB (`MV50` / `Z250`) unless the user asks. The tools refuse it.
- **Amp behaviour (measured):** it answers queries in standby and from about 0.02 s after `PWON`, but ignores sets until about 6.1 s after `PWON` (the service waits 6.5 s). A set to the current level is never echoed.
- After a bench change, the user can press "Fix stereo volume" in HA, or you restart the service, so the service reads the amp again.

## Develop and test on the Mac

```sh
cd stereo_v2/software
uv run ruff check src tests && uv run ruff format --check src tests
uv run pytest --deselect tests/receivers/test_metadata_reader.py::test_open_replaces_a_stale_file_and_close_releases \
  --ignore tests/test_doctor.py
```

- The two excluded tests fail on macOS for environment reasons only (no `runuser` / `stereo` user, no `/proc/self/fd`).
- `irtx/`: two `tests/test_lirc_device.py` tests fail on macOS (different `ioctl` error text).
- There is no type checker.
- Do not change the IR driver's behaviour (`amp.driver = "ir"`). It is the unmaintained rollback.
