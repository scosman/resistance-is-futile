#!/usr/bin/env bash
# Creates the stereo container on the Proxmox host: Debian 13, unprivileged, USB audio passed
# through as the whole /dev/snd directory (survives replug and card renumbering), with the
# gid-29 (audio) idmap so the container's audio group can open the DACs.
#
#   ./create-container.sh --ctid 120 --ip 192.168.1.37/24 --gw 192.168.1.1
#   ./create-container.sh --ctid 120 --ip 192.168.1.37/24 --gw 192.168.1.1 --extra-nics 2
#
# --extra-nics N adds eth1..ethN on the next N addresses (.38, .39, ...) for network layout B,
# plus the ARP/rp_filter sysctls that several NICs on one subnet need.
#
# --lirc also sets up the MCE USB IR transceiver (ir.transport = "lirc"): mceusb at boot
# and the /dev/lirc-mce udev symlink on the host, passed through into the container. It
# runs the scripts in ../irtx/deploy/, so copy that directory to the host next to this one
# (see the README). For an existing container, run ../irtx/deploy/host/install-host.sh,
# then ../irtx/deploy/lxc/lirc-passthrough.sh CTID and pct reboot CTID.
#
# --serial sets up the FTDI USB-TTL adapter for the Denon serial driver (amp.driver = "serial"):
# the /dev/denon-serial udev symlink on the host and a container node at
# /dev/stereo-serial/denon-serial that survives unplug and replug. It runs the scripts in
# serial/: serial/host/install-host.sh needs the adapter plugged in, or --serial-number X (its
# USB serial, from `udevadm info -q property -n /dev/ttyUSB0 | grep ID_SERIAL_SHORT`). For an
# existing container, run serial/host/install-host.sh, then serial/lxc/serial-passthrough.sh
# CTID and pct reboot CTID (once).
#
# Options: --bridge (vmbr0) --storage (local-lvm) --disk-gb (8) --memory-mb (1024) --cores (2)
#          --hostname (stereo) --template <volid> (default: newest local debian-13-standard)
#          --ssh-key <public key file> (root login over SSH; otherwise use `pct enter`)
set -euo pipefail

ctid="" ip="" gw="" extra_nics=0 lirc=0 serial=0 serial_number=""
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
irtx_deploy="$here/../irtx/deploy"
serial_deploy="$here/serial"
bridge=vmbr0 storage=local-lvm disk_gb=8 memory_mb=1024 cores=2 hostname=stereo
template="" ssh_key=""

die() { printf 'create-container.sh: %s\n' "$*" >&2; exit 1; }
usage() { awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "${BASH_SOURCE[0]}"; }

while (($#)); do
  opt=$1
  case "$opt" in
    -h | --help) usage; exit 0 ;;
    --lirc) lirc=1; shift; continue ;;
    --serial) serial=1; shift; continue ;;
  esac
  (($# >= 2)) || die "$opt needs a value"
  val=$2
  shift 2
  case "$opt" in
    --ctid) ctid=$val ;;
    --ip) ip=$val ;;
    --gw) gw=$val ;;
    --extra-nics) extra_nics=$val ;;
    --bridge) bridge=$val ;;
    --storage) storage=$val ;;
    --disk-gb) disk_gb=$val ;;
    --memory-mb) memory_mb=$val ;;
    --cores) cores=$val ;;
    --hostname) hostname=$val ;;
    --template) template=$val ;;
    --ssh-key) ssh_key=$val ;;
    --serial-number) serial_number=$val ;;
    *) die "unknown option: $opt (see --help)" ;;
  esac
done

[[ -n "$ctid" && -n "$ip" && -n "$gw" ]] || die "--ctid, --ip and --gw are required (see --help)"
[[ "$ip" =~ ^([0-9]+\.[0-9]+\.[0-9]+)\.([0-9]+)/([0-9]+)$ ]] || die "--ip must look like A.B.C.D/24"
net_prefix=${BASH_REMATCH[1]} host_octet=${BASH_REMATCH[2]} mask=${BASH_REMATCH[3]}
[[ "$extra_nics" =~ ^[0-9]+$ ]] || die "--extra-nics must be a number"
[[ -z "$serial_number" ]] || ((serial)) || die "--serial-number needs --serial"
((host_octet + extra_nics <= 254)) || die "not enough addresses after $ip for $extra_nics NICs"
[[ -z "$ssh_key" || -r "$ssh_key" ]] || die "can't read $ssh_key"
command -v pct >/dev/null || die "run this on the Proxmox host (pct not found)"
[[ $EUID -eq 0 ]] || die "run as root"
if pct status "$ctid" >/dev/null 2>&1; then
  die "container $ctid already exists"
