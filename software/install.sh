#!/usr/bin/env bash
# Installs everything the stereo service needs inside its Debian 13 container: pinned NQPTP and
# shairport-sync builds, uv and the Python environment, the stereo and nqptp users, Avahi /
# IPv6 / resolved settings, and the systemd units. Idempotent: re-run it after `git pull`.
#
#   sudo ./install.sh                 # in the container
#   sudo ./install.sh --no-systemd    # in a plain Docker container (install test): no systemctl
set -euo pipefail

NQPTP_VERSION=1.2.9
SHAIRPORT_VERSION=5.6.3
UV_VERSION=0.11.32

SOFTWARE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUILD_DIR=/usr/local/src/stereo-build
UV=/usr/local/bin/uv
PYTHON_DIR=/opt/stereo/python   # uv-managed Python, readable by the service user

BUILD_PACKAGES=(
  build-essential git autoconf automake libtool pkg-config
  libpopt-dev libconfig-dev libasound2-dev libavahi-client-dev libssl-dev libsoxr-dev
  libplist-dev libsodium-dev uuid-dev libgcrypt20-dev xxd libplist-utils
  libavutil-dev libavcodec-dev libavformat-dev libswresample-dev systemd-dev
)
# v4l-utils: ir-ctl, for checking the LIRC (MCE USB) transmitter by hand (irtx/deploy/).
RUNTIME_PACKAGES=(
  avahi-daemon avahi-utils dbus alsa-utils curl ca-certificates iproute2 procps v4l-utils
)

use_systemd=1

say() { printf '==> %s\n' "$*"; }
die() { printf 'install.sh: %s\n' "$*" >&2; exit 1; }

usage() {
  sed -n '2,7p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

parse_args() {
  while (($#)); do
    case "$1" in
      --no-systemd) use_systemd=0 ;;
      -h | --help) usage; exit 0 ;;
      *) die "unknown option: $1 (see --help)" ;;
    esac
    shift
  done
}

install_packages() {
  say "apt packages"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -q
  apt-get install -y -q --no-install-recommends "${BUILD_PACKAGES[@]}" "${RUNTIME_PACKAGES[@]}"
}

# Prints a command's version output, or nothing if it isn't installed.
version_of() { "$@" 2>&1 || true; }

fresh_clone() {
  local url=$1 tag=$2 dir=$3
  rm -rf "$dir"
  git clone -q --depth 1 --branch "$tag" "$url" "$dir"
}

build_nqptp() {
  if [[ "$(version_of nqptp -V)" == *"Version: $NQPTP_VERSION"* ]]; then
    say "nqptp $NQPTP_VERSION already installed"
    return
  fi
  say "building nqptp $NQPTP_VERSION"
  local dir="$BUILD_DIR/nqptp"
  fresh_clone https://github.com/mikebrady/nqptp.git "$NQPTP_VERSION" "$dir"
  (
    cd "$dir"
    autoreconf -fi
    ./configure --with-systemd-startup
    make -j"$(nproc)"
    make install
  )
}

build_shairport() {
  if [[ "$(version_of shairport-sync -V)" == "$SHAIRPORT_VERSION"-* ]]; then
    say "shairport-sync $SHAIRPORT_VERSION already installed"
    return
  fi
  say "building shairport-sync $SHAIRPORT_VERSION"
  local dir="$BUILD_DIR/shairport-sync"
  fresh_clone https://github.com/mikebrady/shairport-sync.git "$SHAIRPORT_VERSION" "$dir"
  (
    cd "$dir"
    autoreconf -fi
    # No --with-systemd-startup: stereo runs the instances itself. dummy/pipe/stdout are the
    # hardware-free backends for testing.
    ./configure --sysconfdir=/etc \
      --with-airplay-2 --with-ssl=openssl \
      --with-alsa --with-soxr --with-avahi \
      --with-metadata \
      --with-pipe --with-dummy --with-stdout
    make -j"$(nproc)"
    make install
  )
}

install_uv() {
  if [[ "$(version_of "$UV" --version)" == "uv $UV_VERSION"* ]]; then
    say "uv $UV_VERSION already installed"
    return
  fi
  say "installing uv $UV_VERSION"
  local name tmp url
  name="uv-$(uname -m)-unknown-linux-gnu"
  url="https://github.com/astral-sh/uv/releases/download/$UV_VERSION/$name.tar.gz"
  tmp="$(mktemp -d)"
  curl -fsSL -o "$tmp/$name.tar.gz" "$url"
  curl -fsSL -o "$tmp/$name.tar.gz.sha256" "$url.sha256"
  (cd "$tmp" && sha256sum --quiet -c "$name.tar.gz.sha256")
  tar -xzf "$tmp/$name.tar.gz" -C "$tmp"
  install -m 755 "$tmp/$name/uv" "$tmp/$name/uvx" /usr/local/bin/
  rm -rf "$tmp"
}

