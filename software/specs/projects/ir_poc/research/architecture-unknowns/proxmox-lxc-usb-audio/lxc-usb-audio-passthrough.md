# USB audio into an unprivileged Proxmox VE 9 LXC

Researched 2026-11-29. Primary sources: `proxmox/pve-container` source (GitHub mirror, master, fetched 2026-11-29), Proxmox docs and roadmap, kernel docs and source, plus forum and blog reports.

## The two mechanisms

### A. Proxmox `devN:` passthrough (PVE ≥ 8.1)

**Config syntax**, from [pct.conf(5)](https://pve.proxmox.com/pve-docs/pct.conf.5.html):
```
dev[n]: [[path=]<Path>] [,deny-write=<1|0>] [,gid=<integer>] [,mode=<Octal access mode>] [,uid=<integer>]
    Device to pass through to the container
```
- The CLI form is `pct set <id> -dev0 /dev/snd/controlC1,gid=29,mode=0660`.
- **Up to 256 entries.** The source has `my $MAX_DEVICES = 256;` (pve-container `src/PVE/LXC/Config.pm`).

**History**, from the [Roadmap](https://pve.proxmox.com/wiki/Roadmap):
- 8.1 added "Support device passthrough for containers. The new `dev0`/`dev1`/... options take the path of host device. ... For now, the option cannot be set in the GUI".
- A later 8.x release added GUI support ("API and CLI already supported device passthrough since Proxmox VE 8.1") and an option "to pass through devices in read-only mode".
- 9.0, with LXC 6.0.4: "Allow hotplugging devices to running containers. Removing or editing existing devices of a running container is currently not implemented."

**How it works**, read from pve-container master:
- `lxc-pve-prestart-hook` mounts a tmpfs at `/var/lib/lxc/<vmid>/passthrough`.
- For each `devN` it runs `stat($path)` and `die "Could not get mode or device ID of $absolute_path\n"` if the node is missing. So **the container will not start if the device is absent.**
- `create_passthrough_device_node()` runs `mknod`s a copy with the same major:minor, `chmod` (default `0660`, or `mode=`), and `chown` to `uid`/`gid` *mapped through the container's idmap* (`map_ct_uid_to_host`/`map_ct_gid_to_host`).
- `LXC.pm` emits **`lxc.cgroup2.devices.allow = c <major>:<minor> rw` for that exact minor only**.

**Consequences:**
- devN handles the unprivileged ownership problem by itself: `gid=29` makes the node `root:audio` inside the container, with no `lxc.idmap` needed.
- **It is a snapshot of one major:minor taken at container start.** ALSA minors are dynamic on this kernel. Example: forum listings show `controlC1` as `116, 21`, `116, 14` or `116, 3`, where the static scheme would always be 32. So after a USB replug the device gets a new minor. The container keeps a stale node, and the cgroup rule does not cover the new minor. Recovery needs a container restart.
- **ALSA card numbers race at boot.** A 2026 write-up reports a Proxmox host reboot left a container down with `Device /dev/snd/pcmC2D0c does not exist` because the card number changed ([bthek1 blog, 2026-10-12](https://bthek1.github.io/bthek1_blog/posts/webcam_container_boot.html)). The same problem with an amp that switches its USB DAC on and off: "Leider verweigert der Container den Start, wenn die Devices ... zum Startzeitpunkt noch nicht vorhanden sind" ("unfortunately the container refuses to start if the devices ... don't exist yet at start time"). That author built a udev+systemd unit to start and stop the container when the DAC appears ([thul.org, 2026-11-21](https://blog.thul.org/technik/hardware/lxc-container-durch-usb-audio-device-starten-und-stoppen/)).
- **devN paths must be real nodes.** A `/dev/snd/by-id/...` symlink would be stat'ed through to the real device, but the copy is created *at the symlink's path* inside the container (`$passthrough_dir . $device->{path}`). ALSA only looks for `controlC<N>` and `pcmC<N>D<M>p`, so a node at that path is useless to it. This is inferred from the source; I did not test it.

**Verdict:** devN is fine for static devices (GPUs). It is the wrong tool for a USB DAC that must survive reboot and replug without manual fixes, which the functional spec requires.

### B. Legacy raw LXC keys: bind the whole `/dev/snd` directory (recommended)

```
lxc.cgroup2.devices.allow: c 116:* rwm
lxc.mount.entry: /dev/snd dev/snd none bind,optional,create=dir
```
- Proxmox passes `lxc.*` lines in `/etc/pve/lxc/<id>.conf` straight to LXC: "It is possible to add low-level, LXC style configuration directly ... The settings are passed directly to the LXC low-level tools." ([pct docs](https://pve.proxmox.com/pve-docs/chapter-pct.html)).
- **`pct set`/`pct create` cannot write these keys.** Append them to the file. Only `root@pam` may write raw `lxc.*` keys ([bthek1 blog](https://bthek1.github.io/bthek1_blog/posts/webcam_container_boot.html), which says the PVE API refused its non-root token). Running `create-container.sh` as root on the host is fine.
- `116` is the ALSA character major (`crw-rw---- 1 root audio 116, ...` in every listing, e.g. [Proxmox forum](https://forum.proxmox.com/threads/pass-usb-audio-card-through-to-unprivileged-lxc-container.126436/)). `116:*` covers every current and future ALSA minor, so replugs and renumbering are covered.
- `optional`: a missing source is skipped and the container still boots. The `/dev/snd` directory always exists on this host anyway, because the MacBook's HDA and HDMI cards are present.
- **The directory bind follows hotplug.** New nodes created on the host appear inside. A Proxmox forum user in an LXC: "When I disconnect the usb device and reconnect it, I can still play sound from the LXC and `aplay -l` still displays correctly" (the breakage they hit was one level further down, in a nested Docker container) ([Proxmox forum, LXC and passing USB audio](https://forum.proxmox.com/threads/lxc-and-passing-usb-audio.100670/)). The 2026 write-up agrees: "Binding the whole `/dev/snd` directory rather than individual nodes makes the card number irrelevant ... A mic plugged in after boot shows up too" ([bthek1](https://bthek1.github.io/bthek1_blog/posts/webcam_container_boot.html)).
- Contrast: binding a *single node* (`/dev/usb/hiddev0`) breaks on replug ([Proxmox forum, SOLVED thread](https://forum.proxmox.com/threads/lxc-usb-passthrough-hot-plug-permissions.120821/)). The general rule is "the device node was placed into the container's mount namespace when the container started ... Nothing propagates that new node" ([RunBook Academy, verified against PVE 9.2.4](https://runbook.academy/courses/proxmox/lessons/x-lxc-device-passthrough/)). That applies to single-node mounts and devN. A directory bind of devtmpfs is different, because it is a view of the live host directory.
- **Downside:** the container can see every host sound card's nodes. Whether it can *open* them depends on permissions (next section).

## Permissions in an unprivileged container (the `audio` group)

- Host nodes are `root:audio` (gid 29), mode `0660`. On the Proxmox host `audio` is gid 29 ([Proxmox forum](https://forum.proxmox.com/threads/pass-usb-audio-card-through-to-unprivileged-lxc-container.126436/): "Group audio with GID=29"). In the Debian 13 container `audio` is also gid 29, since that is Debian's static base-passwd group. Without a mapping they show up inside as `nobody:nogroup`, unopenable ([Proxmox forum 2023](https://forum.proxmox.com/threads/playing-audio-in-a-lxc-container.138310/)).
- A pitfall: "Container root is not in `audio`, and ALSA then says 'No such device', not 'permission denied' — test as the service user." ([linux-voice-assistant discussion #439, 2026-10](https://github.com/OHF-Voice/linux-voice-assistant/discussions/439))

**Option 1 (recommended): map gid 29 straight through.** Host `/etc/subgid` gets an extra line `root:29:1`. In `/etc/pve/lxc/<id>.conf`:
```
lxc.idmap: u 0 100000 65536
lxc.idmap: g 0 100000 29
lxc.idmap: g 29 29 1
lxc.idmap: g 30 100030 65506
```
- The ranges must cover 0–65535 with no gaps: 29 + 1 + 65506 = 65536.
- The pattern is the one in [OHF linux-voice-assistant #439](https://github.com/OHF-Voice/linux-voice-assistant/discussions/439) ("lxc.idmap: g 29 29 1 plus root:29:1 in /etc/subgid"). A Rocky container in the [Proxmox forum](https://forum.proxmox.com/threads/configure-secondary-usb-to-ethernet-nic-for-use-in-lxc-container.164503/) uses the same layout with gid 63: `g 0 100000 63` / `g 63 29 1` / `g 64 100064 65472`.
- Then run the service user with `SupplementaryGroups=audio` (or add it to the group).
- Inference: add the idmap before the first boot if you can. The template rootfs is extracted with the default map, and any file already owned by container gid 29 would show as unmapped afterwards. Debian rootfs has little or nothing owned by `audio`, so the risk is low.
- Replugged nodes are recreated by host udev as `root:audio 0660` again, so the mapping keeps working with no extra rule.

**Option 2: host udev rule making only the DAC's nodes world-accessible.** Use `MODE="0666"`, matched on the USB vendor and product ID, plus the ALSA timer. No idmap is needed, and the container still cannot open the host's other cards ([bthek1](https://bthek1.github.io/bthek1_blog/posts/webcam_container_boot.html)). An older forum example: `SUBSYSTEMS=="usb", ATTRS{idVendor}=="152a", ATTRS{idProduct}=="85dd", MODE="0666", GROUP="audio"` ([Proxmox forum](https://forum.proxmox.com/threads/lxc-and-passing-usb-audio.100670/)). It is simpler, but any container user can open the DAC.

**Option 3: devN with `gid=29,mode=0660`.** It is clean for permissions but fails on reboot and replug as described above.

## Stable naming across reboot and replug

- **Inside the container, address the DAC by ALSA card ID, never by number.** For example `hw:CARD=HD,DEV=1` (X-Fi optical) or `plughw:CARD=HD,DEV=0` (X-Fi analog, needs resampling to 48k). "ALSA can address a card by its id string instead ... the camera's card id, stable across boots" ([bthek1](https://bthek1.github.io/bthek1_blog/posts/webcam_container_boot.html)).
- **No udev runs in the container.** "There is no udev in the container, so it never discovers the card" was the PipeWire failure mode in [#439](https://github.com/OHF-Voice/linux-voice-assistant/discussions/439). shairport-sync with the ALSA backend opens the PCM by name, so this does not matter. Do not add PipeWire/PulseAudio.
- **Two identical DACs** (e.g. two X-Fi HDs) would both want ID `HD`; the second becomes `HD_1` in probe order. Fix it on the host:
  - The card ID is writable at runtime: `sound/core/init.c` has `static DEVICE_ATTR_RW(id);` with `id_store()`, which validates characters and uniqueness (`-EEXIST`). A host udev rule can therefore set `ATTR{id}` on `SUBSYSTEM=="sound", KERNEL=="card*"` matched by `ATTRS{serial}` (the X-Fi has a serial such as `000004Jt` ([ALSA wiki](https://alsa.opensrc.org/Usb-audio/))). This is inferred from the source; I did not test a rule.
  - Or use module options. `snd-usb-audio` has `index`, `id`, `vid`, `pid` arrays (`module_param_array(index ...)`, `(id ...)`, `(vid ...)`, `(pid ...)` in `sound/usb/card.c`), so `options snd-usb-audio vid=0x041e pid=0x30d7 index=5 id=XFiHD` pins number and ID for one model.
  - The snd core `slots=` option reserves indexes ([kernel ALSA configuration guide](https://docs.kernel.org/sound/alsa-configuration.html): "The slots option is especially useful for avoiding the possible hot-plugging and the resultant slot conflict").
  - Card IDs are at most 15 characters (`char id[16]`).
- **Inference: pinning the card number** (via `index=`) is only needed if something addresses cards by number. With the directory bind and name-based addressing, nothing does.

## Recommended container recipe (for `proxmox/create-container.sh`)

```sh
# host, once
grep -q '^root:29:1$' /etc/subgid || echo 'root:29:1' >> /etc/subgid

pct create $CTID local:vztmpl/debian-13-standard_*.tar.zst \
  --unprivileged 1 --hostname stereo --onboot 1 --features nesting=1 \
  --net0 name=eth0,bridge=vmbr0,hwaddr=$MAC0,ip=$IP0/24,gw=$GW,type=veth \
  --net1 name=eth1,bridge=vmbr0,hwaddr=$MAC1,ip=$IP1/24,type=veth   # ... one per AirPlay target

cat >> /etc/pve/lxc/$CTID.conf <<'EOF'
lxc.cgroup2.devices.allow: c 116:* rwm
lxc.mount.entry: /dev/snd dev/snd none bind,optional,create=dir
lxc.idmap: u 0 100000 65536
lxc.idmap: g 0 100000 29
lxc.idmap: g 29 29 1
lxc.idmap: g 30 100030 65506
EOF
```
- `--features nesting=1` is optional here; I did not research whether it is needed. Proxmox says nesting "is also required by systemd to isolate services" ([pct.conf](https://pve.proxmox.com/wiki/Linux_Container)), so keep it.
- Networking details are in [lxc-networking.md](./lxc-networking.md).
- `stereo doctor` should check, as the service user, that `/dev/snd/controlC*` for card `HD` can be opened, e.g. `aplay -L | grep CARD=HD` and `amixer -c HD`.
- What still needs care is **application-level replug handling**. When the DAC disappears mid-stream, ALSA writes fail. shairport-sync must be restarted or must reopen on the next session. The thul.org author killed shairport-sync because it "mit dem plötzlichen Verschwinden seines Ausgabe-Devices mehr als unglücklich war" ("was more than unhappy about its output device suddenly disappearing") ([thul.org](https://blog.thul.org/technik/hardware/lxc-container-durch-usb-audio-device-starten-und-stoppen/)). The supervisor should watch for the card and restart the affected instance. That is in the shairport-sync / service-design lane.
