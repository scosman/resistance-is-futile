# Several AirPlay 2 instances in one container, one NQPTP

Research date 2026-11-29. Versions: shairport-sync **5.6.3** (tag 2026-11-10, current `master`) and NQPTP **1.2.9** (tag 2026-10-14, current `main`). Both repos were cloned and their source read for this note. Where a statement comes from reading code rather than docs, it says so.

## Answer

Yes. This setup is now officially supported. 5.6 (2026-10-14) added "Support for multiple instances of Shairport Sync". The release notes say: "running multiple copies of Shairport Sync on the same hardware, which was not thought possible ... now seems feasible" ([5.6 release](https://github.com/mikebrady/shairport-sync/releases/tag/5.6)). NQPTP 1.2.9 is the matching "MacOS and Multiple Instance Support" release ([nqptp releases](https://github.com/mikebrady/nqptp/releases)). The upstream guide is [ADVANCED TOPICS/RunningMultipleInstances.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/ADVANCED%20TOPICS/RunningMultipleInstances.md).

The guide's examples share one IP and differ by port. It also says: "giving each instance its own `--address` instead (or as well) works the same way." The ir_poc design (one interface/IP per target, all in one network namespace) is the `--address` variant. It is the shape the code handles best, because each instance then gets its own mDNS hostname (see below).

AirPlay 2 for this design needs ≥ 5.6 / NQPTP 1.2.9. Earlier releases only worked across containers, or had the shared-clock bug described below. 5.6.3 is preferred.

## What makes an instance distinct (upstream list)

Quoted from the guide:

1. **A name**: `general.name` or `-a`. "The AirPlay menu label, and the source of the derived identity. Each instance must have a distinct name."
2. **A socket**: "a distinct `--port`, a distinct `--address`, or both. Two instances can't share one address and port."
3. **A timing clock**: "each AirPlay 2 instance needs its own clock from the companion NQPTP daemon, addressed by a shared-memory interface name derived from the instance's name (`/nqptp-<name>`)."
4. **An output device**: `alsa.output_device`. "Usually its own, though instances can share a device that permits concurrent playback (their audio is then mixed)."
5. **A D-Bus name tag**: only if built with D-Bus/MPRIS (`general.dbus_nametag` / `--dbus-nametag`, added in 5.6.3).

## Config keys and exactly what they do (5.6.3)

From the [sample config](https://github.com/mikebrady/shairport-sync/blob/5.6.3/scripts/shairport-sync.conf) and `shairport.c`:

| Key (section `general`) | CLI | Effect |
|---|---|---|
| `name` | `-a` | Service name; up to 50 chars. When `address` or `port` is set, it is also the seed for the derived device ID and NQPTP shm name (code below). |
| `address = "a.b.c.d";` | `--address=` (works, but not listed in `-h`) | "bind the listening (RTSP) socket to a single local IP address ... (Note: "interface" above only scopes the mDNS advertisement; "address" scopes the listening socket.)" `rtsp.c` passes it to `getaddrinfo()`, so an IPv4 literal binds one IPv4 socket and no IPv6 wildcard ([rtsp.c ~4436](https://github.com/mikebrady/shairport-sync/blob/5.6.3/rtsp.c)). |
| `interface = "eth1";` | none | "specify the interface on which Shairport Sync should provide its service". Resolved with `if_nametoindex()`; an unknown name is **ignored with only an `inform` log line** ("The mdns service interface ... was not found, so the setting has been ignored"). Passed to Avahi as the interface index for the service and hostname records. |
| `port = 7000;` | `-p` | RTSP port. 5.6 fixed "a bug whereby setting a specific RTSP port for AirPlay 2 was ignored". With one IP per instance, every instance can keep 7000. |
| `airplay_device_id = 0x...L;` | none | Explicit 48-bit device ID ("remember the "L" at the end"). Overrides the derived one. |
| `airplay_device_id_offset = N;` | none | Added to the default (MAC-based) ID. Setting it also turns off the name-derived ID. |
| `nqptp_shared_memory_interface_name = "/nqptp-x";` | `--nqptp-shared-memory-interface-name=` | Per-instance NQPTP clock. "Must begin with a "/", contain no other "/", and be no more than 63 characters." Derived automatically if unset (below). |
| `service_type = "airplay2";` | `--service-type=` | With the default `"auto"`, a missing NQPTP makes it fall back silently to classic AirPlay on port 5000 with "(Classic)" appended. `"airplay2"` makes it `die()` instead: "The NQPTP service can not be found ..." ([shairport.c ~2146](https://github.com/mikebrady/shairport-sync/blob/5.6.3/shairport.c)). **For a supervised service, set `airplay2` so failures are loud.** |
| `mdns_backend` | `-m` | `"avahi"` (normal), or `"metadata"` (5.6.3: services sent to the metadata feed as `ssnc/svrg` for an app with its own responder). |
| `dbus_nametag` | `--dbus-nametag` | Only matters if built with D-Bus/MPRIS. |

The config file also supports `${ENV}` substitution (5.6.x sample-config header): "This lets one shared configuration file serve several instances". The ir_poc plan generates one file per target anyway, so this is optional.

### Identity derivation (read from `shairport.c` 5.6.3, ~lines 1876-1925)

The trigger is `looks_multi_instance = (address set) || (port != 0)`. When it is true and no explicit `airplay_device_id`/`_offset` is set:

- NQPTP shm name = `"/nqptp-" + name`, with characters outside `[A-Za-z0-9._-]` replaced by `-`.
- Device ID = FNV-1a 64-bit hash of the name, masked to 48 bits, with the locally-administered bit set and the multicast bit cleared.

The AirPlay 2 / HomeKit pairing keypair is seeded **directly from the device-ID string** (`server_keypair()` in [pair_ap/pair_homekit.c ~1977](https://github.com/mikebrady/shairport-sync/blob/5.6.3/pair_ap/pair_homekit.c): `memcpy(seed, device_id, len); crypto_sign_seed_keypair(...)`). So the receiver's identity is a pure function of the device ID. A rebuilt container with the same config keeps the same identity, and Home app membership survives.

Without `address`/`port`, the default device ID comes from the MAC of the **first up, running, non-loopback interface `getifaddrs()` returns** (`common.c ~2322`). In a multi-NIC container that is order-dependent, which is one more reason to set `address`.

**Pitfall (inference):** the derived ID is keyed on the *display name*. Renaming a target ("Stereo" → "Front Room") gives it a new device ID and keypair. To Apple devices it is a new speaker, so the Home app entry and room assignment must be redone. If renames should be cheap, have `stereo` write an explicit, stable `airplay_device_id` per target (e.g. hashed from the config key rather than the label, keeping the locally-administered bit pattern).

## NQPTP: one daemon, many clients

- "NQPTP is multi-client. Run **one** NQPTP for the machine ... **Do not run one NQPTP per instance**; they would contend for ports 319/320." ([guide](https://github.com/mikebrady/shairport-sync/blob/5.6.3/ADVANCED%20TOPICS/RunningMultipleInstances.md))
- Why per-instance clocks matter. NQPTP commit `1c4c127` (2026-09-01, included in 1.2.9) explains: before it, "When a room leaves the group, its shairport-sync sends a bare "T" ... zeroing the master clock that every OTHER instance on the host was still reading. Those instances stopped writing audio and never recovered: no error, no log line, just silence." This is the same symptom as the 2025 bare-metal report in [discussion #2059](https://github.com/mikebrady/shairport-sync/discussions/2059) ("When multiple instances are being streamed to simultaneously, and one of them is then disconnected from, all of the instances' audio ceases"). In 1.2.9, state is held per client name, and "an incoming PTP packet is offered to every client that has that sender in its own timing peer group". It ships a regression test, `test-multi-client-isolation.py`.
- Limits (from `nqptp.h`, 1.2.9): `MAX_CLIENTS 16`, `MAX_CLOCKS 64`, `MAX_OPEN_SOCKETS 16`. Three or four targets are well within these.
- NQPTP binds UDP 319/320 with `getaddrinfo(NULL, AI_PASSIVE)` on every family that is available. So it listens on **all addresses/interfaces**, IPv4 and IPv6 (`nqptp-utilities.c open_sockets_at_port`). There is no per-interface binding and none is needed.
- Shm handoff. Shairport sends `"T"` to NQPTP's control port (localhost:9000), and NQPTP then creates `/dev/shm/nqptp-<name>`. 5.6.3 retries the open for 0.5 s so a brand-new name does not "silently fall back to classic AirPlay on port 5000" (`shairport.c ~2127`). Everything lives in one container, so `/dev/shm` is shared automatically. The Docker `ipc: host` advice does not apply.
- SMI version must match: both are `smi11` in 5.6.x / 1.2.9. 5.6 release notes: "update and install NQPTP first, then update and install Shairport Sync. Then, restart NQPTP and Shairport Sync, in that order." A mismatch is a `die()` at startup with a clear message. **Pin both versions together in `install.sh`.**
- NQPTP service file (1.2.9 `nqptp.service.in`): `DynamicUser=yes`, `AmbientCapabilities=CAP_NET_BIND_SERVICE`, `LimitRTPRIO=6`, `Before=shairport-sync.service`. Whether `DynamicUser` and ambient caps behave in an unprivileged Proxmox LXC belongs to the Proxmox subtopic. I did not verify it.

## mDNS / Avahi per-interface behaviour

- **One Avahi for the whole container.** "multiple Avahi daemons in one network namespace collide: mDNS allows only one responder per host ... only one room ends up discoverable and the rest silently do not." All instances register through the single system `avahi-daemon` over D-Bus. Note that this **does** require the system D-Bus to be running in the container, even if shairport is built without its own D-Bus interface. That is how Avahi clients talk to the daemon.
- **The "wrong address" problem and how 5.6.3 fixes it.** With `address` set, `mdns/mdns_avahi.c` publishes an extra A/AAAA record for a per-instance hostname `shairport-<ip-with-dashes>-<port>.local` → that IP. It uses `AVAHI_PUBLISH_NO_REVERSE` and points the service's SRV record at it. The code comment states the bug this avoids: with the default host, "every instance on the host resolves to the same address no matter which one it is bound to: clients discover distinct service names but can end up connecting to a different instance than the one they selected." ([mdns_avahi.c ~276-345](https://github.com/mikebrady/shairport-sync/blob/5.6.3/mdns/mdns_avahi.c)). If the record fails to publish, it falls back to the default host and logs only at debug level 1.
  - Consequence: **always set `address`** in the ir_poc config, not just `interface`. With only `interface`, the SRV target is the shared container hostname, whose A records are every interface's IP.
- **`interface`** limits the service records (and the per-instance hostname record) to one interface index. On a single bridge/subnet this is optional, because every interface sees the same multicast traffic. Setting it to the instance's own NIC is harmless and matches the intent. An unknown interface name is silently ignored (see above).
- **Avahi scope.** The guide advises: "scope it to your LAN interface (`allow-interfaces=` in `avahi-daemon.conf`) to keep discovery clean." In ir_poc that means listing exactly the per-target NICs (e.g. `allow-interfaces=eth0,eth1,eth2`).
- **Several NICs on one subnet (inference, partly from reading Avahi source).** Avahi registers its host address records per interface. In `avahi-core/server.c handle_conflict()`, an incoming record that equals one of the daemon's own entries counts as "ours" and is not a conflict. Seeing its own eth1 announcement arrive on eth0 should therefore *not* cause "Host name conflict, retrying with host-2". I found no report confirming or refuting this for same-subnet multi-NIC containers. **Verify in the real container** by watching `journalctl -u avahi-daemon` for "Host name conflict". ARP flux / reply-interface routing for several NICs on one subnet belongs to the Proxmox subtopic.
- **systemd-resolved.** Its mDNS responder fights Avahi; iOS 18.4 discovery broke this way ([#2010](https://github.com/mikebrady/shairport-sync/issues/2010), from `ux_stack.md`). Make sure `systemd-resolved` is absent, or has `MulticastDNS=no`, in the container.
- **Alternative.** `mdns_backend = "metadata"` lets `stereo` publish the services itself (e.g. with python-zeroconf) from the `svrg` items: "Lines `service=`, `name=`, `port=`, then `txt=<key=value>` per TXT record. Read the feed (e.g. open the metadata pipe) before starting Shairport Sync." ([METADATA CODES.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/METADATA%20CODES.md)). It is new in 5.6.3 and removes the Avahi/D-Bus dependency, but `stereo` then owns mDNS correctness (per-instance hostnames, TTLs, goodbyes). Not recommended for the POC. It is a fallback if Avahi misbehaves with multiple NICs.

## Per-session sockets and the timing peer list

- After RTSP accepts on the bound address, all per-session sockets bind to the address the connection arrived on (`conn->self_ip_string`). This covers event, control, timing, buffered-audio data and realtime ports (`bind_socket_and_port(..., conn->self_ip_string, ...)` throughout `rtsp.c` SETUP). Instances therefore don't collide on dynamic ports.
- **But** the SETUP reply's `timingPeerInfo.Addresses` lists the connection's own IP **plus every up, non-loopback address on the host** (`rtsp.c ~2616-2650`). In ir_poc all of these sit on the same LAN subnet and NQPTP listens on all of them, so this should be harmless. It does mean IPv6 addresses (link-local and global) are advertised as timing peers unless IPv6 is disabled. [#2343](https://github.com/mikebrady/shairport-sync/issues/2343) (open, 2026-11-12) reports that on a **multi-homed** host a HomePod leader "may (and usually does) try to sync to an unreachable address"; an earlier fix for this (PR #1813) was backed out. That only bites when interfaces span different subnets.

## IPv6

- User reports: "Not Responding" / Siri problems fixed by disabling IPv6 and re-adding ([#1869](https://github.com/mikebrady/shairport-sync/issues/1869), in `ux_stack.md`). An independent NixOS AirPlay 2 config commit lists "disable IPv6, since Shairport Sync doesn't work with it for some reason" ([CCCHH nix-infra](https://git.hamburg.ccc.de/bendodroid/nix-infra/commit/c72b30aa6a30186eed46999cc1c5b35e0b58c934)).
- With `address` set to an IPv4 literal, the RTSP listener and per-instance hostname are IPv4-only (code reading). IPv6 still appears in Avahi's default host records and in `timingPeerInfo` unless it is disabled.
- **Recommendation:** disable IPv6 on the container NICs (Proxmox subtopic owns the sysctl) and set `use-ipv6=no` in `avahi-daemon.conf`.

## Other same-host pitfalls found

- **Grouping two instances from one iPhone.** This works with NQPTP 1.2.9 per-client clocks (above). Volume caveat: in a group, the iPhone sends per-device volume, but "recent versions of AirPlay 2 have dropped support for the remote control facilities", so receiver→phone volume sync is one-way ([#2167](https://github.com/mikebrady/shairport-sync/issues/2167)). This matters for Option 2 (two targets) only if they are grouped.
- **HomePod "seamless add" to an already-playing group** can leave the added Shairport player silent ([#2343](https://github.com/mikebrady/shairport-sync/issues/2343), open; maintainer could not reproduce on an up-to-date HomePod mini).
- **Buffered stream silent, every packet "out-of-date"** after a new iPad stream starts ([#2345](https://github.com/mikebrady/shairport-sync/issues/2345), open 2026-11-15; recovers only on pause/reselect/restart). The supervisor can spot this from the `ssnc/arst` too-late counter rising while active (see `event-interfaces.md`).
- **Historical note:** pre-5.6 advice was "clients ... get confused by multiple instances on the same IP number" ([discussion #1444](https://github.com/mikebrady/shairport-sync/discussions/1444), 2022). A 2025 commenter there found the real cause was a shared DeviceID. 5.6's name-derived IDs, plus one IP per instance in ir_poc, avoid both.
- **Output devices.** Two instances can't both open the same `hw:` device. For Option 2 on one card, use separate DACs or `dshare` per the [surround-split guide](https://github.com/mikebrady/shairport-sync/blob/5.6.3/ADVANCED%20TOPICS/SplittingASurroundCard.md) (which needs a shared SysV IPC namespace; automatic in one container). The guide also advises pinning USB cards by name: "do not rely on `hw:0` / `hw:1` ... reference it as `hw:CARD=<name>`."
- **Docker-only advice does not apply.** `ENABLE_NQPTP=0`, `ENABLE_AVAHI=0` and `ipc: host` are for the official image. In one LXC, systemd runs one nqptp and one avahi, and `stereo` runs N shairport-sync children.

## VM caveat (upstream)

"Due to realtime timing requirements, Shairport Sync does not work well on virtual machines outputting to ALSA" ([AIRPLAY2.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/AIRPLAY2.md)). An LXC is not a VM, so the host clock and USB are direct. The cloud test VM should use the `dummy`/`pipe`/`stdout` backends (see `build-install-debian13.md`).
