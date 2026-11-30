# Research: ir_poc architecture unknowns

## Bottom Line

The planned architecture holds up, and nothing found forces a redesign. Everything below comes from docs and source reading; none of it has been tried on hardware.

- **shairport-sync 5.6.3 + NQPTP 1.2.9** now officially support several AirPlay 2 instances on one host, sharing one NQPTP. Debian 13 ships neither in a usable version, so build both from pinned tags.
- **Events:** `stereo` should read one metadata pipe per instance. Hooks, MQTT and D-Bus are worse fits.
- **IR codes:** the AVR-888 has documented discrete codes for power, zones, inputs and volume up/down, all in classic Denon 15-bit format.
- **ESPHome 2026.11.1:** a stable `api: actions:` action taking `int[]` timings can be awaited from aioesphomeapi until the frame has left the LED. Size limits don't matter at Denon frame sizes.
- **X-Fi HD:** optical and analog are separate PCMs that can run at the same time.
- **LXC:** bind-mount all of `/dev/snd`, and map gid 29 (`audio`) through the idmap.

**The biggest risk to the user's chosen repair strategy:** the volume presets (12-131/133/134, Zone 2 12-135/136/137) are documented for sibling models but are **blank in the 888's own code list**. The user keeps Power On Level = "Last", which rules out the power-on anchor the Denon research suggested. If the presets fail on the bench:
- The main zone falls back to Quick Select. That has documented 888 codes, but in Denon-K format, and it also changes input, surround mode and EQ.
- **Zone 2 has no documented absolute anchor at all.**

Bench-test the presets first, before the policy code is built around them.

## Key Findings

- **Several NICs vs one IP.** One IP per instance (`general.address`) is the shape shairport handles best. It gives each instance its own mDNS hostname and a device ID derived from its name ([shairport](./shairport-sync-integration/summary.md)). Several NICs on one subnet are workable but need extra setup ([Proxmox](./proxmox-lxc-usb-audio/summary.md)):
  - `arp_ignore=1`, `arp_announce=2`, `rp_filter=2`, set in `/etc/sysctl.d/`
  - IPv6 off, one Avahi, no systemd-resolved mDNS
  - ideally, policy routing per source IP

  Upstream's own guide also uses one IP with a different port per instance. That would avoid ARP flux altogether, but the research did not explore it.
- **Identity is the device ID.** The pairing keypair is seeded from it, so a rebuilt container keeps its Home pairing. Because the default ID hashes the display name, pin `airplay_device_id` so a rename doesn't create a new speaker. Set `service_type = "airplay2"` so a missing NQPTP fails loudly instead of falling back to classic AirPlay ([shairport](./shairport-sync-integration/summary.md)).
- **Event ordering quirks the state machine must absorb** ([shairport](./shairport-sync-integration/summary.md)):
  - On AP2 buffered streams, `pvol` and `pbeg` arrive *before* `abeg`. Queue volume while inactive, latest wins; the spec already does this.
  - The first `pvol` after a shairport restart is `default_airplay_volume` (-24 by default), not the phone's level. Set it to -30.0 and never treat the first `pvol` as authoritative.
  - AP2 pause starts the `active_state_timeout` countdown (default 10 s), and `aend` fires when it expires. Use a short timeout plus `paus`/`pres`, and let `stereo` own the 5-minute standby/repair timer.
  - If no reader is attached, or the 500-item queue is full, pipe items are dropped.
- **Denon encoding** ([Denon](./denon-ir-codes/summary.md)):
  - Format: 38 kHz, 264 µs unit, 5 address bits + 8 function bits + 2 frame bits, LSB first, with a 264 µs stop mark and a 43.56 ms lead-out.
  - The second frame inverts the function and frame bits, but not the address.
  - The OEM remote sends Normal, Inverted, Normal per press (about 197 ms). Extra (I, N) pairs read as a held key.
  - Main-zone steps are 0.5 dB. Zone 2 steps are inferred to be 1 dB.
  - Remote ID must stay at 1.
  - Zone 2 volume codes only work if Amp Assign = ZONE2.
- **The transmitter fits the codec** ([ESPHome](./esphome-raw-transmitter/summary.md)):
  - ESPHome's `repeat` resends *identical* timings, so it can't express N, I, N. The Python side should send the whole press, or a run of presses with gaps, as one timings array with trailing negative gaps and `repeat=1`.
  - The action lambda must be `return {timings.begin(), timings.end()};` (2025.11+).
  - `non_blocking: false` + `api.respond` makes `execute_service` return when the transmit is done.
  - A second request waits for the current one; it is never dropped. The RMT queue holds one transmit.
- **USB audio** ([Proxmox](./proxmox-lxc-usb-audio/summary.md)):
  - Address cards by ID, never by number. Proxmox's `devN:` passthrough breaks when card numbers change.
  - X-Fi analog out is device 0 and supports 48/96 kHz only (no 44.1).
  - X-Fi optical is device 1: 44.1/48 kHz, 16 bits on the wire.
  - A third PCM (device 2) is unexplained.

## Implications

