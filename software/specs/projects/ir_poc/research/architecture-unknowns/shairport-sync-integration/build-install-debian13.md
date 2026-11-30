# Build and install on Debian 13 (trixie)

Research date 2026-11-29.

## Packaged versions: not usable

| Suite | shairport-sync | nqptp | Source |
|---|---|---|---|
| Debian 13 trixie (stable) | **4.3.7-1** | **not packaged** | [packages.debian.org search](https://packages.debian.org/shairport-sync), [repology nqptp](https://repology.org/project/nqptp/versions) |
| Debian 14 forky (testing) / sid | 5.6.2-3+b1 | 1.2.9 | same |
| trixie-backports | none listed | none | packages.debian.org search (no backports hit) |

- The trixie 4.3.7 package is classic AirPlay. Its version string reads `4.3.7-libdaemon-OpenSSL-Avahi-ALSA-…` with no `AirPlay2`, and "`nqptp` [is] not in trixie" ([Audiogravity guide](https://audiogravity.app/docs/guides/airplay-raspberry-pi-quality), 2026-10-22, citing the 4.3.7-1 `debian/rules`). Even an AP2 4.3.7 would be too old: multi-instance support arrived in 5.6 / NQPTP 1.2.9 (`multi-instance.md`).
- forky's 5.6.2 has the right major version, but: it lacks the 5.6.3 fixes (D-Bus volume, metadata stale-connection fix, D-Bus name tags, `metadata` mDNS backend); pulling testing packages into a stable container is fragile; and I could not fetch its `debian/rules` to confirm which flags it was built with (`--with-mqtt-client`? `--with-metadata`?). sources.debian.org and salsa were unreachable from this session.
- **Decision: build both from source, pinned to tags (`nqptp` 1.2.9, `shairport-sync` 5.6.3), in `install.sh`.** This is the upstream-documented path. A Debian 13 Dockerfile in the wild does the same thing ([miair-next Dockerfile](https://raw.githubusercontent.com/deerwan/miair-next/v0.10.0/Dockerfile), `FROM debian:trixie-slim`, building 5.5.2 + nqptp 1.2.8).

## Build dependencies (Debian 13)

From [BUILD.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/BUILD.md) "Debian / Raspberry Pi OS / Ubuntu", plus what this build adds:

```bash
apt-get install -y --no-install-recommends \
  build-essential git autoconf automake libtool pkg-config \
  libpopt-dev libconfig-dev libasound2-dev avahi-daemon libavahi-client-dev libssl-dev libsoxr-dev \
  libplist-dev libsodium-dev uuid-dev libgcrypt20-dev xxd libplist-utils \
  libavutil-dev libavcodec-dev libavformat-dev libswresample-dev \
  systemd-dev \
  libmosquitto-dev   # only if --with-mqtt-client
```

Notes:
- `systemd-dev`: "Building on Ubuntu 24.10 or Debian 13 ("Trixie") and later ... requires `systemd-dev`" (BUILD.md, with a warning about backports systems).
- `libswresample-dev`: `configure.ac` (AirPlay 2 branch) calls `PKG_CHECK_MODULES([libswresample], ...)`, but BUILD.md's apt list omits it. It may arrive as a dependency of `libavcodec-dev`; list it explicitly anyway.
- `libplist-utils` provides `plistutil`, which `configure` requires for AP2 ("plistutil can not be found ... Maybe it's in the apt package libplist-utils"). trixie has libplist **2.6.0** ([repology](https://repology.org/project/libplist/versions)). `configure` needs ≥ 2.0.0 and only enables extra code for ≥ 2.3 / ≥ 2.7. The unbalanced-XML build bug [#2325](https://github.com/mikebrady/shairport-sync/issues/2325) was seen with libplist 2.8.0 on macOS and fixed in 5.6.3.
- `libgcrypt-dev` in BUILD.md is a virtual name; on Debian the real package is `libgcrypt20-dev`, which apt resolves either way.
- AAC: AirPlay 2 buffered audio needs an FFmpeg AAC decoder that handles `fltp` ([TROUBLESHOOTING.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/TROUBLESHOOTING.md#aac-decoder-issues-airplay-2-only)). Debian's libavcodec ships FFmpeg's native `aac` decoder (inference; check with `ffmpeg -decoders | grep -i aac` in the test VM, or just play a buffered stream).
- `avahi-daemon` (and with it the system `dbus`) must run in the container. The Avahi client library registers services through the daemon over D-Bus ([RunningMultipleInstances.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/ADVANCED%20TOPICS/RunningMultipleInstances.md): "the rooms register their AirPlay services through it over a shared D-Bus socket").

## NQPTP 1.2.9

From the [NQPTP README](https://github.com/mikebrady/nqptp/blob/1.2.9/README.md):
```bash
git clone --depth 1 --branch 1.2.9 https://github.com/mikebrady/nqptp.git
cd nqptp && autoreconf -fi && ./configure --with-systemd-startup && make && make install
systemctl enable --now nqptp
```
- "Please use `git`!": the version string embeds `git describe`, so `nqptp -V` should report `Version: 1.2.9... Shared Memory Interface Version: smi11.`
- The unit (`nqptp.service.in`) uses `DynamicUser=yes`, `AmbientCapabilities=CAP_NET_BIND_SERVICE` and `LimitRTPRIO=6`. Whether these work in an unprivileged LXC (user namespaces, RT priority) is for the Proxmox subtopic. If `DynamicUser` fails there, a fixed `nqptp` user with the same capability is the fallback (as in the [CCCHH NixOS config](https://git.hamburg.ccc.de/bendodroid/nix-infra/commit/c72b30aa6a30186eed46999cc1c5b35e0b58c934)).
- 1.2.7 added `--with-systemdsystemunitdir=` and uses `pkg-config` to find the unit dir ([nqptp releases](https://github.com/mikebrady/nqptp/releases)).
- Re-installs: "remove the startup service file as described in the README" when updating from ≤ 1.2.4. Not applicable to a fresh container, but `install.sh` should be idempotent.

## shairport-sync 5.6.3: configure flags for ir_poc

```bash
git clone --depth 1 --branch 5.6.3 https://github.com/mikebrady/shairport-sync.git
cd shairport-sync && autoreconf -fi
./configure --sysconfdir=/etc \
  --with-airplay-2 --with-ssl=openssl \
  --with-alsa --with-soxr --with-avahi \
  --with-metadata \
  --with-dummy --with-pipe --with-stdout
# optional: --with-mqtt-client  (not needed if stereo reads the pipe)
# deliberately NOT: --with-systemd-startup (stereo supervises the instances), --with-dbus-interface/--with-mpris-interface
make -j"$(nproc)" && make install
```

| Flag | Why | Source |
|---|---|---|
| `--with-airplay-2` | AP2; pulls in FFmpeg automatically ("`--with-ffmpeg` is automatically enabled for AirPlay 2") | [CONFIGURATION FLAGS.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/CONFIGURATION%20FLAGS.md) |
| `--with-ssl=openssl` | "AirPlay 2 operation requires the OpenSSL libraries, so the option `--with-ssl=openssl` is mandatory." | same |
| `--with-alsa` | "recommended for highest quality" | same |
| `--with-soxr` | "improved interpolation. Recommended." | same |
| `--with-avahi` | mDNS via the system avahi-daemon | BUILD.md |
| `--with-metadata` | metadata feed + pipe (`configure.ac`: `with_metadata` sets `DEFAULT_INCLUDE_PIPE_METADATA`); in AP2 also enables the metadata hub | `configure.ac ~405-443` |
| `--with-dummy`, `--with-pipe`, `--with-stdout` | backends for the hardware-free cloud VM / CI (`-o dummy` discards audio; `-o pipe`/`stdout` lets tests check that audio flowed). The official Docker image builds the same set. | `configure.ac ~83-97`; [docker/Dockerfile](https://github.com/mikebrady/shairport-sync/blob/5.6.3/docker/Dockerfile) |
| `--with-mqtt-client` | only if MQTT is used as an event source (not recommended, see `event-interfaces.md`) | MQTT.md |
| *(omit)* `--with-systemd-startup` | its unit would run a default single instance on `/etc/shairport-sync.conf`. `stereo` runs the instances itself. | BUILD.md §5 |

Defaults to be aware of:
- `--with-create-user-group` defaults **on** (`configure.ac ~126`). `make install` creates a `shairport-sync` user/group. Run the children as that user, in group `audio`.
- `--with-configfiles` defaults on. It installs `/etc/shairport-sync.conf(.sample)`. Harmless; `stereo` passes `-c` per instance.
- The build guide says "Note that Shairport Sync does not work well in virtual machines – YMMV". For the cloud VM, that means using the dummy/pipe backends and not judging audio quality there.

Verify after install: `shairport-sync -V` should contain `5.6.3-AirPlay2-smi11-OpenSSL-Avahi-ALSA-soxr-metadata-...-sysconfdir:/etc`. The issue #2333 environment, for comparison, printed `5.6.2-AirPlay2-smi11-OpenSSL-Avahi-ALSA-soxr-metadata-mqtt-sysconfdir:/etc` ([#2333](https://github.com/mikebrady/shairport-sync/issues/2333)). The `smi11` must match `nqptp -V`. `stereo doctor` can check both strings.

## Update path

- Order matters: "update and install NQPTP first, then update and install Shairport Sync. Then, restart NQPTP and Shairport Sync, in that order." ([5.6 release](https://github.com/mikebrady/shairport-sync/releases/tag/5.6)). With `stereo` supervising, the order is: `systemctl restart nqptp`, then restart `stereo`.
- A shairport-sync/NQPTP SMI mismatch is a startup `die()` with an explicit message (`shairport.c ~2165-2185`), so the supervisor will see a clear failure rather than silent breakage.
- Pin the tags in `install.sh`. Releases track Apple OS changes quickly (5.5.2 was an "OS 27 compatibility update"), so plan to bump pins.