create_users() {
  say "users"
  if ! id nqptp >/dev/null 2>&1; then
    useradd --system --user-group --no-create-home --home-dir /nonexistent \
      --shell /usr/sbin/nologin nqptp
  fi
  if ! id stereo >/dev/null 2>&1; then
    useradd --system --user-group --no-create-home --home-dir /var/lib/stereo \
      --shell /usr/sbin/nologin stereo
  fi
  # audio: the DACs; dialout: the Denon serial adapter (/dev/stereo-serial/denon-serial).
  usermod -a -G audio,dialout stereo
}

check_repo_readable() {
  if ! runuser -u stereo -- test -r "$SOFTWARE_DIR/pyproject.toml"; then
    die "the stereo user can't read $SOFTWARE_DIR: clone the repo under /opt (world-readable)"
  fi
}

python_env() {
  say "Python environment (uv sync)"
  # Python goes outside root's home so the service user can run it. Login shells get the same
  # setting, so a later `uv sync` by hand doesn't install a second Python under /root.
  mkdir -p "$PYTHON_DIR"
  printf 'export UV_PYTHON_INSTALL_DIR=%s\n' "$PYTHON_DIR" >/etc/profile.d/stereo-uv.sh
  (cd "$SOFTWARE_DIR" && UV_PYTHON_INSTALL_DIR="$PYTHON_DIR" "$UV" sync --frozen --no-dev)
  # `stereo doctor`, `stereo ir ...` and `irtx doctor` (the LIRC transmitter) from any directory.
  ln -sfn "$SOFTWARE_DIR/.venv/bin/stereo" /usr/local/bin/stereo
  ln -sfn "$SOFTWARE_DIR/.venv/bin/irtx" /usr/local/bin/irtx
}

secrets_file() {
  local env_file="$SOFTWARE_DIR/.env"
  if [[ ! -e "$env_file" ]]; then
    say "creating .env from .env.example (fill it in)"
    cp "$SOFTWARE_DIR/.env.example" "$env_file"
  fi
  chown root:stereo "$env_file"
  chmod 640 "$env_file"
}

network_config() {
  say "Avahi, resolved and IPv6 settings"
  local nics
  nics="$(ls /sys/class/net | grep -vx lo | paste -sd, -)"
  local conf=/etc/avahi/avahi-daemon.conf
  sed -i -E "s/^#?use-ipv6=.*/use-ipv6=no/" "$conf"
  sed -i -E "s/^#?allow-interfaces=.*/allow-interfaces=$nics/" "$conf"
  grep -qx "allow-interfaces=$nics" "$conf" || die "couldn't set allow-interfaces in $conf"

  mkdir -p /etc/systemd/resolved.conf.d
  printf '[Resolve]\nMulticastDNS=no\nLLMNR=no\n' >/etc/systemd/resolved.conf.d/90-stereo.conf

  mkdir -p /etc/sysctl.d
  cat >/etc/sysctl.d/90-stereo-ipv6.conf <<'EOF'
# IPv6 off: avoids avahi's spurious name conflicts and AirPlay clients picking an IPv6 address.
net.ipv6.conf.all.disable_ipv6 = 1
net.ipv6.conf.default.disable_ipv6 = 1
EOF
}

install_units() {
  say "systemd units"
  sed -e "s|@SOFTWARE_DIR@|$SOFTWARE_DIR|g" \
    -e "s|@UV@|$UV|g" \
    -e "s|@PYTHON_DIR@|$PYTHON_DIR|g" \
    "$SOFTWARE_DIR/systemd/stereo.service" >/etc/systemd/system/stereo.service
  mkdir -p /etc/systemd/system/nqptp.service.d
  install -m 644 "$SOFTWARE_DIR/systemd/nqptp-override.conf" \
    /etc/systemd/system/nqptp.service.d/override.conf
}

start_services() {
  local had_env=$1
  say "starting services"
  # Only our file: in an unprivileged container most of /proc/sys is read-only. -e: no IPv6 in
  # the kernel at all is fine too.
  sysctl -e -q -p /etc/sysctl.d/90-stereo-ipv6.conf
  systemctl daemon-reload
  systemctl enable avahi-daemon
  systemctl restart avahi-daemon   # picks up the config above (dbus comes with it)
  systemctl enable nqptp
  systemctl restart nqptp          # picks up a rebuilt binary
  systemctl enable stereo
  if [[ "$had_env" == 1 ]]; then
    systemctl restart stereo
  else
    say "fill in $SOFTWARE_DIR/.env, then: systemctl start stereo"
  fi
}

main() {
  parse_args "$@"
  [[ $EUID -eq 0 ]] || die "run as root"
  local had_env=0
  [[ -e "$SOFTWARE_DIR/.env" ]] && had_env=1

  install_packages
  mkdir -p "$BUILD_DIR"
  build_nqptp
  build_shairport
  install_uv
  create_users
  check_repo_readable
  python_env
  secrets_file
  network_config
  install_units
  if ((use_systemd)); then
    start_services "$had_env"
  else
    say "--no-systemd: not touching systemctl or sysctl"
  fi

  say "installed: nqptp $(version_of nqptp -V | head -n1)"
  say "installed: shairport-sync $(version_of shairport-sync -V | head -n1)"
  say "next: stereo doctor"
}

main "$@"
