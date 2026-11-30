#!/usr/bin/env bash
# Run on the Proxmox host: pass the LIRC device into an unprivileged LXC (cgroup allow + bind
# mount), the same pattern as the USB DACs. Idempotent; restart the container afterwards.
# Called by stereo's proxmox/create-container.sh --lirc; usable on its own.
#   usage: lirc-passthrough.sh CTID [DEVICE]     (DEVICE defaults to /dev/lirc-mce)
set -euo pipefail
ctid=${1:?usage: $0 CTID [DEVICE]}
device=${2:-/dev/lirc-mce}
conf=${PVE_LXC_DIR:-/etc/pve/lxc}/${ctid}.conf

[[ -f $conf ]] || { echo "error: no container config $conf" >&2; exit 1; }
node=$(readlink -f "$device")
[[ -c $node ]] || {
    echo "error: $device is not a character device (transceiver plugged in? host udev rule installed?)" >&2
    exit 1
}
# The lirc major is allocated dynamically; allow every minor so a replug that renumbers
# lircN keeps working. Re-run this script if a kernel update changes the major.
major=$((16#$(stat -c %t "$node")))

# Snapshot sections ([name]) sit at the end of the file: only lines before the first one
# belong to the live container, so check and insert there rather than appending.
add_line() {
    if sed '/^\[/,$d' "$conf" | grep -qxF -- "$1"; then
        return
    fi
    local updated
    updated=$(awk -v line="$1" '
        !done && /^\[/ { print line; done = 1 }
        { print }
        END { if (!done) print line }
    ' "$conf")
    printf '%s\n' "$updated" >"$conf"
}
add_line "lxc.cgroup2.devices.allow: c ${major}:* rwm"
add_line "lxc.mount.entry: ${device} ${device#/} none bind,optional,create=file"

echo "configured $conf for $device ($node, major $major); restart with: pct reboot $ctid"
