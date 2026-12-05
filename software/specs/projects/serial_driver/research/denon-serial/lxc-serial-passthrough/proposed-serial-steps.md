# Proposed `--serial` for `proxmox/create-container.sh`, compared with `--lirc`

This is a proposal, not tested on the host. The mechanisms behind each choice are sourced in
[passthrough-mechanisms.md](./passthrough-mechanisms.md) and [host-setup.md](./host-setup.md).

## What the repo does today

| | USB DACs (`/dev/snd`) | MCE IR (`--lirc`) |
|---|---|---|
| Host prep | none | `irtx/deploy/host/install-host.sh`: `modules-load.d/mceusb.conf`, `70-irtx-mce.rules` (`SYMLINK+="lirc-mce", MODE="0666"`), `udevadm trigger` |
| LXC lines | `lxc.cgroup2.devices.allow: c 116:* rwm` + `lxc.mount.entry: /dev/snd dev/snd none bind,optional,create=dir` | `irtx/deploy/lxc/lirc-passthrough.sh CTID`: `c <major>:* rwm` + `lxc.mount.entry: /dev/lirc-mce dev/lirc-mce none bind,optional,create=file`, inserted before any snapshot section |
| Ownership | idmap hole: `/etc/subgid root:29:1`, `g 0 100000 29 / g 29 29 1 / g 30 100030 65506` | world-writable node on host (`0666`) |
| Replug | the `/dev/snd` directory bind shows new nodes (as the script header says, "survives replug and card renumbering") | "restart the container" (README) |
| Container | `usermod -a -G audio stereo`, `SupplementaryGroups=audio` | nothing extra (0666) |

