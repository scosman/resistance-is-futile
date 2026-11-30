# shairport-sync integration

## Bottom Line

The planned design works and is now officially supported upstream: one Debian 13 container, several AirPlay 2 instances each bound to its own NIC/IP, one shared NQPTP. It needs shairport-sync ≥ 5.6 (current **5.6.3**, 2026-11-10) and NQPTP **1.2.9** (2026-10-14).

Each instance gets `general.name`, `general.address = "<its IP>"` (plus `interface`, `port = 7000`) and its own ALSA device. Setting `address` makes shairport derive a per-instance AirPlay device ID and NQPTP clock name from the name, and publish a per-instance mDNS hostname that resolves only to that IP.

`stereo` should read events from a **metadata pipe (FIFO) per instance**: `abeg`/`aend`, `paus`/`pres`, `pvol` = `"-15.00,0.00,0.00,0.00"`. Hooks, MQTT and D-Bus are worse fits.

Debian 13 packages 4.3.7 (classic AirPlay only) and no nqptp. Build both from pinned source tags.

## Key Findings

- **Multi-instance is a 5.6 feature with a guide.** "Several AirPlay 2 instances can run on one host" ([AIRPLAY2.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/AIRPLAY2.md); [RunningMultipleInstances.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/ADVANCED%20TOPICS/RunningMultipleInstances.md)). Distinct instances need a name, a socket (address and/or port), an NQPTP clock name (auto `/nqptp-<name>`) and an output device.
- **Set `address`, not just `interface`.** `interface` only scopes the mDNS records, and an unknown interface name is silently ignored. `address` binds RTSP to one IP. It also makes Avahi publish `shairport-<ip>-<port>.local`, so clients "can end up connecting to a different instance than the one they selected" no longer happens ([mdns_avahi.c](https://github.com/mikebrady/shairport-sync/blob/5.6.3/mdns/mdns_avahi.c)). Per-session sockets bind to the arrival IP.
- **One NQPTP, multi-client again in 1.2.9.** Per-client clocks fix the "one room leaves the group → all other instances go silent" bug (nqptp commit `1c4c127`; [discussion #2059](https://github.com/mikebrady/shairport-sync/discussions/2059)). It binds UDP 319/320 on all addresses, `MAX_CLIENTS 16`, and the SMI version must match (`smi11`) ([nqptp releases](https://github.com/mikebrady/nqptp/releases)).
- **Identity = device ID.** The HomeKit/AP2 keypair is seeded from the device-ID string, so a rebuilt container keeps its Home pairing. But the derived ID hashes the *display name*, so a rename becomes a new speaker. Pin `airplay_device_id` to avoid that (code reading).
- **Set `service_type = "airplay2"`.** The default `auto` silently falls back to classic AirPlay if NQPTP is missing (`shairport.c`).
- **One Avahi, scoped.** Multiple responders in one netns collide. Use `allow-interfaces=` for the target NICs. Keep systemd-resolved's mDNS off ([#2010](https://github.com/mikebrady/shairport-sync/issues/2010)) and IPv6 off ([#1869](https://github.com/mikebrady/shairport-sync/issues/1869)). `timingPeerInfo` advertises *all* host addresses, which is harmless on one subnet but bites multi-homed hosts ([#2343](https://github.com/mikebrady/shairport-sync/issues/2343)).
- **Metadata pipe format** (`metadata/pipe.c`): `<item><type>73736e63</type><code>70766f6c</code><length>21</length>\n<data encoding="base64">\n…</data></item>\n`. `pvol` = `"airplay,vol,min,max"` in dB, with 0..-30 and -144 = mute. Under `ignore_volume_control` it is `"<airplay>,0.00,0.00,0.00"` ([METADATA CODES.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/METADATA%20CODES.md), `player.c`). Items are dropped if no reader is attached or the 500-item queue is full. Ordering within an instance is preserved.
- **Event ordering and initial-volume quirks.** On AP2 buffered streams, `pvol`/`pbeg` precede `abeg`. Each session starts with a `pvol` of the "suggested" volume, which after a process restart is `default_airplay_volume` (-24 by default). Set it to -30.0 and debounce.
- **AP2 pause starts the `active_state_timeout` countdown** (default 10 s). `aend` fires after the timeout or on graceful shutdown ([Events.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/ADVANCED%20TOPICS/Events.md), `rtsp.c`, `activity_monitor.c`). Recommended: a short timeout, with `stereo` owning the 5-minute standby/repair timer.
- **Hooks:** `run_this_when_volume_is_set` appends `" %f"` (e.g. `-24.600000`) and forks per event. Without `wait_for_completion` the forks can run out of order, and with it they block RTSP handling. Active hooks get no arguments. Events.md is partly stale.
- **MQTT:** QoS 0, no LWT. Publishes while disconnected are discarded. No `paus`/`pres`. The broker lives in HAOS, so it is a poor event *source* ([MQTT.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/MQTT.md), `mqtt.c`). **D-Bus:** needs a system bus, `dbus_nametag` per instance (5.6.3), and a volume-staleness fix that only landed in 5.6.3.
- **Denon receivers:** `ignore_volume_control = "yes"` and no `volume_max_db` gives the exact-format output path (`audio.c`). Use `output_device = "hw:CARD=<id>,DEV=0"` (not indices, and not `plughw`: "allowing Shairport Sync to transcode if needed", [CONFIGURATIONFILECHANGES5.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/CONFIGURATIONFILECHANGES5.md)), `disable_standby_mode = "auto"`, and optionally a single `output_rate = 48000` to avoid S/PDIF re-lock. True bit-perfect is limited anyway: iPhones send AAC 48k, and sync interpolation adds or drops frames.
- **Outdoor receiver:** software attenuation (no mixer) with `volume_max_db` as a hard cap. Use **whole dB**: the code truncates fractions toward 0 dB (`(int32_t)volume_max_db * 100`). `volume_range_db` is an integer 30-150; ~40-50 dB suits a fixed-knob amp.
- **Build:** trixie 4.3.7 has no AP2 and there is no nqptp; forky has 5.6.2 / 1.2.9 ([packages.debian.org](https://packages.debian.org/shairport-sync), [repology](https://repology.org/project/nqptp/versions)). Configure with `--sysconfdir=/etc --with-airplay-2 --with-ssl=openssl --with-alsa --with-soxr --with-avahi --with-metadata --with-dummy --with-pipe --with-stdout` (MQTT optional; skip `--with-systemd-startup`). Needs `systemd-dev`, `libplist-utils` and `libswresample-dev` on trixie.

## Details

- [multi-instance.md](./multi-instance.md): Q1 in depth. Every config key, the identity derivation code, NQPTP multi-client internals, Avahi behaviour, IPv6, and open upstream issues affecting multi-instance and grouping.
- [event-interfaces.md](./event-interfaces.md): Q2. Exact pipe wire format and hex codes, payload formats, event ordering, loss modes, hooks/MQTT/D-Bus details, comparison table, and Python reading pattern.
- [volume-and-output.md](./volume-and-output.md): Q3. `ignore_volume_control` semantics, how bit-perfect it really is, rate/format/standby settings for optical, software volume math and caps, `active_state_timeout` semantics, ALSA device naming.
- [build-install-debian13.md](./build-install-debian13.md): Q4. Package versions, apt build deps for trixie, NQPTP and shairport configure flags with reasons, update order.
- [config-template.md](./config-template.md): synthesis. Suggested generated config for a Denon target and the outdoor target, plus a supervisor checklist.

## Open Questions / Gaps

- **Not tested on hardware or in an LXC.** All findings come from docs, issues and source reading. Avahi with several NICs on one subnet (hostname-conflict risk) is inferred from Avahi source to be OK. Verify by watching `avahi-daemon` logs in the real container.
- How often iOS sends volume `SET_PARAMETER`s during a slider drag: no measurement found.
- The exact build flags of Debian forky's 5.6.2 package: sources.debian.org and salsa were unreachable from this session.
- Whether NQPTP's `DynamicUser=yes` / `AmbientCapabilities` / `LimitRTPRIO` work in an unprivileged Proxmox LXC: deferred to the Proxmox subtopic.
- Whether `aend` reaches the pipe during a SIGTERM shutdown (thread teardown order), and how a running shairport behaves if NQPTP is restarted under it. Both are unverified, so assume a restart is needed.
- How much the AVR-888's S/PDIF re-lock costs on 44.1k↔48k switches (guides the `output_rate` choice). Manual validation item.
- Open upstream bugs that could hit the POC: [#2345](https://github.com/mikebrady/shairport-sync/issues/2345) (buffered stream silent, packets "out-of-date") and [#2343](https://github.com/mikebrady/shairport-sync/issues/2343) (HomePod seamless group add). Both were open on 2026-11-29.

## Sources

- [shairport-sync 5.6.3 source](https://github.com/mikebrady/shairport-sync/tree/5.6.3): `shairport.c`, `rtsp.c`, `player.c`, `activity_monitor.c`, `audio.c`, `audio_alsa.c`, `common.c`, `mdns/mdns_avahi.c`, `metadata/{pipe,core,pc_queue}.c`, `mqtt.c`, `pair_ap/pair_homekit.c`, `configure.ac`. Authoritative for behaviour; tag 2026-11-10.
- [RunningMultipleInstances.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/ADVANCED%20TOPICS/RunningMultipleInstances.md): the official multi-instance guide (Oct-Nov 2026).
- [Sample config](https://github.com/mikebrady/shairport-sync/blob/5.6.3/scripts/shairport-sync.conf): every config key with its documented meaning (5.6.3).
- [METADATA CODES.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/METADATA%20CODES.md), [Metadata.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/ADVANCED%20TOPICS/Metadata.md), [Events.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/ADVANCED%20TOPICS/Events.md), [MQTT.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/MQTT.md), [D-Bus.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/documents/D-Bus.md): event interface docs (5.6.3; partly stale vs code).
- [AIRPLAY2.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/AIRPLAY2.md), [GetTheBest.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/ADVANCED%20TOPICS/GetTheBest.md), [InitialConfiguration.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/ADVANCED%20TOPICS/InitialConfiguration.md), [SplittingASurroundCard.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/ADVANCED%20TOPICS/SplittingASurroundCard.md), [CONFIGURATIONFILECHANGES5.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/CONFIGURATIONFILECHANGES5.md): formats, volume and ALSA guidance.
- [BUILD.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/BUILD.md), [CONFIGURATION FLAGS.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/CONFIGURATION%20FLAGS.md), [TROUBLESHOOTING.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/TROUBLESHOOTING.md): build deps and flags.
- [shairport-sync releases](https://github.com/mikebrady/shairport-sync/releases): 5.6 / 5.6.1 / 5.6.2 / 5.6.3 notes (Oct-Nov 2026).
- [NQPTP 1.2.9 source and RELEASE_NOTES](https://github.com/mikebrady/nqptp/tree/1.2.9), [nqptp releases](https://github.com/mikebrady/nqptp/releases): multi-client clocks, sockets, service unit (2026-10-14).
- [packages.debian.org shairport-sync](https://packages.debian.org/shairport-sync), [repology nqptp](https://repology.org/project/nqptp/versions), [repology libplist](https://repology.org/project/libplist/versions): Debian versions (as of 2026-11).
- [Audiogravity: AirPlay to a Raspberry Pi](https://audiogravity.app/docs/guides/airplay-raspberry-pi-quality): what formats arrive, and Debian 13's 4.3.7 being classic-only (checked 2026-10-22).
- GitHub issues/discussions: [#1444](https://github.com/mikebrady/shairport-sync/discussions/1444) (2022 same-IP confusion), [#2059](https://github.com/mikebrady/shairport-sync/discussions/2059) (shared-clock silence), [#2167](https://github.com/mikebrady/shairport-sync/issues/2167) (one-way volume), [#2322](https://github.com/mikebrady/shairport-sync/issues/2322), [#2333](https://github.com/mikebrady/shairport-sync/issues/2333), [#2343](https://github.com/mikebrady/shairport-sync/issues/2343), [#2345](https://github.com/mikebrady/shairport-sync/issues/2345) (Oct-Nov 2026).
- [Avahi server.c](https://github.com/avahi/avahi/blob/master/avahi-core/server.c): conflict-handling logic behind the multi-NIC inference.