fi

if ((lirc)); then
  [[ -x "$irtx_deploy/host/install-host.sh" ]] || die "--lirc needs $irtx_deploy (see --help)"
  "$irtx_deploy/host/install-host.sh"
  [[ -c "$(readlink -f /dev/lirc-mce)" ]] ||
    die "--lirc: no /dev/lirc-mce; plug in the transceiver (lsusb -d 0471:0815), re-run"
fi

if ((serial)); then
  [[ -x "$serial_deploy/host/install-host.sh" ]] || die "--serial needs $serial_deploy"
  # Without the adapter it dies unless --serial-number names it: the node appears on its plug.
  serial_args=()
  [[ -z "$serial_number" ]] || serial_args=(--serial-number "$serial_number")
  "$serial_deploy/host/install-host.sh" "${serial_args[@]}"
fi

if [[ -z "$template" ]]; then
  name="$(pveam list local | awk '{print $1}' | grep -o 'debian-13-standard_[^ ]*' | sort -V |
    tail -n1 || true)"
  if [[ -z "$name" ]]; then
    pveam update
    name="$(pveam available --section system | awk '{print $2}' | grep '^debian-13-standard' |
      sort -V | tail -n1)"
    [[ -n "$name" ]] || die "no debian-13-standard template available"
    pveam download local "$name"
  fi
  template="local:vztmpl/$name"
fi

# Container gid 29 (audio) maps to host gid 29, the owner of /dev/snd/*. The rest map to
# 100000 + id: serial/host/stereo-denon-serial-node relies on that (host gid 100020 is the
# container's dialout, gid 20, under "g 0 100000 29").
grep -qx 'root:29:1' /etc/subgid || echo 'root:29:1' >>/etc/subgid

nets=(--net0 "name=eth0,bridge=$bridge,ip=$ip,gw=$gw,type=veth")
for ((i = 1; i <= extra_nics; i++)); do
  nets+=("--net$i" "name=eth$i,bridge=$bridge,ip=$net_prefix.$((host_octet + i))/$mask,type=veth")
done
ssh_args=()
[[ -n "$ssh_key" ]] && ssh_args=(--ssh-public-keys "$ssh_key")

pct create "$ctid" "$template" \
  --unprivileged 1 --features nesting=1 --onboot 1 \
  --hostname "$hostname" --cores "$cores" --memory "$memory_mb" --swap 512 \
  --rootfs "$storage:$disk_gb" "${nets[@]}" "${ssh_args[@]}"

cat >>"/etc/pve/lxc/$ctid.conf" <<'EOF'
lxc.cgroup2.devices.allow: c 116:* rwm
lxc.mount.entry: /dev/snd dev/snd none bind,optional,create=dir
lxc.idmap: u 0 100000 65536
lxc.idmap: g 0 100000 29
lxc.idmap: g 29 29 1
lxc.idmap: g 30 100030 65506
EOF

if ((lirc)); then
  "$irtx_deploy/lxc/lirc-passthrough.sh" "$ctid"
fi
if ((serial)); then
  "$serial_deploy/lxc/serial-passthrough.sh" "$ctid"
fi

pct start "$ctid"

if ((extra_nics > 0)); then
  # Several NICs on one subnet (layout B). Per-source policy routing is not set up: it is only
  # required if the Proxmox firewall's ipfilter is on.
  sysctls="$(mktemp)"
  cat >"$sysctls" <<'EOF'
# Answer ARP for an address only on the interface that owns it
net.ipv4.conf.all.arp_ignore = 1
# Use the outgoing interface's own address as ARP source
net.ipv4.conf.all.arp_announce = 2
# Loose reverse-path filtering (strict drops traffic on the "non-best" NIC)
net.ipv4.conf.all.rp_filter = 2
EOF
  pct push "$ctid" "$sysctls" /etc/sysctl.d/90-stereo-multihome.conf
  rm -f "$sysctls"
  pct exec "$ctid" -- sysctl -e -q -p /etc/sysctl.d/90-stereo-multihome.conf
fi

cat <<EOF

Container $ctid is running at ${ip%/*}. Next (see stereo_v2/software/README.md):
  pct enter $ctid
  apt-get update && apt-get install -y git
  git clone https://github.com/scosman/scosman-home /opt/scosman-home
  /opt/scosman-home/stereo_v2/software/install.sh
EOF
