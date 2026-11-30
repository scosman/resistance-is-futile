# USB audio on the MacBookPro14,3 Proxmox host: clock, xrun and USB notes

Researched 2026-11-29. The host is "cellar": MacBookPro14,3 (15-inch 2017), kernel 6.17.2-1-pve, with only USB-C/Thunderbolt 3 ports. **I found no report specific to "USB audio xruns on a MacBook Pro running Linux".** What follows is the set of MBP-on-Linux USB facts that could affect a USB DAC, plus generic USB audio failure modes and how they map onto this host.

## Platform status

- From [Dunedan/mbp-2016-linux](https://github.com/Dunedan/mbp-2016-linux) (the community state-of-Linux page for 2016/2017 MBPs, which assumes Linux ≥ 5.4):
  - **USB: "Works out of the box."**
  - **Thunderbolt: "Works out of the box. Up to now power management support for the Thunderbolt controllers isn't complete yet"**
  - **Wi-Fi on MacBookPro14,3 (BCM43602): not working.** The host is presumably on wired Ethernet through a USB-C/Thunderbolt adapter. That adapter then shares the USB-C ports and controllers with the DACs, so keep it in mind when placing devices.
  - "For the rest of the MacBook Pro models the audio via HDMI or any USB-connected audio device is working".
  - Internal audio on 14,3 works only with the out-of-tree [davidjo/snd_hda_macbookpro](https://github.com/davidjo/snd_hda_macbookpro) CS8409 patch. That matches the functional spec's fallback note. On Proxmox, building it as a DKMS module needs the matching `proxmox-headers` for every kernel update (inference).
- **USB 3 ports falling asleep on a 2017 MBP with kernel 6.17.** A Linux Mint 22.3 user on a 13-inch 2017 MBP (kernel `6.17.0-14-generic`) found USB 3 devices did not enumerate until `sudo lsusb -v` "wakes up" the controller. The fix: "`usbcore.autosuspend=-1` in the grub kernel parameters helped. I think the USB3 port just fell asleep right away" ([Linux Mint forum, 2026-03](https://forums.linuxmint.com/viewtopic.php?t=465296)). That was a different model (13-inch) and storage devices, but it is the same Thunderbolt/xHCI generation and kernel series as cellar.
- **Thunderbolt and xHCI runtime PM on 2016/2017 MBPs.** One fix collection notes that on these models "the Thunderbolt controller and anything sharing its PCIe root complex (the xHCI USB controller, in particular)" can idle into low-power states via runtime PM. Its fix sets `d3cold_allowed=0` and `power/control=on` for those PCI devices ([4rchimedes/macbook-omarchy-fixes](https://github.com/4rchimedes/macbook-omarchy-fixes)). That repo is about suspend/resume. A server that never suspends mostly avoids it, but runtime PM of an idle controller still applies.

**Recommendation (host, low cost):**
- Add `usbcore.autosuspend=-1` to the Proxmox kernel command line. For systemd-boot/ZFS installs use `/etc/kernel/cmdline` + `proxmox-boot-tool refresh`; for GRUB installs, `/etc/default/grub`. This is inference from standard Proxmox practice; I did not research it in this session.
- Alternatively, a udev rule `ATTR{power/control}="on"` for the DAC's USB device and the xHCI PCI functions.
- Check with `cat /sys/bus/usb/devices/*/power/control` and `lspci -vv` for the xHCI device.
- Generic Linux USB audio advice also points at USB autosuspend: a USB-audio user's digital crackle stopped after `options usbcore autosuspend=-1` ([LinuxMusicians, 2024-03](https://linuxmusicians.com/viewtopic.php?t=26865)). A ThinkPad and Thunderbolt-dock user cured DAC crackle by keeping one PCI device out of power-saving ([plumz.me, 2020](https://en.plumz.me/archives/11745/)).

## Bandwidth: full-speed DACs, hubs and transaction translators

- The X-Fi HD is a **full-speed (12 Mb/s) UAC1** device (see [xfi-hd-linux.md](./xfi-hd-linux.md)). Plugged straight into a USB-C port (with a C-to-A adapter), it talks to the xHCI root port with no hub in between.
- Behind a USB 2.0 hub, every full-speed device goes through the hub's **transaction translator(s)**:
  - A **single-TT** hub makes all full-speed devices share one 12 Mb/s budget. "In some cases only one isochronous device can operate on a classic speed bus if not enough bandwidth is available for a second isochronous device to function" ([EE Times, multi-TT vs single-TT](https://www.eetimes.com/usb-2-0-multi-tt-hubs-outperform-single-tt-hubs)).
  - **Multi-TT** hubs give each port its own TT. Check with `lsusb -v | grep -i "TT"` ([superuser](https://superuser.com/questions/437429/does-a-usb-hub-affect-performance/1354795)).
- **This exact DAC has hit the limit.** On a Raspberry Pi 4 the X-Fi HD `041e:30d7` logged "Not enough bandwidth for new device state" and "Not enough bandwidth for altsetting N" for many alt settings, and `usb_set_interface failed (-28)` ([RPi forum, 2021](https://forums.raspberrypi.com/viewtopic.php?t=326190)). The message comes from Linux `drivers/usb/host/xhci.c` on a `COMP_BANDWIDTH_ERROR`.
- **Practical rules for cellar:**
  1. Plug each full-speed DAC into its own USB-C port (via a short C-to-A adapter), or into a known **multi-TT** USB 2.0 hub.
  2. Don't hang the DACs off the same cheap hub/dock as the Ethernet adapter.
  3. Run analog and optical at 44.1/48 kHz, not 96 kHz, to keep full-speed reservations small.
  - Inference, unverified: the 15-inch 2017 MBP has two Thunderbolt 3 controllers, one per side. Putting DACs on different sides may also split them across xHCI controllers. Check with `lsusb -t`.

## Clock and drift

- A 2012 review says the X-Fi HD uses **asynchronous USB**: "the interface itself demands the data only when needed, it therefore is in complete control of the connection" ([marlene-d review](http://marlene-d.blogspot.com/2012/01/creative-labs-soundblaster-x-fi-hd-usb.html)). I did not confirm it from descriptors; check `lsusb -v` "Synch Type".
- If it is async, the DAC's crystal sets the playback rate and host USB timing jitter does not reach the DAC clock. The DAC rate will still differ slightly from the AirPlay sender's clock. shairport-sync must track that, which it does via its sync and stuffing logic (other subtopic).
- With several DACs, each runs on its own crystal. Rooms will not be sample-locked to each other, only each to the AirPlay timeline. That is normal for multi-room AirPlay.
- An old bug class to watch for: "Asynchronous USB DAC" crackling from a kernel regression (Ubuntu 2013, kernels 3.5–3.9, fixed) ([Launchpad kernel-packages](https://archive.lists.launchpad.net/kernel-packages/msg58718.html)). It is historical, but it shows async-feedback handling has regressed before. If crackle appears after a kernel update, try the previous `proxmox-kernel` before anything else.

## xruns in an LXC specifically

- The container shares the host kernel, so ALSA and `snd-usb-audio` run exactly as on bare metal. There is no virtualization layer in the audio path, which is the main reason to use LXC over a VM with USB passthrough here.
- xrun causes then come down to CPU scheduling of the shairport-sync process and USB-level issues (above). Inference: a `cores:` limit on the container plus a busy Home Assistant guest on the same host could starve the process. shairport-sync's large output buffer usually absorbs this.
- I found no MBP- or Proxmox-specific USB audio xrun reports to cite.
