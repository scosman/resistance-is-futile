# Proxmox LXC + USB audio

## Bottom Line

**USB audio: bind the whole `/dev/snd` directory, not `devN:`.**
- Use the legacy pair `lxc.cgroup2.devices.allow: c 116:* rwm` + `lxc.mount.entry: /dev/snd dev/snd none bind,optional,create=dir`.
- Fix permissions with a gid-29 (`audio`) idmap: `root:29:1` in `/etc/subgid`, plus `lxc.idmap` lines.
- Proxmox's newer `devN:` passthrough is the wrong tool here. It copies one major:minor at container start, and refuses to start the container if the node is missing. ALSA card numbers and minors change across reboot and replug.
- Inside the container, address DACs by ALSA card ID (`hw:CARD=HD,DEV=1`), never by number.

**X-Fi HD: plain class-compliant UAC1, optical and analog work at once.**
- It needs no quirks in the current kernel.
- Optical and analog are **separate, independent PCM devices**: optical is device 1 per alsa-lib, analog presumably device 0. They can play at the same time, even at different rates, and no mixer switch is involved.
- Its **analog out supports only 48/96 kHz (no 44.1)**, so the analog feed needs resampling.
- Its optical out does 44.1/48 kHz and sends 16 bits, so it can be bit-perfect for AirPlay.

**Several NICs on one subnet: workable, with care.**
- It works with `arp_ignore=1`, `arp_announce=2`, loose `rp_filter`, IPv6 off and (ideally) per-source policy routing.
- The real risk is mDNS: avahi's open multi-homed rename bug, and clients connecting to the wrong instance's IP. Current shairport-sync handles the second when bound with `general.address`. That, and the claim that instances can share one IP on different ports, belong to the shairport-sync subtopic.

**MacBook host:** no MacBook Pro-specific USB-audio xrun reports found. Disable USB autosuspend, and keep full-speed DACs off single-TT hubs.

## Key Findings

