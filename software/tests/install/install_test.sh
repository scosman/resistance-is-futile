#!/usr/bin/env bash
# Install test (manual, slow: builds NQPTP and shairport-sync from source). Runs
# `install.sh --no-systemd` in a clean debian:trixie container, checks the pinned versions, then
# starts two shairport-sync instances from stereo's own rendered Option 1 configs, with the
# dummy audio backend, and checks they keep running, listen on their ports and create their
# metadata FIFOs, and Avahi advertises both.
#
#   tests/install/install_test.sh      # needs Docker
#
# INSTALL_TEST_IMAGE overrides the image (default debian:trixie). HTTPS_PROXY is passed through.
# The container uses host networking, so ports 319/320 and 7000/7002 must be free.
set -euo pipefail

if [[ "${1:-}" != --inside ]]; then
  software="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
  exec docker run --rm --network host -e HTTPS_PROXY -e https_proxy \
    -v "$software:/src:ro" "${INSTALL_TEST_IMAGE:-debian:trixie}" \
    bash /src/tests/install/install_test.sh --inside
fi

# --- inside the container --------------------------------------------------------------------

SW=/opt/stereo-repo/stereo_v2/software
RUN=/tmp/stereo-run
UV=/usr/local/bin/uv
pids=()

say() { printf '\n==> install test: %s\n' "$*"; }
fail() { printf '\nINSTALL TEST FAILED: %s\n' "$*" >&2; exit 1; }
cleanup() { ((${#pids[@]})) && kill "${pids[@]}" 2>/dev/null; true; }
trap cleanup EXIT

expect_in() {
  local what=$1 text=$2; shift 2
  for word in "$@"; do
    [[ "$text" == *"$word"* ]] || fail "$what: expected '$word' in: $text"
  done
}

say "copying the software directory (a clean checkout has no .venv, .env or state)"
mkdir -p "$SW"
tar -C /src --exclude=./.venv --exclude=./irtx/.venv --exclude=./.state --exclude=./.run \
  --exclude=./.env --exclude=__pycache__ -cf - . | tar -C "$SW" -xf -

say "install.sh --no-systemd"
"$SW/install.sh" --no-systemd

say "re-run is a no-op for the builds"
rerun="$("$SW/install.sh" --no-systemd 2>&1)" || fail "second install.sh run failed: $rerun"
expect_in "second run" "$rerun" "nqptp 1.2.9 already installed" \
  "shairport-sync 5.6.3 already installed"

say "versions"
expect_in "shairport-sync -V" "$(shairport-sync -V 2>&1)" 5.6.3 AirPlay2 smi11 metadata dummy
expect_in "nqptp -V" "$(nqptp -V 2>&1)" 1.2.9 smi11
[[ -e /etc/systemd/system/stereo.service ]] || fail "stereo.service not installed"
grep -q "WorkingDirectory=$SW$" /etc/systemd/system/stereo.service \
  || fail "stereo.service WorkingDirectory not filled in"
[[ -e /etc/systemd/system/nqptp.service.d/override.conf ]] || fail "nqptp override missing"
[[ -e "$SW/.env" ]] || fail ".env not created"
grep -qx "use-ipv6=no" /etc/avahi/avahi-daemon.conf || fail "avahi use-ipv6 not set"

say "the service user can run the CLI through the installed venv"
(cd "$SW" && runuser -u stereo -- "$UV" run --frozen --no-sync --no-cache stereo --help) \
  >/dev/null || fail "stereo --help as the stereo user"
runuser -u stereo -- stereo --help >/dev/null || fail "/usr/local/bin/stereo"
runuser -u stereo -- irtx --help >/dev/null || fail "/usr/local/bin/irtx"

say "system services by hand (no systemd here): dbus, avahi-daemon, nqptp"
mkdir -p /run/dbus
dbus-daemon --system --fork
avahi-daemon --daemonize --no-rlimits
id nqptp >/dev/null || fail "no nqptp user (for nqptp-override.conf)"
nqptp &
pids+=($!)
sleep 1

say "rendering the Option 1 shairport-sync configs"
address="$(ip -4 -o addr show scope global | awk '{split($4, a, "/"); print a[1]; exit}')"
[[ -n "$address" ]] || fail "no IPv4 address"
install -d -o stereo -g stereo "$RUN"
targets="$(
  cd "$SW" && runuser -u stereo -- "$UV" run --frozen --no-sync --no-cache python - \
    "$address" "$RUN" <<'EOF'
import sys
from ipaddress import IPv4Address
from pathlib import Path

from stereo.config import load_config
from stereo.receivers import shairport_conf

address, run_dir = IPv4Address(sys.argv[1]), Path(sys.argv[2])
cfg = load_config(Path("config/option1.toml"))
net = cfg.network.model_copy(update={"address": address})
for target in cfg.targets:
    conf = shairport_conf.conf_path(run_dir, target.key)
    conf.write_text(shairport_conf.render(target, net, run_dir, None))
    print(target.key, target.port)
EOF
)"
[[ "$(wc -l <<<"$targets")" == 2 ]] || fail "expected two targets, got: $targets"

say "starting two shairport-sync instances (dummy backend) as the stereo user"
while read -r key port; do
  # -o overrides the config's ALSA backend: there's no DAC here.
  runuser -u stereo -- shairport-sync -c "$RUN/$key.conf" -o dummy >"$RUN/$key.log" 2>&1 &
  pids+=($!)
done <<<"$targets"
sleep 5

while read -r key port; do
  pgrep -f -- "-c $RUN/$key.conf" >/dev/null \
    || fail "$key exited: $(cat "$RUN/$key.log")"
  [[ -n "$(ss -ltnH "sport = :$port")" ]] || fail "$key isn't listening on $port"
  [[ -p "$RUN/$key.metadata" ]] || fail "$key didn't create its metadata FIFO"
  say "$key: running, listening on $port, FIFO $RUN/$key.metadata"
done <<<"$targets"

say "both are advertised over mDNS, each on its own port"
browse="$(timeout 15 avahi-browse -rtp _airplay._tcp 2>&1 || true)"
while read -r key port; do
  grep -Eq "^=;[^;]*;IPv4;[^;]*;[^;]*;local;[^;]*;$address;$port;" <<<"$browse" \
    || fail "$key not advertised on $address:$port: $browse"
done <<<"$targets"

say "PASSED"
