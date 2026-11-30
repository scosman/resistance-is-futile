# Suggested generated config per target (synthesis)

This is a synthesis of the other docs in this folder: my recommendation, not an upstream example. Every key is from the 5.6.3 [sample config](https://github.com/mikebrady/shairport-sync/blob/5.6.3/scripts/shairport-sync.conf). `stereo` writes one file per target at startup, e.g. `/run/stereo/<key>.conf`, and runs `shairport-sync -c /run/stereo/<key>.conf` as a child (foreground; in 5.6.3 "All logging is to STDERR" and `--log-to-syslog` is "obsolete and is ignored" (`shairport.c ~569`), so `stereo` captures each child's stderr and prefixes it with the target name).

## Denon-feeding target (bit-perfect-ish, volume reported only)

```
general = {
  name = "Stereo";                       // AirPlay label; unique per instance
  service_type = "airplay2";             // die loudly if NQPTP is missing (no silent classic fallback)
  address = "192.168.1.51";              // this target's own IP: binds RTSP + gives a per-instance mDNS hostname
  interface = "eth1";                    // scope the mDNS records to this NIC (an unknown name is silently ignored!)
  port = 7000;                           // the same port on every instance is fine with distinct addresses
  airplay_device_id = 0x02A1B2C3D4E5L;   // optional: stable ID independent of the display name (keep the locally-administered 0x02 bit)
  // nqptp_shared_memory_interface_name is auto-derived ("/nqptp-Stereo") when address/port is set
  ignore_volume_control = "yes";         // full-scale output; volume only reported
  default_airplay_volume = -30.0;        // safe initial/offered volume after a process restart
  // do NOT set volume_max_db here: it disables exact-format output
};
sessioncontrol = {
  active_state_timeout = 20.0;           // short; stereo runs its own 5-min standby/repair timer
  wait_for_completion = "no";
};
alsa = {
  output_device = "hw:CARD=<cardid>,DEV=0";  // card ID, never a bare index (USB order changes)
  output_rate = 48000;                   // one rate: avoids AVR S/PDIF re-lock between 44.1k/48k streams ("auto" = passthrough)
  // output_format = "auto";             // let shairport pick; log ssnc/odsc to see the result
  disable_standby_mode = "auto";         // keep S/PDIF clocked while active (no re-lock between tracks)
};
metadata = {
  enabled = "yes";
  include_cover_art = "no";
  pipe_name = "/run/stereo/stereo.metadata";
  bitrate_stats_interval = 1.0;          // enables ssnc/arst for silent-stream detection
};
diagnostics = {
  log_verbosity = 0;                     // stereo --dev could raise to 1
};
```

## Outdoor target (software volume, hard cap)

The differences from the above:
```
general = {
  name = "Outdoor Speakers";
  address = "192.168.1.53"; interface = "eth3"; port = 7000; service_type = "airplay2";
  ignore_volume_control = "no";
  volume_max_db = -10.0;                 // hard cap at AirPlay 0.0; use WHOLE dB (fractions are truncated toward 0 dB)
  volume_range_db = 50;                  // integer 30..150
  volume_control_profile = "standard";   // or "flat" / "dasl_tapered"
  default_airplay_volume = -30.0;
};
alsa = {
  output_device = "hw:CARD=<cardid>,DEV=0";
  // no mixer_control_name => software attenuation with dither
  disable_standby_mode = "auto";         // optional: avoid DAC pops
};
```

## Supervisor checklist (from the findings)

1. Before the instances start, `nqptp` and `avahi-daemon` must be running (and `dbus`). `nqptp -V` and `shairport-sync -V` must both say `smi11`.
2. For each target: `mkfifo` the pipe, open it `O_RDWR|O_NONBLOCK`, then spawn the child. Parse `<item>…</item>` fragments and decode base64 data.
3. Events: `abeg`/`aend` (active), `paus`/`pres` (AP2 pause/resume), `pbeg`/`pend`, `pvol` (use field 1; -144 = mute). Expect `pvol`/`pbeg` before `abeg` on buffered streams, and an initial `pvol` equal to `default_airplay_volume` after a restart.
4. On child exit (DAC unplugged, NQPTP restarted, `die()`): restart with backoff. Don't let an `aend` from a deliberate stop trigger amp standby.
5. `stereo doctor`: parse `shairport-sync -V`, check `avahi-browse -rt _airplay._tcp` shows each name resolving to its own `shairport-<ip>-7000.local` / IP, and log `odsc`/`sdsc`/`styp` per session.
6. In the container: no `systemd-resolved` mDNS. `avahi-daemon.conf`: `allow-interfaces=<target NICs>`, `use-ipv6=no` (or IPv6 disabled on the NICs).
