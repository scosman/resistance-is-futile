# Research Plan: ir_poc architecture unknowns

## Goal

Resolve the external unknowns that the `ir_poc` architecture (spec step 4) depends on, so `architecture.md` can name exact libraries, config keys, protocols and limits instead of guessing. These are the four research items listed in `functional_spec.md` ("Research" section), widened just enough to cover the integration details the architecture needs. Existing notes in `stereo_v2/docs/research/` (`ir_volume.md`, `ux_stack.md`) are the starting point; build on them, don't repeat them.

## Run

- Model: same as the session (Opus tier); subtopic agents and summary agent alike.
- Web tools: Tavily (search + extract), Exa (search + fetch), plus built-in WebSearch/WebFetch where available.

## Subtopics

- [ ] shairport-sync integration — multi-instance in one LXC, event/volume reporting to a supervising Python process, config keys
- [x] Proxmox LXC + USB audio — multiple NICs, USB DAC passthrough, X-Fi HD on Linux, Debian 13 packaging
- [x] Denon IR codes and encoding — exact AVR-2308CI/888 codes, protocol, timings, Zone 2 codes
- [ ] ESPHome thin raw transmitter — user-defined actions with arrays, raw transmit limits, aioesphomeapi client

## Focus Details

### shairport-sync integration

Current shairport-sync release (5.6.x or newer as of late 2026) and NQPTP. Questions: (1) Can several AirPlay 2 instances run in one Linux container, each bound to its own network interface/IP, sharing one NQPTP? What config keys do that (`interface`, `port`, `airplay_device_id`, `name`, mDNS/avahi per-interface behaviour), and what are the documented pitfalls (same-host multi-instance issues, avahi advertising on the wrong interface, IPv6)? (2) How does a supervising process best receive events from instances it launches: metadata pipe (`pipe_name`, item codes for active start/end `pbeg`/`pend`/`abeg`/`aend`, volume `pvol`), `run_this_before_entering_active_state` / `run_this_after_exiting_active_state` / `run_this_when_volume_is_set` hooks, MQTT, D-Bus? Give the exact format of volume and active-state data in each, latency, and reliability notes; recommend one. (3) `ignore_volume_control`, software volume (`volume_range_db`, `volume_max_db`, mixer vs. software attenuation) for the outdoor receiver; `active_state_timeout`; `alsa` output device naming (`output_device = "hw:..."`, `plughw`), sample rate/format settings for bit-perfect optical out. (4) Build/install on Debian 13: is a packaged version recent enough, or build from source (configure flags for AirPlay 2, metadata, MQTT, avahi, alsa, soxr)? Out of scope: USB DAC hardware details and LXC config (Proxmox subtopic), IR (other subtopics).

### Proxmox LXC + USB audio

Proxmox VE 9 (kernel 6.17) unprivileged Debian 13 LXC. Questions: (1) `pct create` / config for multiple network interfaces (net0..netN, each own MAC/IP on the same bridge) and whether mDNS/AirPlay works per-interface from one container (ARP flux / reverse-path issues with several NICs on one subnet; sysctl fixes like `arp_ignore`/`arp_announce`, policy routing). (2) USB audio passthrough into an unprivileged LXC: `/dev/snd` bind mounts, `lxc.cgroup2.devices.allow c 116:* rwm`, `dev0:` entries in newer Proxmox, idmap/group permissions for the `audio` group, stability across replug/reboot (stable card naming via udev or ALSA card IDs). (3) Creative Sound Blaster X-Fi HD (USB) on Linux: class compliant with `snd-usb-audio`? Does it output on optical (S/PDIF) and line out at the same time? Are they separate PCM devices or one with mixer switches; any `amixer` controls needed; supported sample rates. Known quirks. (4) Note any USB audio clock/xrun issues on MacBook Pro hosts. Out of scope: shairport-sync config (other subtopic).

### Denon IR codes and encoding

Denon AVR-2308CI / AVR-888 (2007–2008 family). Questions: (1) Find Denon's official "IR codes" and "Zone2 IR codes" documents for the AVR-2308CI (manualsnet and similar) or equivalent AVR-3808/2808/888 code lists; extract discrete codes for: power on/off, main zone on/off, Zone 2 on/off, discrete input select (especially the optical input the main zone uses and the analog input for Zone 2, e.g. CD), master volume up/down, master volume presets (0/-20/-40 dB), Zone 2 volume up/down and presets, mute on/off if discrete. (2) Which IR protocol these use: classic Denon 15-bit (device/OBC, with inverted second frame) vs. Denon-K / Kaseikyo 48-bit; what "02-225" and "12-131" notation means in hifi-remote terms (device-subdevice? device-OBC?) and how to turn each into exact pulse/space timings (carrier, header, bit timings, frame gap, repeat structure, the inverted-frame rule). Cite the protocol spec (e.g. hifi-remote DecodeIR / IRP notation such as `{38k,264}<1,-3|1,-7>(D:5,F:8,0:2,-165,D:5,~F:8,3:2,-165)+`). (3) Any LIRC config files, Pronto hex, IRDB/Flipper-IRDB entries, or ESPHome/Home Assistant projects for these models that confirm codes; whether the RC-1078/RC-1104 remotes use the same device codes. (4) Whether the AVR-888 has a "Power On Level" setting for Zone 2 too, and how volume presets interact with Volume Limit. Out of scope: ESPHome mechanics (other subtopic).

### ESPHome thin raw transmitter

ESPHome current release (2026). Questions: (1) Defining a native-API user action (`api: actions:` formerly `services:`) that takes `int[]` timings plus ints (carrier_hz, repeat, gap_ms) and calls `remote_transmitter.transmit_raw` from a lambda with those values; exact YAML and lambda syntax; how repeat + wait_time work for raw transmits. (2) Limits: max array length in one API call (protobuf message size), ESP32 RMT buffer/symbol limits (`rmt_symbols`, `use_dma`, new IDF RMT driver in recent ESPHome), max timings per transmit, whether transmits block the main loop, and how to queue calls safely (what happens if a second action arrives mid-transmit). (3) Carrier settings: `carrier_duty_percent`, setting carrier frequency at runtime per call, inverted/open-drain pin for a future wired jack. (4) Python client: `aioesphomeapi` current API for connecting with an encryption key (noise PSK), listing user services/actions, calling one with array args, reconnect logic (`ReconnectLogic`), and how long a call takes / whether it confirms completion. (5) Any existing projects that did exactly this (generic raw IR action driven from Python/HA). Out of scope: Denon code values (other subtopic).
