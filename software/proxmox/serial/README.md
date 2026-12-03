# Serial adapter: Proxmox host and LXC passthrough

Hardware: an FTDI FT232R USB-TTL adapter (USB `0403:6001`, kernel driver `ftdi_sio`), plugged
into the Proxmox host and wired to the Denon AVR-888's CX901 UART header. The stereo service
opens it in the container as `/dev/stereo-serial/denon-serial` (`amp.serial.device`).

`../create-container.sh --serial` runs steps 1 and 2 for a new container.

Before any of this, `l0.sh` is the bench check (runbook L0) on the host or a Mac: `./l0.sh find`, `listen`, `query`, `send CMD`, `settle`; each call opens and configures the port itself.

## 1. Host (once)

```sh
./host/install-host.sh                       # the one FTDI adapter plugged in
./host/install-host.sh --serial-number X     # or name it (it may be unplugged now)
```

Installs, with the adapter's USB serial filled in:

- `/etc/udev/rules.d/70-stereo-denon-serial.rules` (from `host/70-stereo-denon-serial.rules.in`):
  the `/dev/denon-serial` symlink, ModemManager told to keep off it, and on every plug
  `stereo-denon-serial-node.service`.
- `/etc/systemd/system/stereo-denon-serial-node.service`, running
  `/usr/local/sbin/stereo-denon-serial-node`: (re)creates
  `/var/lib/stereo-serial/denon-serial` with the adapter's current device number, owned by host
  `100000:100020` (the container's root:dialout) with mode 0660.

It warns if `modemmanager` or `brltty` is installed, if there is no `ftdi_sio` module, if the
kernel console is on a ttyUSB, or if the serial is one clone chips share (`A50285BI`,
`00000000`; fine while it is the only such adapter). Check:
`ls -l /dev/denon-serial /var/lib/stereo-serial/denon-serial`.

## 2. LXC passthrough (host, once per container)

```sh
./lxc/serial-passthrough.sh <CTID>
pct reboot <CTID>
```

Adds to `/etc/pve/lxc/<CTID>.conf` (before any snapshot section):

```
lxc.cgroup2.devices.allow: c 188:* rwm
lxc.mount.entry: /var/lib/stereo-serial dev/stereo-serial none bind,optional,create=dir
```

The directory is bound, not the node, so a replug (even onto another `ttyUSBn`) shows up in
the running container, and the container starts without the adapter. A node under `/dev` would
not survive: devtmpfs resets a removed node. With the adapter unplugged the container's node
stays but opening it fails (`ENXIO`); the driver retries every `reopen_s`.

The host ids depend on the stereo container's idmap (`lxc.idmap: g 0 100000 29` in
`create-container.sh`: container gid 20, dialout, is host gid 100020).

## 3. Container

`install.sh` puts the `stereo` user in `dialout`; `stereo doctor` checks the node, the access,
the open and that the amp answers `PW?`. Bench tools: `stereo serial --help`.
