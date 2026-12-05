# How a USB-serial node gets into an unprivileged Proxmox LXC, and what replug does

Researched 2026-11-30. Proxmox source read: `pve-container` at
[`44a1c93`](https://github.com/proxmox/pve-container/tree/44a1c931b6e66ce55b75e49b0daf0028d8426e88)
(version 6.1.29, 2026-11-27; GitHub mirror of git.proxmox.com). Kernel source read: Linux
[v6.17](https://github.com/torvalds/linux/tree/v6.17), with the two key functions re-checked
unchanged in v7.0 (PVE 9.2's default kernel, see "Versions" at the end).

There are three ways to do this. They differ on three questions: does the container still start
when the adapter is unplugged, does it keep working after an unplug/replug, and how does the
container's `dialout` group get access.

| | A. Proxmox `devN:` | B. Raw bind of the `/dev` node (the repo's LIRC pattern) | C. Host-maintained node in its own directory, directory bind-mounted |
|---|---|---|---|
| Config | `dev0: /dev/denon-serial,gid=20,mode=0660` | `lxc.mount.entry: /dev/denon-serial dev/denon-serial none bind,optional,create=file` | `lxc.mount.entry: /var/lib/stereo-serial dev/stereo-serial none bind,optional,create=dir` + udev `RUN` script |
| Container starts with adapter unplugged | **No**: start fails, `Device ... does not exist` | Yes (`optional`) | Yes |
| Replug, same `ttyUSBn` | Works, no restart (inferred from source) | **Broken until container restart** (kernel zeroes the node's mode) | Works |
| Replug, different `ttyUSBn` | Broken until restart | Broken until restart | Works (script re-creates the node) |
| `dialout` ownership | `gid=20` is a container gid; Proxmox maps it | Host udev must set `GROUP="100020"` (or `MODE="0666"`, or an idmap hole) | Script chowns to `100020` |
| Stock Proxmox, GUI-visible | Yes (CLI since 8.1, GUI since 8.2) | No (raw `lxc.*` lines) | No (raw lines + host script) |

## A. Proxmox `devN:` (`pct set CTID --dev0 ...`)

### What the docs say

[pct(1)](https://pve.proxmox.com/pve-docs/pct.1.html):

> `dev[n]: [[path=]<Path>] [,deny-write=<1|0>] [,gid=<integer>] [,mode=<Octal access mode>] [,uid=<integer>]`
> Device to pass through to the container
> `gid=<integer> (0 - N)` Group ID to be assigned to the device node
> `mode=<Octal access mode>` Access mode to be set on the device node
> `uid=<integer> (0 - N)` User ID to be assigned to the device node

History, from the [Proxmox VE Roadmap](https://pve.proxmox.com/wiki/Roadmap): 8.1 added it ("The new
`dev0`/`dev1`/... options take the path of host device. Optionally, owner and permission settings
for the device node inside the container can be given. For now, the option cannot be set in the
GUI"), and 8.2 put it in the GUI ("Make host device passthrough for containers available in the GUI
(issue 754). API and CLI already supported device passthrough since Proxmox VE 8.1."). Source commit:
[`ce1976b` "Add device passthrough"](https://github.com/proxmox/pve-container/commit/ce1976b85361009af52d0e01af81bdd1beb83a50)
(2023-11-17). Hotplug onto a running container came later:
[`c702167` "implement device hotplug"](https://github.com/proxmox/pve-container/commit/c702167e575888072f5cbb34d1a2d1828c26e1f3)
(2025-07-28, pve-container 6.0.x, so PVE 9).

### What the code does (read in source)

1. **Path check.** [`Config.pm` `verify_lxc_dev_string`](https://github.com/proxmox/pve-container/blob/44a1c931b6e66ce55b75e49b0daf0028d8426e88/src/PVE/LXC/Config.pm)
   requires the path to start with `/dev/` and contain no `.`/`..` segments. A udev symlink such as
   `/dev/denon-serial` is accepted. Up to 256 entries (`$MAX_DEVICES = 256`).
2. **Must exist, every start.** [`Tools.pm` `get_device_mode_and_rdev`](https://github.com/proxmox/pve-container/blob/44a1c931b6e66ce55b75e49b0daf0028d8426e88/src/PVE/LXC/Tools.pm)
   does `stat($path)` (follows symlinks) and dies with `"Device $path does not exist\n"`. It is
   called from `pct set` validation, from `update_lxc_config` (config generation at every start) and
   from the pre-start hook. So **if the adapter is unplugged, the container does not start**. Users
   hit this with GPUs: "TASK ERROR: Device /dev/dri/card0 does not exist" and the container stays
   down ([Proxmox forum](https://forum.proxmox.com/threads/error-device-dev-dri-card0-does-not-exist-after-lxc-update.180747);
   [tteck/Proxmox #2872](https://github.com/tteck/Proxmox/discussions/2872)).
3. **cgroup rule for the exact number.** [`LXC.pm` `update_lxc_config`](https://github.com/proxmox/pve-container/blob/44a1c931b6e66ce55b75e49b0daf0028d8426e88/src/PVE/LXC.pm)
   emits `lxc.cgroup2.devices.allow = c $major:$minor rw` for the major:minor that the path has
   when the container starts. There is no wildcard.
4. **A private node, not the host's.** [`lxc-pve-prestart-hook`](https://github.com/proxmox/pve-container/blob/44a1c931b6e66ce55b75e49b0daf0028d8426e88/src/lxc-pve-prestart-hook)
   mounts a fresh 8 KiB tmpfs at `/var/lib/lxc/<vmid>/passthrough`, then
   `create_passthrough_device_node` (in `LXC.pm`) does `mknod` of a new node with the same
   major:minor at `<that dir>/dev/denon-serial`, `chmod` (default `0660`), and `chown`s it:
   ```perl
   $uid = PVE::LXC::map_ct_uid_to_host($uid, $id_map);
   $gid = PVE::LXC::map_ct_gid_to_host($gid, $id_map);
   chown $uid, $gid, $passthrough_device_path
   ```
   `uid`/`gid` are therefore **container** ids, mapped through the container's `lxc.idmap` lines
   (`parse_id_maps` reads the raw `lxc.idmap` entries, so the repo's custom map with the gid-29
   hole works). With the repo's map (`g 0 100000 29`), `gid=20` becomes host gid 100020, which the
   container sees as gid 20, `dialout`.
5. **Bind into the container.** [`lxc-pve-autodev-hook`](https://github.com/proxmox/pve-container/blob/44a1c931b6e66ce55b75e49b0daf0028d8426e88/src/lxc-pve-autodev-hook)
   creates an empty file at `$root/dev/denon-serial` and bind-mounts the private node onto it. The
   path inside the container is the same as the `devN` path.
6. **Live changes.** `pct set CTID --dev1 ...` on a running container hot-adds a *new* key
   (`device_passthrough_hotplug`: `open_tree`/`move_mount` into the container's mount namespace
   plus `lxc-cgroup devices.allow`). An existing key cannot be replaced live (`die "skip\n"; # don't
   try to hotplug over existing dev`), and deleting a `devN` is not hotpluggable either (it falls
   through to `die "skip\n"; # skip non-hotpluggable opts` and stays pending until restart). So a
   changed minor needs a container restart.

### Replug with `devN` (my inference from the kernel source below, not tested)

The private node lives on Proxmox's tmpfs, not devtmpfs, so the kernel's reset-on-remove (next
section) does not touch it. It keeps `0660 root:dialout` (as the container sees it) across an
unplug. After a replug that gets the same minor, opening it reaches the new device, because char
device open goes by number (see "Why a stale node can still work"). This is the same idea Stéphane
Graber (LXC maintainer) recommends by hand (section C).

## B. Raw `lxc.mount.entry` bind of the host's `/dev` node

This is what `irtx/deploy/lxc/lirc-passthrough.sh` does for `/dev/lirc-mce`:

```
lxc.cgroup2.devices.allow: c <major>:* rwm
lxc.mount.entry: /dev/lirc-mce dev/lirc-mce none bind,optional,create=file
```

From [lxc.container.conf(5)](https://linuxcontainers.org/lxc/manpages/man5/lxc.container.conf.5.html):
"optional don't fail if mount does not work. create=dir or create=file to create dir (or file) when
the point will be mounted." So the container starts with the adapter missing (no node inside).

The bind follows the symlink when the container starts. It pins the **host devtmpfs inode** of
`ttyUSBn` as it was at that moment.

### Why it breaks on unplug: devtmpfs zeroes the node

[`drivers/base/devtmpfs.c` `handle_remove` (v6.17)](https://github.com/torvalds/linux/blob/v6.17/drivers/base/devtmpfs.c):

```c
	if (dev_mynode(dev, inode)) {
		struct iattr newattrs;
		/*
		 * before unlinking this node, reset permissions
		 * of possible references like hardlinks
		 */
		newattrs.ia_uid = GLOBAL_ROOT_UID;
		newattrs.ia_gid = GLOBAL_ROOT_GID;
		newattrs.ia_mode = inode->i_mode & ~0777;
```

On unplug the kernel sets the inode the container holds to `root:root` with mode `0000`, then
unlinks it. The replug creates a *new* inode in devtmpfs, and the host's udev rules apply to that
one, not to the container's. Inside the container the old one now reads
`c--------- ... nobody nogroup 188, 0`. Two independent reports show exactly this:

- [LXC forum, 2018](https://discuss.linuxcontainers.org/t/lxc-unprivileged-cant-write-on-re-connected-dev-ttyusb0-modem/1227),
  a ttyUSB0 GSM modem: before `crw-rw---- 1 65534 root 188, 0`, after reset
  `c--------- 0 65534 65534 188, 0`.
- [Proxmox forum, 2023-01-10](https://forum.proxmox.com/threads/lxc-usb-passthrough-hot-plug-permissions.120821/),
  `/dev/usb/hiddev0` with `lxc.mount.entry ... bind,optional,create=file`: before `crw-rw-rw-`,
  after replug `c--------- 0 nobody nogroup 180, 0`. "I have to reboot the container."

So with B, **every unplug/replug needs a container restart**, even when the minor comes back the
same. The repo's `irtx/deploy/README.md` already says this for LIRC ("The bind mount captures the
device node at container start: after unplugging/replugging the transceiver, restart the
container"). The kernel code above is the reason.

### Ownership with B

The container sees the host inode's owner through the idmap. The default host rule
([systemd `50-udev-default.rules.in`](https://github.com/systemd/systemd/blob/v257/rules.d/50-udev-default.rules.in):
`KERNEL=="tty[A-Z]*[0-9]|...", GROUP="dialout"`) gives `root:dialout(20) 0660`. Host gid 20 is not
in the container's map, so the container sees `nobody:nogroup`, and its `dialout` members cannot
open it. Fixes, in the order the repo uses them elsewhere:
- `MODE="0666"` on the host (what `70-irtx-mce.rules` does for LIRC);
- `GROUP="100020", MODE="0660"` on the host: host gid 100020 is container gid 20 under
  `g 0 100000 29`. udev takes numeric groups even with no such host group: `get_group_creds` parses
  a numeric id and, with `USER_CREDS_ALLOW_MISSING` (passed by `rule_resolve_group`), returns it
  without a group entry ([systemd `udev-rules.c`](https://github.com/systemd/systemd/blob/v257/src/udev/udev-rules.c),
  [`user-util.c`](https://github.com/systemd/systemd/blob/v257/src/basic/user-util.c)). Proxmox
  users do this in practice (`GROUP="100020"` in
  [this forum thread](https://forum.proxmox.com/threads/usb-udev-passthrough-not-working-on-first-boot.164125));
- an idmap hole for gid 20 like the repo's audio one (`root:20:1` in `/etc/subgid`, split
  `g 0 100000 29` into `g 0 100000 20`, `g 20 20 1`, `g 21 100021 8`). This works but rewrites the
  container's idmap.

## C. Host-maintained node outside devtmpfs (the LXC maintainer's recommendation)

Stéphane Graber, in the 2018 thread above:

> it may be easiest to manually mknod a copy of ttyUSB0, chown it to the right uid and gid and then
> bind-mount that into the container.
> ...
> You don't have to mknod it under /dev, you can perfectly mknod it under
> /var/lib/lxc/CONTAINER-NAME/devices/ttyUSB0 or something and then chown/chmod it as needed and
> bind-mount it into the container with a lxc.mount.entry config option.
> ...
> it would be in the container even if the device isn't physically connected yet

The Proxmox thread's poster confirmed it: "`mknod -m 660 hiddev0 c 180 0`... replacing the
`/dev/usb/hiddev0` source path with `/var/lib/lxc/112/devices/hiddev0`... I can unplug/replug my
device to my heart's content."

A single-file bind only covers a fixed minor. **Bind-mounting the directory** instead, and having a
host udev `RUN` script re-create the node (`mknod` + `chown` + atomic `mv`) on every `add`, covers a
changed minor too. A directory bind shows the directory's current entries, so the container sees
the new inode on its next `open()` with no restart. This is my design, built from the pieces above.
I have not seen it on hardware. Constraints:
- The directory must be on a filesystem mounted without `nodev` (device nodes on a `nodev` mount
  cannot be opened). The PVE root filesystem qualifies (the forum and Graber examples use
  `/var/lib/lxc/...`). Host `/run` is normally `nodev`, so **do not put it under `/run`**.
- It is persistent on disk. After a host reboot the node from last time is there until coldplug
  runs the rule again, which it does at boot because `systemd-udev-trigger` replays `add` events.
  If a stale node outlives its device, opening it fails (no device behind that number) rather than
  reaching the wrong one, unless a *different* usb-serial device took that minor. The `ATTRS{serial}`
  match keeps the script from ever pointing it at another adapter.

## The cgroup line is a no-op on Proxmox unprivileged containers

[`src/lxc-pve-userns.conf`](https://github.com/proxmox/pve-container/blob/44a1c931b6e66ce55b75e49b0daf0028d8426e88/src/lxc-pve-userns.conf)
(installed as `/usr/share/lxc/config/userns.conf.d/01-pve.conf`, included for every unprivileged
CT):

```
# Reset cgroupv2:
lxc.cgroup2.devices.deny =
lxc.cgroup2.devices.allow =
# For unprivileged containers we make it a deny-list:
lxc.cgroup2.devices.allow = a
```

Commit [`4776d83`](https://github.com/proxmox/pve-container/commit/4776d83a8535e57202be7ff9c733729e647665a5)
(2021): "With cgroupv2 we lose the default devices entries, which in cgroupv1 results in the default
inherited 'a *:* rwm', so let's have lxc's cgroupv2 default do the same (iow. turn it into a
"deny-list")." [lxc.container.conf(5)](https://linuxcontainers.org/lxc/manpages/man5/lxc.container.conf.5.html):
"When a denylist program is requested, i.e. access to all devices is allowed by default, specific
allow rules for individual devices or device classes are ignored."

So on this host, `lxc.cgroup2.devices.allow: c 188:* rwm` (and the `116:*` and lirc lines already
in the repo) grant nothing extra. In an unprivileged container, access actually depends on the
node's owner and mode, and on the user namespace stopping the container from `mknod`-ing its own
nodes. This is my reading of the two sources. I have not tested whether the line can be left out,
and nothing in Proxmox's docs says so. **Keep the line anyway**: it costs nothing, matches the
repo's existing pattern, and is required if the container is ever privileged.

## Why a stale node can still work: char devices open by number

[`fs/char_dev.c` `chrdev_open` (v6.17)](https://github.com/torvalds/linux/blob/v6.17/fs/char_dev.c):
`kobj = kobj_lookup(cdev_map, inode->i_rdev, &idx); if (!kobj) return -ENXIO;`. When a cdev is
removed, `cdev_purge` clears the cached `inode->i_cdev`, so the next open looks the number up again.
usb-serial registers its tty driver with `TTY_DRIVER_DYNAMIC_DEV`
([`usb-serial.c`](https://github.com/torvalds/linux/blob/v6.17/drivers/usb/serial/usb-serial.c)),
so each port's cdev is added and removed with the device. Any node with `c 188:N` (on any
filesystem, if not `nodev`) therefore opens whatever port currently has minor N, if one exists, and
fails if none does. That is why A and C survive a replug and B fails only because of the
permission reset.

## Which minor a replug gets

[`drivers/usb/serial/usb-serial.c` (v6.17)](https://github.com/torvalds/linux/blob/v6.17/drivers/usb/serial/usb-serial.c):

```c
#define USB_SERIAL_TTY_MAJOR	188
#define USB_SERIAL_TTY_MINORS	512	/* should be enough for a while */
...
		minor = idr_alloc(&serial_minors, port, 0,
					USB_SERIAL_TTY_MINORS, GFP_KERNEL);
```

`idr_alloc(..., 0, ...)` takes the lowest free minor. `ttyUSBn` is minor n, so a lone adapter is
`ttyUSB0`. The minor is freed in `destroy_serial` → `release_minors`, which runs when the **last
reference** to the `usb_serial` is dropped. `usb_serial_disconnect` hangs up open ttys
(`tty_port_tty_vhangup`) and drops only its own reference ("let the last holder of this object cause
it to be cleaned up"). An open tty holds a reference until `serial_cleanup` → `usb_serial_put`
runs on close. In practice:

- If the driver **closes the fd promptly** after the hangup (reads return EOF/EIO), minor 0 is free
  again and the replug comes back as `ttyUSB0`.
- If something still holds the old fd when the adapter reappears, the new one gets `ttyUSB1`.
- Another usb-serial device on the host (a Zigbee stick, a UPS cable, a second FTDI) can take minor
  0 at boot or between unplug and replug.

This matters for A and B. C does not care.

## Versions

- PVE 9.0 (2025-08-05) shipped kernel 6.14; 9.1 (2025-11-19) made 6.17 the default; 9.2
  (2026-05-21) is reported to default to 7.0 ([rdem-systems migration guide](https://proxmox.rdem-systems.com/en/blog/proxmox-8-to-9-migration),
  [syncbricks table](https://syncbricks.com/how-to-upgrade-proxmox-virtual-environment-to-version-8-3); secondary
  sources, not Proxmox's release notes). The devtmpfs reset (`handle_remove`, "reset permissions")
  and the usb-serial minor allocation/release are the same in
  [v7.0](https://github.com/torvalds/linux/blob/v7.0/drivers/base/devtmpfs.c) (checked).
- `devN` hotplug needs pve-container ≥ 6.0 (PVE 9). `devN` at start needs PVE ≥ 8.1.
