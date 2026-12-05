# Host side: stable name, ownership, nothing else grabbing the port

Researched 2026-11-30. Applies to the Proxmox VE 9 host (Debian 13 base, systemd 257, kernel 6.17
or 7.0).

## What the kernel and udev give you for an FT232R

- Driver `ftdi_sio`, which binds automatically on USB id `0403:6001` (FT232R). Node `/dev/ttyUSBn`,
  char major **188**, minor n ([`usb-serial.c`](https://github.com/torvalds/linux/blob/v6.17/drivers/usb/serial/usb-serial.c):
  `#define USB_SERIAL_TTY_MAJOR 188`). dmesg on attach:
  `ftdi_sio ...: FTDI USB Serial Device converter detected` / `... now attached to ttyUSB0`
  (example in [Arduino's BRLTTY article](https://support.arduino.cc/hc/en-us/articles/29350073597468-Resolve-BRLTTY-conflict-on-Linux)).
  I did not check the Proxmox kernel config for `CONFIG_USB_SERIAL_FTDI_SIO`. It is a standard
  module, but confirm on the host with `modinfo ftdi_sio`.
- Default ownership: `root:dialout 0660`. The rule is in
  [systemd `50-udev-default.rules.in`](https://github.com/systemd/systemd/blob/v257/rules.d/50-udev-default.rules.in),
  line 42: `KERNEL=="tty[A-Z]*[0-9]|ttymxc[0-9]*|...", GROUP="dialout"`. Debian's static
  `dialout` gid is **20** and `audio` is **29** (`base-passwd` `group.master`: `dialout:*:20:`,
  `audio:*:29:`, read from base-passwd 3.6.3; Debian's [users-and-groups doc](https://para.se/doc/base-passwd/users-and-groups.html):
  "dialout: Full and direct access to serial ports"). The Debian 13 container template has the
  same ids.
- Persistent links, from [systemd `60-serial.rules` (v257)](https://github.com/systemd/systemd/blob/v257/rules.d/60-serial.rules):
  ```
  SUBSYSTEMS=="usb", IMPORT{builtin}="usb_id", IMPORT{builtin}="hwdb --subsystem=usb"
  ...
  ENV{ID_PATH}=="?*", ENV{.ID_PORT}=="?*", SYMLINK+="serial/by-path/$env{ID_PATH}-port$env{.ID_PORT}"
  ...
  ENV{.ID_PORT}=="?*", SYMLINK+="serial/by-id/$env{ID_BUS}-$env{ID_SERIAL}-if$env{ID_USB_INTERFACE_NUM}-port$env{.ID_PORT}"
  ```
  For a genuine FT232R this gives
  `/dev/serial/by-id/usb-FTDI_FT232R_USB_UART_<serial>-if00-port0`. `ID_SERIAL` is
  `<manufacturer>_<product>_<serial>` and `ID_SERIAL_SHORT` is the chip's serial string, the same
  value as `ATTRS{serial}` on the USB device. Example values from a real FT232R
  ([Raspberry Pi forum `udevadm info -a` dump](https://forums.raspberrypi.com/viewtopic.php?t=283585)):
  `ATTRS{serial}=="A60335LE"`, `ATTRS{manufacturer}=="FTDI"`, `ATTRS{idProduct}=="6001"`,
  `ATTRS{interface}=="FT232R USB UART"`, with the tty under `SUBSYSTEM=="usb-serial"`,
  `DRIVER=="ftdi_sio"`.

## A stable name: own symlink, matched on serial number

`/dev/serial/by-id/...` is already stable, but it is long and differs per cable. The repo's
pattern is a short named symlink (`/dev/lirc-mce`), so add `/dev/denon-serial`:

```
# 70-stereo-denon-serial.rules
SUBSYSTEM=="tty", KERNEL=="ttyUSB[0-9]*", \
  ATTRS{idVendor}=="0403", ATTRS{idProduct}=="6001", ATTRS{serial}=="<SERIAL>", \
  SYMLINK+="denon-serial", ENV{ID_MM_DEVICE_IGNORE}="1"
```

Notes:
- Match on `ATTRS{serial}` (walks up to the USB device). This does not depend on rule ordering,
  whereas `ENV{ID_SERIAL_SHORT}` needs `60-serial.rules` to have run first (it has, at 70-, but
  `ATTRS` is clearer). Get the value with
  `udevadm info -a -n /dev/ttyUSB0 | grep -m1 'ATTRS{serial}'` or
  `udevadm info -q property -n /dev/ttyUSB0 | grep ID_SERIAL`.
- **Clone chips share serials.** Counterfeit FT232RL chips commonly carry `A50285BI` or `00000000`
  ([Voltlog #314](https://www.voltlog.com/identifying-replacing-a-fake-ftdi-ft232r-chip-voltlog-314);
  [sevarg.net](https://www.sevarg.net/2017/03/04/fixing-fake-ftdi-ft232rl-adapters-ssop): "A50285BI is a
  common fake one"). With one adapter on the host that is harmless. If a second FTDI-style adapter
  ever shows the same serial, match on `KERNELS=="<usb port path>"` (by-path) instead.
- If the cable has no serial string at all, `ID_SERIAL` falls back to vendor/model and there is no
  `ATTRS{serial}`. Fall back to `idVendor`/`idProduct` only, which is fine with one adapter.
- Don't name the symlink after a kernel name (`ttyUSB*`). [udev(7)](https://www.freedesktop.org/software/systemd/man/latest/udev.html):
  "Symlink names must never conflict with the kernel's default device node names".
- Optional, outside this subtopic: FTDI's `latency_timer` (16 ms default, visible as
  `ATTR{latency_timer}=="16"` on the usb-serial device in the same Raspberry Pi dump) adds up to
  16 ms of read latency. It can be lowered from this same udev rule if the driver work finds it
  matters at 9600 baud.

## Ownership for the container's `dialout`

The container's gid 20 is host gid **100020** under the repo's idmap (`lxc.idmap: g 0 100000 29`
maps container 0–28 to host 100000–100028). Depending on the passthrough method:

- `devN`: pass `gid=20` (a container gid). Proxmox maps it through the idmap
  (`map_ct_gid_to_host`), so the host-side group doesn't matter.
- Raw bind of the `/dev` node: the host node itself must be `GROUP="100020", MODE="0660"`, or `MODE="0666"`.
  udev accepts the numeric gid with no host group entry (see
  [passthrough-mechanisms.md](./passthrough-mechanisms.md#ownership-with-b)).
- Host-maintained node (recommended, see [proposed-serial-steps.md](./proposed-serial-steps.md)):
  the script runs `chown 0:100020`, and the host `/dev/ttyUSBn` stays at the default `root:dialout`.

In the container: `usermod -a -G dialout stereo`, and `SupplementaryGroups=audio dialout` in
`systemd/stereo.service` (it currently has `SupplementaryGroups=audio`).

## Make sure nothing on the host grabs the port

### ModemManager

It probes new TTYs with AT commands. In ModemManager ≥ 1.20 the default filter is "strict": "only
the 'strict' and 'allowlist-only' filter types are used, defaulting to 'strict' if none is
explicitly selected". Under strict, ModemManager "would by default not probe the TTY ports unless it
knew with a high amount of certainty that the port was a modem port... Platform RS232 ports need to
be explicitly flagged... to be probed"
([ModemManager: Port and device detection](https://modemmanager.org/docs/modemmanager/port-and-device-detection)).
`ID_MM_DEVICE_IGNORE` has worked "under any kind of filter mode (including 'strict' mode)" since
1.10.6 (1.10.6 release note as quoted in an [Ask Ubuntu comment](https://askubuntu.com/questions/399263/udev-rules-seem-ignored-can-not-prevent-modem-manager-from-grabbing-device);
[ModemManager NEWS via chromium mirror](https://chromium.googlesource.com/chromiumos/third_party/modemmanager-next.git/+/fa8eabcf21e137b8a47b8f3241f9d351da19e669/NEWS):
"ID_MM_DEVICE_IGNORE is no longer used internally in ModemManager, and is instead targeted to users
that want to explicitly ignore specific devices regardless of what filter type is in use (already in
1.10.6)"). The older [1.10.0 API docs](https://www.freedesktop.org/software/ModemManager/api/1.10.0/ModemManager-Common-udev-tags.html)
say it "is ignored when the STRICT filter policy is used". That is outdated. The NEWS entry above
supersedes it.

So a bare FT232R is unlikely to be probed even with ModemManager installed. Setting
`ENV{ID_MM_DEVICE_IGNORE}="1"` in the rule above is cheap insurance. ModemManager is a desktop/WWAN
package, and I don't believe a stock PVE install includes it, but I found no Proxmox source listing
the default package set, so check (commands below).

### brltty

brltty's braille drivers declare `0403:6001` as a possible display. Examples in
[brltty `Drivers/Braille`](https://github.com/brltty/brltty/tree/master/Drivers/Braille):
`HandyTech/braille.c` (`{ /* FTDI chip */ .vendor=0X0403, .product=0X6001, ...`),
`Albatross`, `HIMS` (Sync Braille), `Hedo` (MobilLine), and `Cebra`, which has no manufacturer-string
filter. When its udev rules fire, brltty claims the interface and the tty disappears. Arduino's
note shows the dmesg pattern: "`usbfs: interface 0 claimed by ftdi_sio while 'brltty' sets config #1`
... `ftdi_sio ttyUSB0: FTDI USB Serial Device converter now disconnected from ttyUSB0`", and lists
"FTDI FT232R (used on classic Nano): `# ENV{PRODUCT}=="403/6001/", ...`" among the rule lines to
comment out ([Arduino Help Center](https://support.arduino.cc/hc/en-us/articles/29350073597468-Resolve-BRLTTY-conflict-on-Linux)).
Most reports involve CH340 on Ubuntu desktops ([Arch forum](https://bbs.archlinux.org/viewtopic.php?id=270617),
[U&L SE](https://unix.stackexchange.com/questions/670636/unable-to-use-usb-dongle-based-on-usb-serial-converter-chip)).
brltty is an accessibility package, and as with ModemManager I don't believe a PVE install includes
it, but I couldn't confirm that from a Proxmox source. If it is installed, `apt purge brltty`
(nothing on a hypervisor needs it) or mask `brltty.path`/`brltty-udev.service`.

### Getty

systemd only starts `serial-getty@ttyUSB0` if the kernel command line has `console=ttyUSB0` or
someone enabled it. One Proxmox user found it "didn't automatically create and start
serial-getty@ttyUSB0.service" for an FTDI adapter even when wanted
([Proxmox forum serial console HOWTO](https://forum.proxmox.com/threads/howto-proxmox-host-serial-console-uefi-boot-useful-when-passthrough-your-only-gpu.103324)).
Worth one check.

### Checks (host)

```sh
lsusb -d 0403:6001                                  # adapter present
dmesg | grep -E 'ftdi_sio|ttyUSB|brltty'            # attached, and not "now disconnected" right after
dpkg -l modemmanager brltty 2>/dev/null | grep ^ii  # expect nothing
systemctl list-units --all 'ModemManager*' 'brltty*' 'serial-getty@ttyUSB*'
grep -o 'console=[^ ]*' /proc/cmdline               # no console=ttyUSB*
udevadm info -q property -n /dev/denon-serial | grep -E 'ID_SERIAL|ID_MM_DEVICE_IGNORE|DEVNAME'
ls -l /dev/denon-serial "$(readlink -f /dev/denon-serial)"
fuser -v "$(readlink -f /dev/denon-serial)"         # nothing on the host holds it open
```
