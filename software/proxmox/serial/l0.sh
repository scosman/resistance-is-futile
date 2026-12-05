#!/usr/bin/env bash
# L0 bench checks for the Denon CX901 UART through an FTDI USB-TTL adapter (live_runbook.md, L0).
# Needs no project code: bash, stty, od and perl. Runs on Linux (the Proxmox host) and macOS
# (bash 3.2).
#
# Every call opens and configures the port itself, so each command is self-contained: an open
# file descriptor does not survive between separate shells, and macOS may reset the port
# settings when it is closed.
#
#   ./l0.sh find                  # the adapter's device and USB serial number
#   ./l0.sh listen [SECS]         # print what the amp sends (default 20 s)
#   ./l0.sh query                 # PW? ZM? MV? SI? Z2? MU?, each with its reply
#   ./l0.sh send CMD [SECS]       # send CMD (CR added), print the reply (default 1 s)
#   ./l0.sh settle                # PWSTANDBY, 5 s, PWON, then MV? every 0.5 s with timings
#   ./l0.sh wake-set CMD          # PWSTANDBY, 6 s, PWON, then CMD every 0.25 s until the amp
#                                 # echoes it: when sets are first accepted after a wake. CMD
#                                 # must differ from the current level (a no-op set is never
#                                 # echoed); stops after 20 s without an echo
#
# The device: $DEV if set, else the one FTDI adapter found (/dev/serial/by-id/usb-FTDI_* or
# /dev/ttyUSB0 on Linux, /dev/cu.usbserial-* on macOS).
#
# Safety: `send` refuses a main or Zone 2 level above -30 dB (MV50 / Z250) unless FORCE=1.

set -euo pipefail

SETTINGS=(9600 cs8 -cstopb -parenb raw -echo -ixon -ixoff -crtscts -hupcl clocal)
MAX_DB_PLUS_80=50   # -30 dB

die() { echo "l0: $*" >&2; exit 1; }

