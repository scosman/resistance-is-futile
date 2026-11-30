#!/usr/bin/env bash
# Run on the Proxmox host: load mceusb at boot and create the /dev/lirc-mce symlink. Idempotent.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)

install -m 0644 "$here/modules-load.d/mceusb.conf" /etc/modules-load.d/mceusb.conf
install -m 0644 "$here/udev/70-irtx-mce.rules" /etc/udev/rules.d/70-irtx-mce.rules
modprobe mceusb
udevadm control --reload
udevadm trigger --subsystem-match=lirc --action=add
udevadm settle

if [[ -e /dev/lirc-mce ]]; then
    ls -l /dev/lirc-mce "$(readlink -f /dev/lirc-mce)"
else
    echo "warning: /dev/lirc-mce not present; is the transceiver plugged in? (lsusb -d 0471:0815)" >&2
fi
