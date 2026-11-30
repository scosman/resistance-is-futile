#!/usr/bin/env bash
# Run on the Proxmox host: the udev symlink /dev/denon-serial for the FTDI USB-TTL adapter on
# the Denon's serial header (CX901), and the container's node
# /var/lib/stereo-serial/denon-serial, refreshed on every plug (../lxc/serial-passthrough.sh
# binds that directory into the container). Idempotent.
#
#   install-host.sh                      # matches the one FTDI 0403:6001 adapter plugged in
#   install-host.sh --serial-number X    # matches adapter X, plugged in now or later
#
# Called by ../../create-container.sh --serial; usable on its own.
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
RULE=/etc/udev/rules.d/70-stereo-denon-serial.rules
NODE_SCRIPT=/usr/local/sbin/stereo-denon-serial-node
UNIT=stereo-denon-serial-node.service
NODE_DIR=/var/lib/stereo-serial
CLONE_SERIALS=(A50285BI 00000000)

die() { printf 'install-host.sh: %s\n' "$*" >&2; exit 1; }
warn() { printf 'install-host.sh: warning: %s\n' "$*" >&2; }
usage() { awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "$0"; }

serial=""
while (($#)); do
  case "$1" in
    -h | --help) usage; exit 0 ;;
    --serial-number)
      (($# >= 2)) || die "--serial-number needs a value"
      serial=$2
      shift 2
      ;;
    *) die "unknown option: $1 (see --help)" ;;
  esac
done
[[ $EUID -eq 0 ]] || die "run as root"

# ID_SERIAL_SHORT of each FTDI 0403:6001 tty plugged in, one per line.
ftdi_serials() {
  local tty props
  for tty in /dev/ttyUSB*; do
    [[ -c $tty ]] || continue
    props=$(udevadm info -q property -n "$tty") || continue
    if grep -qx 'ID_VENDOR_ID=0403' <<<"$props" && grep -qx 'ID_MODEL_ID=6001' <<<"$props"; then
      sed -n 's/^ID_SERIAL_SHORT=//p' <<<"$props"
    fi
  done
}

if [[ -z $serial ]]; then
  mapfile -t found < <(ftdi_serials)
  case ${#found[@]} in
    0) die "no FTDI adapter plugged in (lsusb -d 0403:6001): plug it in, or pass --serial-number" ;;
    1) serial=${found[0]} ;;
    *) die "several FTDI adapters (${found[*]}): pass --serial-number" ;;
  esac
fi
[[ $serial =~ ^[A-Za-z0-9._-]+$ ]] || die "unexpected serial number: $serial"
for clone in "${CLONE_SERIALS[@]}"; do
  if [[ $serial == "$clone" ]]; then
    warn "serial $serial is common on clone chips: fine while it is the only one on this host"
  fi
done

sed "s|@SERIAL@|$serial|g" "$here/70-stereo-denon-serial.rules.in" >"$RULE.new"
chmod 0644 "$RULE.new"
mv -f "$RULE.new" "$RULE"
install -m 0755 "$here/stereo-denon-serial-node" "$NODE_SCRIPT"
install -m 0644 "$here/$UNIT" "/etc/systemd/system/$UNIT"
install -d -m 0755 "$NODE_DIR"   # the container's bind needs it before the first plug

systemctl daemon-reload
udevadm control --reload
udevadm trigger --subsystem-match=tty --action=add
udevadm settle
# systemd acts on SYSTEMD_WANTS only when a device first becomes active, so an adapter already
# plugged in before the rule existed doesn't start the unit on the trigger: start it here.
if [[ -e /dev/denon-serial ]]; then
  systemctl start "$UNIT"
fi

for pkg in modemmanager brltty; do
  if dpkg-query -W -f='${Status}' "$pkg" 2>/dev/null | grep -q 'install ok installed'; then
    warn "$pkg is installed and can grab ttyUSB ports: apt purge $pkg"
  fi
done
if ! modinfo ftdi_sio >/dev/null 2>&1; then
  warn "no ftdi_sio kernel module (modinfo ftdi_sio): the adapter won't get a ttyUSB"
fi
if grep -q 'console=ttyUSB' /proc/cmdline; then
  warn "the kernel console is on a ttyUSB (console= in /proc/cmdline)"
fi

echo "installed the rule for FTDI serial $serial"
if [[ -e /dev/denon-serial ]]; then
  ls -l /dev/denon-serial "$(readlink -f /dev/denon-serial)" "$NODE_DIR/denon-serial"
else
  warn "adapter $serial not plugged in: /dev/denon-serial and $NODE_DIR/denon-serial appear when it is"
fi
