# irtx deploy: Proxmox host, LXC, container

Hardware: Philips eHome MCE transceiver OVU4003/00 (USB `0471:0815`, kernel driver `mceusb`),
plugged into the Proxmox host. No `lircd`: irtx writes to the LIRC device directly.

For a new stereo container, `proxmox/create-container.sh --lirc` (in `stereo_v2/software`) runs steps 1 and 2.

## 1. Host (once)

```sh
./deploy/host/install-host.sh
```

Installs `modules-load.d/mceusb.conf` (load `mceusb` at boot) and `udev/70-irtx-mce.rules`
(stable `/dev/lirc-mce` symlink, mode 0666 for the unprivileged container), then reloads udev.
Check: `ls -l /dev/lirc-mce` points at a `/dev/lircN` character device.

## 2. LXC passthrough (host, once per container)

```sh
./deploy/lxc/lirc-passthrough.sh <CTID>      # optional 2nd arg: device, default /dev/lirc-mce
pct reboot <CTID>
```

Adds to `/etc/pve/lxc/<CTID>.conf`:

```
lxc.cgroup2.devices.allow: c <lirc major>:* rwm
lxc.mount.entry: /dev/lirc-mce dev/lirc-mce none bind,optional,create=file
```

The bind mount captures the device node at container start: after unplugging/replugging the
transceiver, restart the container. Re-run the script if a kernel update changes the lirc major.

## 3. Container

```sh
./deploy/container/setup.sh     # installs v4l-utils (ir-ctl); stereo's install.sh already does
uv run irtx doctor              # or `irtx doctor` where stereo's install.sh ran
```

Manual checks with `ir-ctl` (independent of irtx):

```sh
ir-ctl -d /dev/lirc-mce --features
ir-ctl -d /dev/lirc-mce --carrier 38000 --emitters 1,2 --send <file of +pulse -space lines>
```
