# LXC serial passthrough

(Saved by the manager from the subtopic agent's report; the harness blocked the agent's own write of this file.)

## Bottom Line

Give the FT232R a udev symlink on the host, matched on its serial number: `/dev/denon-serial`, with `ENV{ID_MM_DEVICE_IGNORE}="1"`. Then choose how the device node gets into the container. The three ways differ in what happens when the adapter is missing or replugged:

- **Bind the `/dev` node (what `--lirc` does): breaks on every unplug** until the container restarts. When a device is removed, the kernel's devtmpfs sets the node to mode `0000 root:root` (`handle_remove`, "reset permissions of possible references"). The container keeps that dead copy.
- **Proxmox's `devN:`:** makes its own node, so it survives a replug that gets the same `ttyUSBn`, and `gid=20` maps cleanly to the container's `dialout`. But it **refuses to start the whole container if the adapter is unplugged**.
- **Recommended `--serial`:** the LXC maintainer's fix, applied to a directory. A host script, triggered by udev through systemd, creates the node with `mknod` in `/var/lib/stereo-serial/`, owned `100000:100020` (container root:dialout), mode 0660. That directory is bind-mounted at `/dev/stereo-serial/`. The container starts without the adapter, survives replug and a changed `ttyUSBn`, and needs no idmap change and no 0666.

`lxc.cgroup2.devices.allow: c 188:* rwm` is conventional but ignored on Proxmox unprivileged containers, whose device cgroup already allows everything. Keep it anyway.

## Key Findings

