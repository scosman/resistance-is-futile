# UX research: is the shairport-sync → Home Assistant → Denon RS-232 stack slick?

Research date: 2026-11-28 (web research agent). Short answer: roughly 85–90% of a native AirPlay 2 receiver. Playback, Siri volume and the iPhone volume buttons should feel native. Rough edges are mostly Apple/Home-app side, plus one design detail at power-on.

## 1. AirPlay 2 / Home app reliability

- Adding to Home works, but the Home tile shows "Controls not available" and no now-playing card; Apple only shows it for HomePod/Apple TV device classes. https://github.com/mikebrady/shairport-sync/issues/2182
- Other devices often show the speaker as "No Response"; maintainer confirmed a HomePod mini can still play to it and control volume by Siri once it's in a room. May need Home "Speakers & TV" access = "Anyone on the same network", no password. https://github.com/mikebrady/shairport-sync/issues/1861
- "Not Responding" can block Siri; user fixes: disable IPv6 and re-add, sometimes re-add after iOS/tvOS updates. https://github.com/mikebrady/shairport-sync/issues/1869
- Siri targeting: ask to play in the room (room named "Stereo") rather than naming the speaker. https://github.com/mikebrady/shairport-sync/issues/1627
- Recent bugs: iOS 26 cut-outs after a while (#2077, reduced in dev builds); 1–2 min no sound at start (#2031, open); silence when a HomePod adds the speaker to a playing group (#2343, open since Nov 2026); idle Apple TV hourly interruptions (#2308, fixed in dev); iOS 18.4 not findable due to systemd-resolved mDNS vs Avahi (#2010).
- Releases track Apple quickly (5.5.2 OS 27 compat; 5.6.x fixed sessions stopping). https://github.com/mikebrady/shairport-sync/releases
- Proxmox constraints: NQPTP needs exclusive UDP 319/320 (https://github.com/mikebrady/nqptp); one AirPlay 2 instance per IP (AIRPLAY2.md).

## 2. Volume behaviour

- With `ignore_volume_control`, MQTT `volume` still publishes `airplay_volume,volume,lowest,highest` (only the first field meaningful). Scale 0 to -30 dB, -144 = mute, linear on the slider. https://github.com/mikebrady/shairport-sync/blob/master/MQTT.md
- `run_this_when_volume_is_set` hook passes the same value. 
- Session-start volume: AirPlay 2 asks the receiver to remember the last level (#1592); shairport-sync stores and offers it next session (RELEASENOTES). Reports remain of random levels or dead hardware buttons until reboot (#1732, #2039).
- One-way only: recent AirPlay 2 ignores volume sent back from the receiver (#2167). Knob changes won't move the iPhone slider.
- Siri volume on third-party AirPlay speakers works (Sonos docs; maintainer's HomePod test in #1861).
- Inference: "set volume to 80" ≈ -6 dB AirPlay (pct = dB/30 + 1). Slider drags likely produce event bursts (rate unknown).

## 3. Latency and feel over HA/serial

- HA `denon_rs232` maps `volume_level` 0..1 linearly onto -80..+18 dB (or model min/max), 0.5 dB steps, 9600 baud. Bronze quality, ~22 installs.
- `power_on` sends `PW ON` without waiting; Denon protocol says wait 1 s before the next command; the library waits 3 s before re-querying.
- A two-way Sonos↔receiver blueprint needed ≥500 ms delays and was laggy/fragile; a one-way design avoids that. https://community.home-assistant.io/t/sync-sonos-connect-amp-or-port-volume-and-source-with-your-receiver/358302

## 4. Power automation

- Use active_start/active_end, not play events (Events.md). `active_end` fires after `active_state_timeout`.
- After-play hooks can lag while the buffer drains (#2213).
- Graceful shutdown sends `active_end` (4.3, #1647). `publish_retain` added in 5.0.
- 5.6 bug: metadata stopped over MQTT, but `volume`/`active` still published; fixed in dev (#2314).

## 5. Closest prior art

- arkku/amplifier-control (Rotel RS-232, shairport hooks): single daemon owns serial; sets safe volume before switching input. https://github.com/arkku/amplifier-control
- zegelin/mwha2mqtt: shairport MQTT volume → amp zone volume, ignore_volume_control on. https://github.com/zegelin/mwha2mqtt
- Synchronator: bit-perfect, external amp volume over serial. https://therealmuffin.github.io/synchronator/
- hass-shairport-sync (HA media_player; AirPlay 2 remote control needs 5.6+). https://www.github.com/parautenbach/hass-shairport-sync
- HA whole-house amp thread: "reasonably well", a "grab-bag". https://community.home-assistant.io/t/virtual-airplay-for-whole-house-amplifier/317122

## Recommended design changes (agent's inference)

1. On `active_start`: power on, wait ~3 s, select input, then re-apply the latest AirPlay volume (commands during warm-up are lost: main drift risk).
2. Volume "latest value wins": `mode: restart` + ~150–250 ms debounce; compute target dB from cap/curve, convert with `(dB − min)/range` to undo the integration's linear 0..1 mapping; -144 → mute.
3. Standby: `active_state_timeout` ≈ 300 s, trigger standby on `active_end`.
4. State from retained data (`publish_retain`), binary_sensor from active/volume; never trigger automations on retained event replays.
5. AirPlay is the only volume master.
6. Housekeeping: disable IPv6 + systemd-resolved mDNS in the LXC; room named "Stereo"; consider an ESPHome serial proxy instead of USB passthrough.