- **`devN:` copies one node at start**
  - The prestart hook `stat`s each path and `die`s if it is missing. It then `mknod`s a copy with mode 0660 by default and uid/gid mapped through the idmap.
  - It allows only that exact `c major:minor` in the cgroup.
  - Adding a device to a running container arrived in PVE 9.0 (LXC 6.0.4). Removing or editing one is not implemented.
  - Sources: pve-container source, [Roadmap](https://pve.proxmox.com/wiki/Roadmap), [pct.conf](https://pve.proxmox.com/pve-docs/pct.conf.5.html).
- **A `/dev/snd` directory bind survives replug and renumbering**
  - A forum user's LXC kept playing after a USB reconnect ([Proxmox forum](https://forum.proxmox.com/threads/lxc-and-passing-usb-audio.100670/)).
  - A 2026 write-up switched from `devN:` to this after a host reboot left its container down with "Device /dev/snd/pcmC2D0c does not exist" ([bthek1 2026-10](https://bthek1.github.io/bthek1_blog/posts/webcam_container_boot.html)).
- **Permissions**
  - `/dev/snd` nodes show as `nobody:nogroup` unless gid 29 is mapped.
  - The mapping is `u 0 100000 65536` / `g 0 100000 29` / `g 29 29 1` / `g 30 100030 65506`.
  - Container root is not in `audio`, and ALSA then says "No such device" rather than a permission error.
  - Alternative: a host udev rule giving only the DAC's nodes `MODE="0666"`.
  - Sources: [OHF LVA #439](https://github.com/OHF-Voice/linux-voice-assistant/discussions/439), [Proxmox forum](https://forum.proxmox.com/threads/configure-secondary-usb-to-ethernet-nic-for-use-in-lxc-container.164503/).
- **Stable names**
  - Pin the card ID on the host with `snd-usb-audio` `vid=/pid=/index=/id=` options, or with a udev rule setting `ATTR{id}` (the attribute is writable per `sound/core/init.c`). This matters if two identical DACs would both be called `HD`.
  - No udev runs in the container, so use raw ALSA, not PipeWire.
- **X-Fi HD identity**
  - USB IDs `041e:30d7` (X-Fi HD) or `041e:3232` (SBX revision), both model SB1240, USB class `01-01-00`, full speed.
  - Kernel `sound/usb` quirk tables have no entries for either ID.
  - alsa-lib's `USB-Audio.conf` maps iec958 for "USB Sound Blaster HD" to device 1.
  - The mixer has only `PCM` and `PCM Capture Source`; there is no IEC958 switch ([ALSA wiki](https://alsa.opensrc.org/Usb-audio/)).
- **X-Fi HD rates**
  - Analog: 48/96 kHz only.
  - S/PDIF: 44.1/48 kHz per the ALSA wiki, or 44.1/48/96 kHz per a 2012 review; 16 bits on the wire.
  - USB transfer is asynchronous per the 2012 review, not checked against the device descriptors ([marlene-d](http://marlene-d.blogspot.com/2012/01/creative-labs-soundblaster-x-fi-hd-usb.html)).
- **X-Fi HD quirks**
  - Old hang reports: a beep-freeze with `usb_set_interface -32` (2012) and a stuck state across warm reboots (2014). Status on modern kernels is unknown.
  - A 2026 report says the card is not always detected after boot under PipeWire.
  - "Not enough bandwidth" errors appeared behind a Raspberry Pi 4 hub.
  - Recent `aplay -l` shows three playback devices; device 2's role is unknown.
- **`netN`**
  - Current pve-container allows up to 32 interfaces (old docs say 10). Each is a veth with its own MAC.
  - Proxmox auto-generates MACs and saves them in the config; set them explicitly if you use DHCP reservations.
  - Put `gw=` on net0 only.
  - Proxmox rewrites `/etc/network/interfaces`, but keeps extra lines in *static* stanzas. You can opt out with `.pve-ignore.interfaces`.
- **ARP flux and `rp_filter`**
  - By default the kernel answers ARP for any local IP on any interface.
  - Set `arp_ignore=1`, `arp_announce=2` and `rp_filter=2` in `/etc/sysctl.d/`; Debian 13 no longer reads `/etc/sysctl.conf`. `/proc/sys/net` is writable in Proxmox LXCs.
  - Policy routing per source IP makes outgoing traffic symmetric. It is required if the Proxmox firewall's `ipfilter` is on.
- **mDNS on a host with several interfaces**
  - [avahi#117](https://github.com/avahi/avahi/issues/117) (spurious name conflicts) is still open; a fix PR, [#982](https://github.com/avahi/avahi/issues/982), is pending.
  - It is mostly triggered by IPv6 and address churn. IPv4 self-echoes on another interface are dropped as martians.
  - Use IPv4 only, static addresses, one avahi, and no systemd-resolved mDNS.
  - With the default single hostname, clients can connect to the wrong IP. Current shairport-sync publishes a hostname per instance when `general.address` is set (other subtopic).
- **MacBookPro14,3 host**
  - USB "works out of the box". Thunderbolt power management is incomplete. Wi-Fi does not work, so wired Ethernet shares the USB-C ports with the DACs.
  - A 2017 MacBook Pro on kernel 6.17 needed `usbcore.autosuspend=-1` before USB 3 devices would enumerate.
  - The X-Fi is a full-speed device: give each DAC its own port or use a multi-TT hub.
  - Sources: [Dunedan/mbp-2016-linux](https://github.com/Dunedan/mbp-2016-linux), [Mint forum 2026-03](https://forums.linuxmint.com/viewtopic.php?t=465296).

## Details

- [lxc-usb-audio-passthrough.md](./lxc-usb-audio-passthrough.md) — `devN:` vs bind mount (from the source), idmap math, udev alternatives, stable card naming, and a container recipe. Read it when writing `create-container.sh`.
- [lxc-networking.md](./lxc-networking.md) — `netN` syntax and limits, how Proxmox writes the interfaces file, ARP flux, `rp_filter` and sysctls, policy routing, the firewall `ipfilter` interaction, and avahi pitfalls.
- [xfi-hd-linux.md](./xfi-hd-linux.md) — IDs, evidence of class compliance, PCM layout, rate table, mixer controls, quirks, and a 5-minute checklist for the real unit.
- [macbook-host-usb.md](./macbook-host-usb.md) — host USB power management, hub and TT bandwidth, the clock/async question, and xruns in LXC.

## Open Questions / Gaps

- What X-Fi HD device 2 is. I also found no `stream*` or `lsusb -v` dump confirming rates or the async sync type; the sources disagree slightly on S/PDIF 96 kHz. Run the checklist on the real unit.
- Whether the 2012-era X-Fi hangs still happen on kernel 6.17. There are no recent reports either way.
- Whether the `PCM` mixer control scales the S/PDIF output. Set it to 0 dB regardless.
- The udev `ATTR{id}` rename is inferred from kernel source, not tested.
- Whether several NICs are needed at all. shairport-sync's current docs say instances on one IP with different ports work; older discussions say clients confuse them. That is the shairport-sync subtopic's call.
- No MacBook Pro-specific xrun data found. The host advice is general USB-audio practice.

## Sources

- **Proxmox source and docs**
  - [pve-container source](https://github.com/proxmox/pve-container): `Config.pm`, `LXC.pm`, `lxc-pve-prestart-hook`, `Setup/Debian.pm`, `Setup/Base.pm`. Master, fetched 2026-11-29.
  - [pct.conf(5)](https://pve.proxmox.com/pve-docs/pct.conf.5.html), [pct chapter](https://pve.proxmox.com/pve-docs/chapter-pct.html), [Roadmap](https://pve.proxmox.com/wiki/Roadmap), [Upgrade 8 to 9](https://pve.proxmox.com/wiki/Upgrade_from_8_to_9), [PVE firewall](https://pve.proxmox.com/pve-docs/chapter-pve-firewall.html).
- **Kernel, ALSA and systemd**
  - Kernel [ip-sysctl](https://docs.kernel.org/networking/ip-sysctl.html), [sysctl/net](https://docs.kernel.org/admin-guide/sysctl/net.html), [ALSA configuration guide](https://docs.kernel.org/sound/alsa-configuration.html), and `sound/usb/*.c` / `sound/core/init.c` (master).
  - [alsa-lib USB-Audio.conf](https://github.com/alsa-project/alsa-lib/blob/master/src/conf/cards/USB-Audio.conf).
  - systemd `50-default.conf` and `systemd-sysctl.service.in`.
- **X-Fi HD**
  - [ALSA wiki Usb-audio](https://alsa.opensrc.org/Usb-audio/); [marlene-d review 2012](http://marlene-d.blogspot.com/2012/01/creative-labs-soundblaster-x-fi-hd-usb.html).
  - [alsa-user 2012](https://www.spinics.net/linux/fedora/alsa-user/msg10669.html); pulseaudio-discuss [2014](https://lists.freedesktop.org/archives/pulseaudio-discuss/2014-January/019912.html) and [2016](https://lists.freedesktop.org/archives/pulseaudio-discuss/2016-October/027001.html).
  - Ubuntu bugs [1036979](https://bugs.launchpad.net/ubuntu/+source/alsa-driver/+bug/1036979) and [1191898](https://bugs.launchpad.net/ubuntu/+source/alsa-driver/+bug/1191898).
  - [RPi forum 2021](https://forums.raspberrypi.com/viewtopic.php?t=326190); [Zorin forum 2026](https://forum.zorin.com/t/usb-soundcard-creative-sound-blaster-hd-not-always-recognized-after-boot/66177).
  - linux-hardware.org [30d7](https://linux-hardware.org/?id=usb:041e-30d7) and [3232](https://linux-hardware.org/?id=usb:041e-3232).
- **LXC field reports**
  - Proxmox forum threads ([126436](https://forum.proxmox.com/threads/pass-usb-audio-card-through-to-unprivileged-lxc-container.126436/), [100670](https://forum.proxmox.com/threads/lxc-and-passing-usb-audio.100670/), [138310](https://forum.proxmox.com/threads/playing-audio-in-a-lxc-container.138310/), [120821](https://forum.proxmox.com/threads/lxc-usb-passthrough-hot-plug-permissions.120821/), [28935](https://forum.proxmox.com/threads/process-hiding-in-lxc-hidepid-proc-mount-option.28935)).
  - [bthek1 2026-10](https://bthek1.github.io/bthek1_blog/posts/webcam_container_boot.html); [thul.org 2026-11](https://blog.thul.org/technik/hardware/lxc-container-durch-usb-audio-device-starten-und-stoppen/); [OHF LVA #439](https://github.com/OHF-Voice/linux-voice-assistant/discussions/439); [RunBook Academy](https://runbook.academy/courses/proxmox/lessons/x-lxc-device-passthrough/).
- **mDNS**
  - [avahi#117](https://github.com/avahi/avahi/issues/117), [avahi#982](https://github.com/avahi/avahi/issues/982), [CachyOS#284](https://github.com/CachyOS/CachyOS-Settings/issues/284).
  - shairport-sync [RunningMultipleInstances.md](https://github.com/mikebrady/shairport-sync/blob/master/ADVANCED%20TOPICS/RunningMultipleInstances.md), [mdns_avahi.c](https://github.com/mikebrady/shairport-sync/blob/master/mdns_avahi.c), [discussion #1444](https://github.com/mikebrady/shairport-sync/discussions/1444) (pointers only, for the other subtopic).
- **MacBook host**
  - [Dunedan/mbp-2016-linux](https://github.com/Dunedan/mbp-2016-linux); [Mint forum 2026-03](https://forums.linuxmint.com/viewtopic.php?t=465296); [macbook-omarchy-fixes](https://github.com/4rchimedes/macbook-omarchy-fixes); [LinuxMusicians 2024](https://linuxmusicians.com/viewtopic.php?t=26865); [EE Times multi-TT](https://www.eetimes.com/usb-2-0-multi-tt-hubs-outperform-single-tt-hubs).