find_dev() {
    if [[ -n "${DEV:-}" ]]; then echo "$DEV"; return; fi
    local c=()
    if [[ "$(uname)" == Darwin ]]; then
        c=(/dev/cu.usbserial-*)
    else
        c=(/dev/serial/by-id/usb-FTDI_*)
        [[ -e "${c[0]}" ]] || c=(/dev/ttyUSB0)
    fi
    [[ -e "${c[0]}" ]] || die "no FTDI adapter found (plugged in? or set DEV=...)"
    (( ${#c[@]} == 1 )) || die "more than one adapter: ${c[*]} (set DEV=...)"
    echo "${c[0]}"
}

# Open the port read-write on fd 3 and set it to 9600 8N1 raw, no echo, no flow control.
# Echo must be off: with it on, every line the amp sends would go straight back to it as a
# command.
open_port() {
    local dev; dev=$(find_dev)
    # Pre-set (stty opens non-blocking), so the open below cannot wait for a carrier signal.
    if [[ "$(uname)" == Darwin ]]; then
        stty -f "$dev" "${SETTINGS[@]}" 2>/dev/null || true
    else
        stty -F "$dev" "${SETTINGS[@]}"
    fi
    exec 3<>"$dev"
    stty "${SETTINGS[@]}" <&3   # again on the open fd: macOS may have reset them on close
    echo "# $dev" >&2
}

# Print what arrives on fd 3 for SECS (fractions allowed), as characters.
read_for() {
    perl -MTime::HiRes=time -e '
        my $end = time + shift;
        while ((my $left = $end - time) > 0) {
            my $r = ""; vec($r, fileno(STDIN), 1) = 1;
            last unless select($r, undef, undef, $left);
            last unless sysread(STDIN, my $buf, 256);
            print $buf;
        }' "$1" <&3 | od -An -c
}

now() { perl -MTime::HiRes=time -e 'printf "%.2f", time'; }

guard_level() {
    local cmd=$1 n
    if [[ "$cmd" =~ ^(MV|Z2)([0-9]{2}) ]]; then
        n=$((10#${BASH_REMATCH[2]}))
        if (( n > MAX_DB_PLUS_80 && n != 99 )) && [[ "${FORCE:-0}" != 1 ]]; then
            die "$cmd is $((n - 80)) dB, above -30 dB (FORCE=1 to send anyway)"
        fi
    fi
}

cmd=${1:-}
case "$cmd" in
    find)
        if [[ "$(uname)" == Darwin ]]; then
            ls -l /dev/cu.usbserial-* 2>/dev/null || echo "no /dev/cu.usbserial-* (adapter plugged in?)"
            echo "# the part after 'usbserial-' is the adapter's USB serial number"
        else
            lsusb -d 0403:6001 2>/dev/null || echo "no FTDI 0403:6001 on USB (or no lsusb)"
            dmesg 2>/dev/null | tail -5 || true
            ls -l /dev/serial/by-id/ 2>/dev/null || echo "no /dev/serial/by-id"
            echo "# usb-FTDI_<product>_<SERIAL>-if00-port0: SERIAL is the adapter's USB serial number"
        fi
        ;;
    listen)
        open_port
        read_for "${2:-20}"
        ;;
    query)
        open_port
        for q in 'PW?' 'ZM?' 'MV?' 'SI?' 'Z2?' 'MU?'; do
            echo "$q ->"
            printf '%s\r' "$q" >&3
            read_for 1
        done
        ;;
    send)
        [[ -n "${2:-}" ]] || die "usage: l0.sh send CMD [SECS]"
        guard_level "$2"
        open_port
        printf '%s\r' "$2" >&3
        read_for "${3:-1}"
        ;;
    settle)
        open_port
        printf 'PWSTANDBY\r' >&3
        read_for 5
        printf 'PWON\r' >&3
        t0=$(now)
        echo "PWON sent"
        for _ in $(seq 1 16); do   # about every 0.5 s: 0.2 s pause + 0.3 s read
            sleep 0.2
            printf 'MV?\r' >&3
            echo "MV? at +$(perl -e "printf '%.1f', $(now) - $t0") s ->"
            read_for 0.3
        done
        ;;
    wake-set)
        [[ -n "${2:-}" ]] || die "usage: l0.sh wake-set CMD (a level other than the current one, e.g. MV40)"
        guard_level "$2"
        open_port
        # One process for the whole run, so the times are the real gaps on the wire.
        perl -MTime::HiRes=time,sleep -e '
            my ($cmd) = @ARGV;
            open(my $out, ">&=", 3) or die "fd 3: $!"; $out->autoflush(1);
            my ($t0, $buf, $echo_at, $sent_at) = (time, "");
            sub stamp { sprintf "%+7.2f s", time - $t0 }
            sub pump {   # read for $_[0] seconds, print each complete line with its time
                my $end = time + shift;
                while ((my $left = $end - time) > 0) {
                    my $r = ""; vec($r, fileno(STDIN), 1) = 1;
                    last unless select($r, undef, undef, $left);
                    last unless sysread(STDIN, my $chunk, 256);
                    $buf .= $chunk;
                    while ($buf =~ s/^([^\r]*)\r//) {
                        print stamp(), "  rx  $1\n";
                        $echo_at //= time if defined $sent_at && $1 eq $cmd;
                    }
                }
            }
            sub send_line { print $out "$_[0]\r"; print stamp(), "  tx  $_[0]\n" }
            send_line("PWSTANDBY"); pump(6);
            $t0 = time; send_line("PWON");     # times below are from PWON
            while (!defined $echo_at && time - $t0 < 20) {
                send_line($cmd); $sent_at = time; pump(0.25);
            }
            pump(1);
            if (defined $echo_at) {
                printf "first accepted: %s sent %.2f s after PWON, echoed at %.2f s\n",
                    $cmd, $sent_at - $t0, $echo_at - $t0;
            } else { print "no echo of $cmd within 20 s of PWON\n" }
        ' "$2" <&3
        ;;
    *)
        sed -n '2,23p' "$0" | sed 's/^# \{0,1\}//'
        [[ -z "$cmd" || "$cmd" == -h || "$cmd" == --help ]] || exit 2
        ;;
esac