- **The anchor strategy depends on one bench result.** Order the manual validation so preset codes are tested first. Then design the anchor layer as a per-zone capability: preset, Quick Select (main only, needs a Denon-K encoder as well as 15-bit), or none. "None" means Zone 2 can only be repaired by relative steps from tracked state.
- **Avoid the 0 dB preset as an anchor.** If Volume Limit is set as a hardware cap, the preset's behaviour against it is undocumented (it probably clamps). A 0 dB anchor also contradicts "never jump up". Use -20 and -40.
- **"Last" fits the repair design.** After a standby repair, the next power-on resumes at the tracked level. Recovery after the amp loses power, though, now depends on whether "Last" survives mains loss, and nobody researched that.
- **Chunk size is set by cancel latency, not buffer limits.** One action call can carry roughly 8,000 timings, about 80 presses. But a blocking transmit can't be cancelled once it starts. Keep chunks short (a few presses) so "latest wins" and cancel stay responsive. Verify by measuring.
- **ALSA device numbers need correcting.** The shairport config template uses `DEV=0` throughout. On the X-Fi, `DEV=0` is *analog*. The Denon main-zone (optical) instance needs `hw:CARD=<id>,DEV=1`, and analog instances need `output_rate = 48000`. A single `output_rate = 48000` everywhere also avoids S/PDIF re-lock.
- **Option 1 has an unsolved audio path.** Option 1 sends one "Stereo" target to both main (optical) and Zone 2 (analog only). The shairport research assumed one X-Fi PCM might feed both outputs. The Proxmox research found they are separate PCMs. So one instance must write to two PCMs, for example through an ALSA multi/route device. Neither subtopic covered this.
- **Startup order is a supervisor concern.** Install and start NQPTP first. Assume a shairport restart is needed after any NQPTP restart. Keep a reader on every pipe before and while shairport runs.

## Conflicts and Uncertainty

- **Same-IP instances:** pre-5.6 discussions said clients confuse instances on one IP. The 5.6 guide says one IP with different ports works, and a 2025 comment blames a shared device ID for the old confusion. The evidence leans toward both layouts working on 5.6.3. Neither has been tested.
- **X-Fi PCM layout:** see the Option 1 item above. The two subtopics' assumptions differ; the Proxmox evidence (separate, independent PCMs) is the more direct source.
- **Air time per press:** the ESPHome research estimated about 130 ms for "a two-frame command". The Denon research's recommended N, I, N press is 96 durations, about 197 ms. Use the Denon figure.
- **Bit-perfect optical:** the Proxmox research says 44.1/16 can be bit-perfect. The shairport research notes iPhones send AAC at 48k and sync interpolation adds or drops frames, so true bit-perfect is limited anyway. This is low impact. It does favour `output_rate = 48000`.
- **Zone 2 Kaseikyo codes:** Denon's own document contradicts itself. Avoid them; every needed Zone 2 function has a 15-bit code.
- **Avahi with several NICs on one subnet:** the research infers from Avahi source that this is fine. Avahi's multi-homed rename bug (#117) is still open.

## Gaps

- **Nothing was run on hardware or in a real LXC.** The ESPHome firmware passed `esphome config` and code generation, but a full compile was blocked by the sandbox proxy. Close this with a compile on a networked machine, then the bench tests below.
- **Bench tests:**
  - Do the 888 presets work, in the main zone and in Zone 2? How do they interact with Volume Limit?
  - Does main Power On Level apply on MAIN ZONE ON as well as on POWER ON?
  - Does "Last" survive loss of mains power?
  - Minimum gap between presses before the amp treats them as a hold.
  - Settle time after power-on. Serial protocol docs suggest 4 s as a starting point.
- **X-Fi on the real unit:** what device 2 is, actual rates, and whether old hang bugs persist on kernel 6.17. Run the 5-minute checklist in the Proxmox research.
- **NQPTP's systemd sandboxing in an unprivileged LXC:** the unit uses `DynamicUser=yes`, ambient `CAP_NET_BIND_SERVICE` and `LimitRTPRIO`. The shairport research deferred this to the Proxmox research, which didn't cover it. Test it when building the container.
- **Option 1 dual-PCM output from one instance:** not researched; see Implications.
- **Unverified shairport behaviour:** whether `aend` reaches the pipe on SIGTERM, how often iOS sends volume during a slider drag, and the cost of S/PDIF re-lock on the 888.
- **Open upstream bugs that may bite:** shairport #2345 (buffered stream goes silent; watch the `arst` counter) and #2343 (multi-homed timing peers; HomePod seamless group add).

## Subtopics

- [shairport-sync integration](./shairport-sync-integration/summary.md): multi-instance, events, volume and output config, build on Debian 13. Headline: 5.6.3 + NQPTP 1.2.9 support the design; bind each instance with `address`; read a metadata pipe per instance; build from source.
- [Proxmox LXC + USB audio](./proxmox-lxc-usb-audio/summary.md): `netN` and ARP/mDNS handling, `/dev/snd` passthrough, the X-Fi HD on Linux, the MacBook host. Headline: bind-mount `/dev/snd` with a gid-29 idmap; X-Fi optical and analog are separate, simultaneous PCMs; several NICs work with sysctls.
- [Denon IR codes and encoding](./denon-ir-codes/summary.md): the 888 code table, 15-bit and Denon-K encoding, remotes, amp settings. Headline: all core codes are documented in 15-bit; presets are only in sibling docs; Quick Select is the documented main-zone fallback anchor.
- [ESPHome thin raw transmitter](./esphome-raw-transmitter/summary.md): action YAML, limits, concurrency, the aioesphomeapi client, prior art. Headline: use an awaitable `api: actions:` raw action (optionally also an `ir_rf_proxy` entity for Home Assistant); limits are no concern; transmits are serialized.
