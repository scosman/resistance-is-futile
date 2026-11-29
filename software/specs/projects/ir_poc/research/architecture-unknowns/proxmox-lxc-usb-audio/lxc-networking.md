# Several NICs on one subnet in one Proxmox LXC (and what it means for mDNS)

Researched 2026-11-29. Primary sources: pve-container source (GitHub mirror, master), Proxmox docs, kernel `Documentation/networking/ip-sysctl.rst` and `admin-guide/sysctl/net.rst` (master), systemd `sysctl.d/50-default.conf` and `systemd-sysctl.service.in` (main), avahi issue tracker.

## Proxmox config: `net0`..`netN`

From [pct.conf(5)](https://pve.proxmox.com/pve-docs/pct.conf.5.html):
```
net[n]: name=<string> [,bridge=<bridge>] [,firewall=<1|0>] [,gw=<GatewayIPv4>] [,gw6=<GatewayIPv6>]
        [,host-managed=<1|0>] [,hwaddr=<XX:XX:XX:XX:XX:XX>] [,ip=<(IPv4/CIDR|dhcp|manual)>]
        [,ip6=<(IPv6/CIDR|auto|dhcp|manual)>] [,link_down=<1|0>] [,mtu=<integer>] [,rate=<mbps>]
        [,tag=<integer>] [,trunks=<vlanid[;vlanid...]>] [,type=<veth>]
hwaddr: "A common MAC address with the I/G (Individual/Group) bit not set."
```

**How many interfaces:**
- The current source allows **32** (`my $MAX_LXC_NETWORKS = 32;` in `src/PVE/LXC/Config.pm`).
- The older wiki text still says "up to 10 network interfaces ... net0 to net9" ([Linux Container wiki](https://pve.proxmox.com/wiki/Linux_Container)).
- Either is enough for a handful of AirPlay targets.

**What each interface is:**
- Each `netN` is a veth pair. The container end, named `name=`, gets its own MAC. The host end plugs into `bridge=`, so several on `vmbr0` sit on the same L2 segment as the LAN.

**MAC addresses:**
- If `hwaddr` is omitted, Proxmox generates one once and **writes it back into the config** (`add_missing_hwaddrs` in `LXC.pm`).
- The generated MAC uses the datacenter `mac_prefix`, which defaults to the IEEE OUI assigned to Proxmox (`PVE/DataCenterConfig.pm`), and has the locally-administered bit set (`random_ether_addr` in `PVE/Tools.pm`).
- For DHCP reservations, set `hwaddr` explicitly in `create-container.sh` so a rebuilt container keeps the same MACs.

**IP and gateway:**
- Put `gw=` on `net0` only. Every `gw=` becomes a `gateway` line, and several default routes on one subnet is a mess.
- Prefer static `ip=` (or DHCP reservations).

**How Proxmox writes `/etc/network/interfaces`** (Debian containers use ifupdown; Proxmox disables `systemd-networkd` for Debian ≥ 12, per `Setup/Debian.pm`):
- Proxmox regenerates its stanzas at every start. **Extra lines inside a `static` stanza are preserved:** the parser keeps every attribute except `address`, `netmask`, `gateway` and `broadcast`.
- For `dhcp`/`manual` stanzas it writes just `iface ethX inet dhcp` and drops extra lines.
- To opt out entirely, touch `/etc/network/.pve-ignore.interfaces` (`ct_is_file_ignored` in `Setup/Base.pm`).

**Proxmox firewall:**
- If `firewall=1` and the guest firewall is enabled, `macfilter` defaults to 1. With `ipfilter` enabled, "any outgoing traffic with a source IP not matching its interface's corresponding ipfilter set will be dropped" ([PVE firewall docs](https://pve.proxmox.com/pve-docs/chapter-pve-firewall.html)).
- That breaks the asymmetric routing described next unless policy routing is in place. Either leave the guest firewall off for this container or add the policy routing.

## What goes wrong with N interfaces on one subnet (ARP flux and asymmetric egress)

Kernel defaults treat IP addresses as owned by the host, not the interface. From `ip-sysctl.rst`, `arp_filter`:
> "0 - (default) The kernel can respond to arp requests with addresses from other interfaces. This may seem wrong but it usually makes sense, because it increases the chance of successful communication. IP addresses are owned by the complete host on Linux, not by particular interfaces."

Effects in a container with eth0 .50, eth1 .51 and eth2 .52 on the same /24:

1. **ARP flux.** An ARP request for .51 reaches all three veths, since they share an L2 segment, and with `arp_ignore=0` each answers with its own MAC. Peers may cache .51 → eth0's MAC.
2. **Egress picks one interface.** The main table has three equal connected routes for the /24, and the first one wins. Replies sourced from .51 or .52 leave via eth0 (eth0's MAC, src .51). On a plain bridge this still *works*, because the host owns all three IPs, but traffic is asymmetric. It breaks if the Proxmox `ipfilter` is on, or if strict reverse-path filtering is on.
3. **Reverse-path filter.** In strict mode `rp_filter=1`, "if the interface is not the best reverse path the packet check will fail" (`ip-sysctl.rst`). So inbound traffic on eth1 from a peer whose best route is eth0 is dropped.
   - systemd's `50-default.conf` sets **loose** mode: `net.ipv4.conf.default.rp_filter = 2` and `net.ipv4.conf.*.rp_filter = 2`.
   - The kernel uses "the max value from conf/{all,interface}/rp_filter".
   - A new netns inherits IPv4 `all`/`default` from the host by default (`devconf_inherit_init_net` = 0: "for IPv4 we inherit all current settings from init_net and for IPv6 we reset all settings to default" (`admin-guide/sysctl/net.rst`)).
   - So expect loose mode, but set it explicitly.

### Fix (inside the container)

`/proc/sys/net` is per-network-namespace and writable in Proxmox containers, while the rest of `/proc/sys` is read-only. A Proxmox staff answer: "/proc/sys/net contains the network part of /proc/sys, which is namespaced and thus can (and should) be read-write" ([Proxmox forum](https://forum.proxmox.com/threads/process-hiding-in-lxc-hidepid-proc-mount-option.28935)).

`systemd-sysctl.service` has `ConditionPathIsReadWrite=/proc/sys/net/`, so it runs in the container (systemd `units/systemd-sysctl.service.in`). Use `/etc/sysctl.d/`, because on Debian 13 "systemd-sysctl no longer reads /etc/sysctl.conf" ([PVE 8→9 upgrade notes](https://pve.proxmox.com/wiki/Upgrade_from_8_to_9)).

`/etc/sysctl.d/90-stereo-multihome.conf`:
```
# Answer ARP for an address only on the interface that owns it
net.ipv4.conf.all.arp_ignore = 1
# Use the outgoing interface's own address as ARP source
net.ipv4.conf.all.arp_announce = 2
# Loose reverse-path filtering (strict drops traffic on the "non-best" NIC)
net.ipv4.conf.all.rp_filter = 2
# IPv6 off: avoids avahi's spurious-conflict bug and AirPlay IPv6 confusion
net.ipv6.conf.all.disable_ipv6 = 1
net.ipv6.conf.default.disable_ipv6 = 1
```

Kernel definitions (`ip-sysctl.rst`):
- `arp_ignore` 1: "reply only if the target IP address is local address configured on the incoming interface"; "The max value from conf/{all,interface}/arp_ignore is used".
- `arp_announce` 2: "Always use the best local address for this target ... looking for primary IP addresses on all our subnets on the outgoing interface that include the target IP address."
- `arp_filter=1` is the alternative, but it requires source-based routing: "have the ARPs for each interface be answered based on whether or not the kernel would route a packet from the ARP'd IP out that interface (therefore you must use source based routing for this to work)". Secondary sources agree `arp_ignore=1` + `arp_announce=2` is the simpler, routing-independent choice ([opscode.io](https://opscode.io/posts/linux-nic-same-subnet-danger); [chrisdietri.ch](https://chrisdietri.ch/post/preventing-arp-flux-on-linux); [netbeez](https://netbeez.net/blog/avoiding-arp-flux-in-multi-interface-linux-hosts)).

**Policy routing (makes egress symmetric).** One table per interface:
```sh
# for each ethN with address $IP (e.g. eth1 / 192.168.1.51), table 100+N
ip route replace 192.168.1.0/24 dev eth1 src 192.168.1.51 table 101
ip route replace default via 192.168.1.1 dev eth1 table 101
ip rule add from 192.168.1.51/32 table 101 priority 1001
```
- Put it in a oneshot systemd unit that `install.sh` installs, ordered `After=networking.service`, deriving the addresses from `ip -4 -o addr`. Or use `post-up` lines in the **static** stanzas, which Proxmox preserves.
- Is it optional? Without it everything should still work on a plain `vmbr0` with the firewall off. With it, each IP's traffic enters and leaves on its own MAC, so the Proxmox firewall `ipfilter` can stay on and nobody has to debug asymmetric captures later.

## mDNS / AirPlay advertising per interface from one netns

What the network layer gives you:
- **One avahi-daemon serves every interface in the namespace.**
- It sends and receives mDNS per interface. It joins `224.0.0.251` on each interface and publishes each interface's own address records on that interface (log lines like "Registering new address record for X on eth0.IPv4" in [avahi#117](https://github.com/avahi/avahi/issues/117)).
- Multicast egress per interface is handled by avahi itself, so routing tables do not affect mDNS.
- Linux bridges flood `224.0.0.x` link-local multicast, so veths on `vmbr0` pass mDNS. This is standard behaviour; I did not cite a source for it.

Known problems:

1. **Spurious "Host name conflict, retrying with host-2" on multi-homed hosts** is an open bug: [avahi#117](https://github.com/avahi/avahi/issues/117), "Spurious name conflicts", opened 2017, still open, updated 2026-11-22.
   - A fix PR, [avahi#982](https://github.com/avahi/avahi/issues/982), was open as of 2026-10. It reproduces the bug "in a network namespace with two interfaces on one link".
   - The PR explains why IPv4-only setups are much less exposed: "Only IPv6 echoes cross to the other interface. On Linux a frame from one of the host's own IPv4 addresses arriving on another interface is a martian source (`fib_validate_source()`, `accept_local` 0)."
   - It also says "IPv6 addresses churn ... [avahi] withdraws a record it just started probing", and that "Disabling `publish-aaaa-on-ipv4` and `publish-a-on-ipv6` stops it".
   - Older advice is to use `allow-interfaces=` with a single interface ([serverfault](https://serverfault.com/questions/1149526/how-to-prevent-avahi-from-resolving-mdns-name-conflicts), quoting the Avahi troubleshooting page). That doesn't fit here, because we need every interface.
   - **Mitigations:** IPv6 off in the container; static IPv4 (no DHCP churn); in `avahi-daemon.conf` set `use-ipv6=no`, `publish-aaaa-on-ipv4=no`, `publish-a-on-ipv6=no`; keep `enable-reflector=no` (the default).
2. **A second mDNS responder in the same netns collides.** Examples are systemd-resolved's responder and a second avahi. Both are listed as "real conflicts" in [avahi#982](https://github.com/avahi/avahi/issues/982). See also [CachyOS-Settings#284](https://github.com/CachyOS/CachyOS-Settings/issues/284): with both answering mDNS, "Avahi renames itself `hostname-2.local`". If `systemd-resolved` is present, set `MulticastDNS=no`. The shairport-sync guide likewise says "multiple Avahi daemons in one network namespace collide" ([RunningMultipleInstances.md](https://github.com/mikebrady/shairport-sync/blob/master/ADVANCED%20TOPICS/RunningMultipleInstances.md)).
3. **Hostname A records point at every interface's IP.**
   - By default every service's SRV record targets the one system hostname. That name resolves to all N addresses, one announced per interface on the same link. Inference: peers' caches flip between them, because mDNS unique records carry cache-flush.
   - Result: "clients discover distinct service names but can end up connecting to a different instance than the one they selected". That quote is from a code comment in current shairport-sync `mdns_avahi.c`, which now publishes a per-instance hostname (`shairport-<addr>-<port>.local`) when `general.address` is set.
   - Field reports of exactly this failure: [AmpliPi#295](https://github.com/micro-nova/AmpliPi/issues/295), "they were both pointing to the NIC and not the VLANs", and [shairport-sync discussion #1444](https://github.com/mikebrady/shairport-sync/discussions/1444), where a target "immediately disappears and 'A' is now selected".
   - → **This belongs to the shairport-sync subtopic.** The network layer alone cannot fix it. Each instance must advertise its own hostname and address, which current shairport-sync does when bound with `general.address`.

**Flag for the architecture (another subtopic's lane, one line):** shairport-sync's current multi-instance guide says instances can share one IP and differ only by `--port`, with one multi-client NQPTP ([RunningMultipleInstances.md](https://github.com/mikebrady/shairport-sync/blob/master/ADVANCED%20TOPICS/RunningMultipleInstances.md)). If that holds for the pinned version, multiple NICs may be unnecessary. Older discussions (2022–2024) said clients confused same-IP instances. The shairport-sync subtopic should settle which applies.

## Checklist for `create-container.sh` / `install.sh`

- [ ] `netN` per target: explicit `hwaddr`, static `ip=`, `gw=` only on `net0`, same `bridge=vmbr0`.
- [ ] Container firewall off, or policy routing installed.
- [ ] `/etc/sysctl.d/90-stereo-multihome.conf` as above.
- [ ] Policy-routing oneshot unit.
- [ ] avahi: IPv4 only, no reflector, single daemon; no resolved mDNS.
- [ ] `stereo doctor`: from inside the container, `avahi-browse -rpt _raop._tcp` and `_airplay._tcp` show one entry per target, each with the right address. Also check with `ip neigh` on another LAN host (or `arping -I` from the Proxmox host) that each IP maps to its own MAC.