The `--lirc` single-file bind fails on replug because of the kernel's devtmpfs reset (the
container's node becomes mode `0000` root:root), as explained in
[passthrough-mechanisms.md § B](./passthrough-mechanisms.md#why-it-breaks-on-unplug-devtmpfs-zeroes-the-node).
`/dev/snd` survives because it binds a directory. The serial port can get the same property by
binding a directory too, but ttyUSB nodes sit at the top of `/dev`, so a host-owned directory has to
hold the node.

## Recommendation: host-maintained node, directory bind (option C)

This meets the three properties the stereo container needs:
1. **The container (AirPlay etc.) starts even with the adapter unplugged.** This rules out `devN`,
   which refuses to start the container: `Device ... does not exist`.
2. **Unplug/replug, and a changed `ttyUSBn`, need no container restart.** This rules out the
   `--lirc`-style file bind.
3. **The container's `dialout` group owns it, with no `0666` and no idmap change.**

### Files (suggested home: `stereo_v2/software/proxmox/serial/`, mirroring `irtx/deploy/`)

`host/udev/70-stereo-denon-serial.rules` (installed with the serial filled in):

```
# FTDI FT232R USB-TTL wired to the Denon AVR-888's CX901 header (UART1, 9600 8N1).
# Stable /dev/denon-serial; keep ModemManager off it; refresh the container's node.
ACTION=="remove", GOTO="stereo_denon_serial_end"
SUBSYSTEM=="tty", KERNEL=="ttyUSB[0-9]*", \
  ATTRS{idVendor}=="0403", ATTRS{idProduct}=="6001", ATTRS{serial}=="@SERIAL@", \
  SYMLINK+="denon-serial", ENV{ID_MM_DEVICE_IGNORE}="1", \
  TAG+="systemd", ENV{SYSTEMD_WANTS}+="stereo-denon-serial-node.service"
LABEL="stereo_denon_serial_end"
```

`host/systemd/stereo-denon-serial-node.service`:

```
[Unit]
Description=stereo: container device node for the Denon serial adapter

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/stereo-denon-serial-node
```

`host/stereo-denon-serial-node` (installed to `/usr/local/sbin/`):

```bash
#!/usr/bin/env bash
# (Re)create /var/lib/stereo-serial/denon-serial with the adapter's current major:minor, owned by
# the stereo container's root:dialout. Host ids 100000/100020 are container 0/20 under the stereo
# idmap (lxc.idmap u 0 100000 65536 / g 0 100000 29). Not under /dev (devtmpfs zeroes removed
# nodes) and not under /run (nodev). Idempotent; run by udev via systemd on every plug.
set -euo pipefail
dir=/var/lib/stereo-serial
node=$(readlink -f /dev/denon-serial) || exit 0
[[ -c $node ]] || exit 0
major=$((16#$(stat -c %t "$node"))) minor=$((16#$(stat -c %T "$node")))
install -d -m 0755 "$dir"
tmp="$dir/.denon-serial.new"
rm -f "$tmp"
mknod -m 0660 "$tmp" c "$major" "$minor"
chown 100000:100020 "$tmp"
mv -f "$tmp" "$dir/denon-serial"
```

Why a systemd service rather than `RUN+=`: [udev(7)](https://github.com/systemd/systemd/blob/v257/man/udev.xml)
allows short `RUN` programs, and `mknod` is inside udevd's seccomp set
(`@system-service` ⊃ `@file-system` ⊃ `mknod`, [seccomp-util.c](https://github.com/systemd/systemd/blob/v257/src/shared/seccomp-util.c)).
But coldplug runs before `sysinit.target`, and the root filesystem may not be writable yet then.
A unit pulled in with `SYSTEMD_WANTS` gets default dependencies (after local filesystems) and runs
again every time the device unit becomes active ([systemd.device(5)](https://www.freedesktop.org/software/systemd/man/latest/systemd.device.html):
"These properties may be used to activate arbitrary units when a specific device becomes available";
"systemd will only act on Wants= dependencies when a device first becomes active"). A replug
re-activates the device unit, so the service runs again. Whether it re-runs after a replug is my
reading of that text, not something I tested.

`host/install-host.sh` (like `irtx/deploy/host/install-host.sh`):
1. Find the serial: with `--serial-number X`, use it. Otherwise take exactly one `0403:6001`
   `ttyUSB*` and read `udevadm info -q property -n "$tty" | sed -n 's/^ID_SERIAL_SHORT=//p'`.
   Die if there are none or several. Warn if the serial is `A50285BI`/`00000000` (common on clone
   chips; fine with one adapter).
2. Install the rule (with `@SERIAL@` filled in), the script and the unit, then run
   `systemctl daemon-reload`, `udevadm control --reload` and
   `udevadm trigger --subsystem-match=tty --action=add`, then `udevadm settle`.
3. Warn if `modemmanager` or `brltty` is installed (`dpkg -s`), or if `/proc/cmdline` has
   `console=ttyUSB`.
4. Show `ls -l /dev/denon-serial /var/lib/stereo-serial/denon-serial`.

`lxc/serial-passthrough.sh CTID` (same `add_line` helper as `lirc-passthrough.sh`, so lines go
before any snapshot section):

```
lxc.cgroup2.devices.allow: c 188:* rwm
lxc.mount.entry: /var/lib/stereo-serial dev/stereo-serial none bind,optional,create=dir
```

The `devices.allow` line keeps the repo's pattern and is required for a privileged container. On
Proxmox unprivileged containers the device cgroup is already allow-all ("deny-list") and the line
is ignored (see [passthrough-mechanisms.md](./passthrough-mechanisms.md#the-cgroup-line-is-a-no-op-on-proxmox-unprivileged-containers)).
Major 188 is fixed for usb-serial, unlike the dynamic lirc major.

### `create-container.sh` changes

- Parse `--serial` like `--lirc` (`serial=1`). Pass through `--serial-number X` if given.
- Before `pct create`: run `proxmox/serial/host/install-host.sh`. Unlike `--lirc`, **do not die if
  the adapter is absent**: option C works if it is plugged in later. Without a serial number or a
  plugged-in adapter, though, the rule has nothing to match, so either require one of the two or
  fall back to matching `idVendor`/`idProduct` only, with a warning.
- After the idmap heredoc: run `proxmox/serial/lxc/serial-passthrough.sh "$ctid"`.
- No idmap change: container gid 20 is already host 100020 under `g 0 100000 29`. The script's
  hardcoded `100020` depends on that map. Document it next to the idmap lines.
- Help text: "`--serial` sets up the FTDI USB-TTL for the Denon serial driver: udev symlink
  `/dev/denon-serial` on the host and a container node at `/dev/stereo-serial/denon-serial` that
  survives replug. For an existing container, run `serial/host/install-host.sh`, then
  `serial/lxc/serial-passthrough.sh CTID` and `pct reboot CTID` (once)."

### Container side

- `install.sh` `create_users`: `usermod -a -G audio,dialout stereo`.
- `systemd/stereo.service`: `SupplementaryGroups=audio dialout`.
- Config default for the serial driver: `/dev/stereo-serial/denon-serial`.
- `stereo doctor`: check that the node exists, is a char device with major 188, and is
  readable and writable by `stereo` (`runuser -u stereo -- test -r ... -a -w ...`), and that
  `open()` succeeds.

### What the serial driver must do (for the driver spec; one line each)

- Close the fd as soon as reads return EOF/EIO or writes fail (the kernel hangs up the tty on
  unplug). Then reopen the **path** with backoff. With option C, the reopen picks up the new node
  even if the minor changed.
- Treat an open error on an existing node (no device behind that number) as "adapter unplugged",
  not as a configuration error. This is my inference from `chrdev_open`/`tty_open` returning an
  error when no device has that number; I have not tested the exact errno.

## Alternatives, if option C's extra host script is unwanted

**B, the `--lirc` pattern exactly:** rule `SYMLINK+="denon-serial", GROUP="100020", MODE="0660"`
(or `MODE="0666"` like LIRC), with
`lxc.mount.entry: /dev/denon-serial dev/denon-serial none bind,optional,create=file`.
Simplest and consistent with the repo, but **every replug needs `pct reboot CTID`**. Good enough if
the cable is soldered in and never touched.

**A, stock Proxmox `devN`:** `pct set CTID --dev0 /dev/denon-serial,gid=20,mode=0660`. This is
clean, visible in the GUI, and gets idmap-aware ownership with no host rule beyond the symlink. A
replug that gets the same `ttyUSBn` should keep working (Proxmox's node is not on devtmpfs). But
**the whole container fails to start if the adapter is unplugged**, and a changed minor needs a
restart.

Follow-up outside this subtopic: the same directory-of-nodes pattern would remove LIRC's
restart-after-replug too.
