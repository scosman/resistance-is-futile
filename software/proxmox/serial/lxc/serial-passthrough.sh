#!/usr/bin/env bash
# Run on the Proxmox host: pass the Denon serial adapter into an unprivileged LXC by binding the
# host-maintained node directory (../host/install-host.sh) at /dev/stereo-serial/. The container
# starts with or without the adapter, and a replug needs no restart. Idempotent; restart the
# container once afterwards. Called by ../../create-container.sh --serial; usable on its own.
#   usage: serial-passthrough.sh CTID
set -euo pipefail
ctid=${1:?usage: $0 CTID}
conf=${PVE_LXC_DIR:-/etc/pve/lxc}/${ctid}.conf
node_dir=/var/lib/stereo-serial

[[ -f $conf ]] || { echo "error: no container config $conf" >&2; exit 1; }
if [[ ! -d $node_dir ]]; then
  # With bind,optional a missing source is skipped silently at container start.
  echo "warning: no $node_dir: run ../host/install-host.sh, then restart the container" >&2
fi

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
# usb-serial's major is fixed. Proxmox unprivileged containers already allow every device in
# their cgroup; the line is for a privileged one, and documents the intent.
add_line "lxc.cgroup2.devices.allow: c 188:* rwm"
add_line "lxc.mount.entry: ${node_dir} dev/stereo-serial none bind,optional,create=dir"

echo "configured $conf: $node_dir at /dev/stereo-serial; restart with: pct reboot $ctid"