- **Raw bind of `/dev/ttyUSBn` (or the symlink) dies on unplug.** Linux `devtmpfs.c` `handle_remove` resets the node to root ownership and strips its permissions before deleting it. The container still holds that node, which then shows as `c--------- nobody nogroup 188, 0`, even if the replug gets the same minor. Sources: [devtmpfs.c v6.17](https://github.com/torvalds/linux/blob/v6.17/drivers/base/devtmpfs.c) (same in v7.0); field reports [LXC forum 1227](https://discuss.linuxcontainers.org/t/lxc-unprivileged-cant-write-on-re-connected-dev-ttyusb0-modem/1227), [Proxmox forum 120821](https://forum.proxmox.com/threads/lxc-usb-passthrough-hot-plug-permissions.120821/). This is why the repo's LIRC README says to restart after replug.
- **The LXC maintainer's fix is a copy of the node made outside `/dev`.** Stéphane Graber: "mknod it under /var/lib/lxc/CONTAINER-NAME/devices/ttyUSB0 ... chown/chmod it as needed and bind-mount it into the container", and "it would be in the container even if the device isn't physically connected yet". It works because character devices open by number: `chrdev_open` → `kobj_lookup(cdev_map, inode->i_rdev)` ([char_dev.c](https://github.com/torvalds/linux/blob/v6.17/fs/char_dev.c)). Binding the directory and re-creating the node on each plug also covers a changed minor.
- **How `devN:` works, from pve-container 6.1.29 source** ([tree](https://github.com/proxmox/pve-container/tree/44a1c931b6e66ce55b75e49b0daf0028d8426e88)): the path must start with `/dev/` (symlinks followed); at every start it dies with `Device $path does not exist` if absent; it adds a cgroup allow for the exact major:minor; it creates a private node on a tmpfs at `/var/lib/lxc/<id>/passthrough` with the given mode (default 0660) and uid/gid mapped through the idmap, then binds it at the same path. CLI since PVE 8.1, GUI since 8.2. Adding a new `devN` to a running container works since pve-container 6.0 (PVE 9); an existing entry can't be replaced live.
- **Proxmox unprivileged containers allow all devices in the cgroup ("deny-list").** `lxc-pve-userns.conf` sets `lxc.cgroup2.devices.allow = a`; lxc.container.conf(5) says that with a deny-list "specific allow rules ... are ignored". Access depends on the node's owner and mode, plus the container being unable to `mknod`. Inference, not tested.
- **The minor a replug gets depends on the driver closing its fd.** usb-serial takes the lowest free minor (major 188) and frees it only when the last reference drops ([usb-serial.c](https://github.com/torvalds/linux/blob/v6.17/drivers/usb/serial/usb-serial.c)). If the driver keeps a hung-up fd open, the replug comes back as `ttyUSB1`.
- **Ownership:** Debian `dialout` is gid 20 (`audio` is 29). Under the repo's idmap (`g 0 100000 29`), container gid 20 is host gid 100020. With `devN`, pass `gid=20`; with a raw bind or the recommended script, use host gid 100020 (udev accepts a numeric `GROUP=`). In the container: `usermod -a -G dialout stereo` and `SupplementaryGroups=audio dialout`.
- **Stable name.** systemd's `60-serial.rules` already gives `/dev/serial/by-id/usb-FTDI_FT232R_USB_UART_<serial>-if00-port0`. A short `SYMLINK+="denon-serial"` matched on `ATTRS{idVendor}=="0403", ATTRS{idProduct}=="6001", ATTRS{serial}=="..."` mirrors `/dev/lirc-mce`. Clone FT232RL chips often share the serial `A50285BI` or `00000000`, harmless with one adapter.
- **Host programs that could grab the port:** ModemManager ≥1.20 defaults to the "strict" filter; `ID_MM_DEVICE_IGNORE` is honoured under every policy since 1.10.6. **brltty does claim `0403:6001`** (HandyTech, Albatross, HIMS, Hedo, Cebra drivers), and once it does the tty disappears. Neither is likely on a PVE host, but the install script should check with `dpkg -s modemmanager brltty`.

## Details

- [passthrough-mechanisms.md](./passthrough-mechanisms.md): side-by-side comparison of `devN`, raw bind and the host-maintained node; the Proxmox source walkthrough; devtmpfs reset, opening by device number, minor allocation and release; the cgroup deny-list; version notes.
- [host-setup.md](./host-setup.md): FT232R and udev facts; the symlink rule and ownership options; ModemManager, brltty and getty; a host check list.
- [proposed-serial-steps.md](./proposed-serial-steps.md): comparison with the repo's `/dev/snd` and `--lirc` setups; the full `--serial` proposal (udev rule, systemd oneshot, node script, `serial-passthrough.sh`, changes to `create-container.sh`, `install.sh` and `stereo.service`); doctor checks and what the driver must do on unplug; alternatives A (`devN`) and B (raw bind).

## Open Questions / Gaps

- **Nothing was tested on hardware or on a PVE host.** Everything comes from source (pve-container 6.1.29, Linux v6.17/v7.0, systemd v257) plus forum reports. Unverified: `devN` surviving a same-minor replug; the systemd oneshot re-running on every replug; whether the cgroup allow line is really unnecessary; what error the driver gets opening a node with no device behind it.
- Whether a default PVE 9 install includes ModemManager or brltty (the proposal checks with `dpkg`).
- Not checked that the Proxmox kernel builds `ftdi_sio`: run `modinfo ftdi_sio` on the host.
- The plan says kernel 6.17; secondary sources say PVE 9.2 (May 2026) defaults to 7.0. The key kernel code is the same in v7.0.
- `forum.proxmox.com` is blocked for WebFetch here; those threads were read through Exa and Tavily.

## Sources

- [pct(1)](https://pve.proxmox.com/pve-docs/pct.1.html): `dev[n]` syntax.
- pve-container mirror at commit 44a1c93 (6.1.29, 2026-11-27): `LXC.pm`, `Config.pm`, `Tools.pm`, prestart and autodev hooks, `lxc-pve-userns.conf`; commits ce1976b (devN), c702167 (hotplug), 4776d83 (deny-list).
- [Proxmox VE Roadmap](https://pve.proxmox.com/wiki/Roadmap).
- [lxc.container.conf(5)](https://linuxcontainers.org/lxc/manpages/man5/lxc.container.conf.5.html).
- Linux v6.17 `devtmpfs.c`, `usb-serial.c`, `char_dev.c` (also checked in v7.0).
- systemd v257: `60-serial.rules`, `50-udev-default.rules.in`, `udev-rules.c`, `user-util.c`, udev(7), systemd.device(5).
- LXC forum thread 1227 (2018, Graber); Proxmox forum threads 120821 (2023) and 180747 (a missing `devN` path blocks start).
- ModemManager port-detection docs and NEWS; brltty `Drivers/Braille` source; Debian base-passwd `group.master`; Voltlog and sevarg.net on clone FT232R serials.
- Repo: `proxmox/create-container.sh`, `irtx/deploy/*`, `install.sh`, `systemd/stereo.service`.
