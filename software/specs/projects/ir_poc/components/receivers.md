---
status: complete
---

# Component: Receivers (shairport-sync supervision and events)

Package `stereo.receivers`. Renders one shairport-sync config per target, runs each instance as a child process, and turns its metadata pipe into `ReceiverEvent`s. Research: [shairport-sync-integration](../research/architecture-unknowns/shairport-sync-integration/summary.md), especially `event-interfaces.md` and `config-template.md` there.

## Versions and system services

- shairport-sync **5.6.3** and NQPTP **1.2.9**, built from pinned tags by `install.sh` (both report `smi11`; a mismatch makes shairport `die()` at startup, which `doctor` checks first).
- One `nqptp.service` for the container (systemd, before `stereo`). Upstream's unit plus `systemd/nqptp-override.conf`, which replaces `DynamicUser=yes` with a static `nqptp` user and keeps `AmbientCapabilities=CAP_NET_BIND_SERVICE`. `DynamicUser` in an unprivileged LXC wasn't covered by the research, so a static user is used to remove that risk.
- One `avahi-daemon` (with `dbus`), `allow-interfaces=` the container NIC(s), `use-ipv6=no`. systemd-resolved mDNS off. IPv6 disabled on the NICs.

## shairport_conf.py

```python
def render(target: TargetConfig, net: NetworkConfig, run_dir: Path, airplay_db: float | None) -> str
```

Pure function, golden-file tested. Per target:

```
general = {
  name = "<target.name>";
  service_type = "airplay2";                 // fail loudly if NQPTP is missing
  address = "<address>";                     // layout A: the container IP (all targets); B: the target's own IP
  interface = "<iface>";                     // layout B only
  port = <target.port>;                      // A: unique per target (7000, 7001, 7002); B: may all be 7000
  airplay_device_id = <target.device_id>L;   // pinned; keeps Home pairing across renames and rebuilds
  default_airplay_volume = <airplay_db or -30.0>;   // volume continuity, below
  // denon targets:
  ignore_volume_control = "yes";
  // outdoor targets:
  ignore_volume_control = "no";
  volume_max_db = <whole dB>;  volume_range_db = <int>;
};
sessioncontrol = { active_state_timeout = 20.0; wait_for_completion = "no"; };
alsa = {
  output_device = "<target.output>";          // "hw:CARD=...,DEV=..." only (validated)
  output_rate = 48000;                        // one rate: X-Fi analog has no 44.1k; avoids S/PDIF re-lock
  disable_standby_mode = "auto";
};
metadata = {
  enabled = "yes"; include_cover_art = "no";
  pipe_name = "<run_dir>/<key>.metadata";
  bitrate_stats_interval = 1.0;               // ssnc/arst: silent-stream detector, logged
};
diagnostics = { log_verbosity = 0; };         // 1 with --dev
```

Setting `address` in both layouts gives every instance its own mDNS hostname (`shairport-<ip>-<port>.local`) and its own NQPTP client name, which is what makes one IP with several ports work (layout A). Written to `<run_dir>/<key>.conf` at each (re)spawn.

### Volume continuity

After a shairport-sync process restarts, the first volume of a session is `default_airplay_volume`, not the receiver's previous level ([research](../research/architecture-unknowns/shairport-sync-integration/event-interfaces.md)). `stereo` persists each target's last `airplay_db` and writes it as `default_airplay_volume` on every spawn. The receiver then offers its real last level to clients after a restart, and the first `pvol` agrees with the amp's tracked level. With no saved value it uses -30.0, the bottom of the curve (safe).

### Option 1 audio path B (later phase)

When a denon target sets `output = "stereo_both"`, `render` also writes `<run_dir>/asound.conf` defining:

```
pcm.stereo_both {
  type plug
  slave.pcm { type multi
    slaves.a.pcm "hw:CARD=HD,DEV=1"  slaves.a.channels 2     # optical → main
    slaves.b.pcm "hw:CARD=HD,DEV=0"  slaves.b.channels 2     # analog → Zone 2
    bindings [ {slave a channel 0} {slave a channel 1} {slave b channel 0} {slave b channel 1} ] }
  ttable { 0.0 1  1.1 1  0.2 1  1.3 1 }
}
```

and the child is started with `ALSA_CONFIG_PATH=/usr/share/alsa/alsa.conf:<run_dir>/asound.conf`. Both outputs are on the same USB device, so they share a clock. Whether shairport's sync timing behaves through `plug`/`multi` is the open question for that phase's test. Not used by default.

## metadata.py

```python
class MetadataReader:
    def __init__(self, target: str, path: Path, emit: Callable[[ReceiverEvent], None]) -> None
    def open(self) -> None     # mkfifo if absent; fd = os.open(path, O_RDWR | O_NONBLOCK); loop.add_reader
    def close(self) -> None
```

- Opened **before** the child is spawned and kept open across child restarts. `O_RDWR` holds a writer reference, so the reader never sees EOF when the child exits, and shairport never finds "no reader" (which would drop items).
- Reads bytes into a buffer, splits on `</item>\n`, parses each fragment with a regex: `<type>(hex8)</type><code>(hex8)</code><length>(\d+)</length>` plus optional `<data encoding="base64">(...)</data>`. Not an XML parser (the stream is a sequence of fragments). A fragment that doesn't match is logged at DEBUG and skipped. The buffer is capped at 64 KiB; on overflow it is cleared up to the next `<item>`.
- Mapping (type `ssnc` only; `core` items ignored):

| Code | Event |
|---|---|
| `abeg` | `active_start` |
| `aend` | `active_end` |
| `paus` | `pause` |
| `pres`, `prsm` | `resume` |
| `pvol` | `volume`, `airplay_db` = first comma field; must parse as a float equal to -144.0 or within [-30.0, 0.0], otherwise dropped |
| `odsc`, `sdsc`, `styp` | logged at INFO (received/output audio format; manual validation P3) |
| `arst` | logged at DEBUG; a `too_late` count rising for 10 s while active logs a WARNING ("playing but silent", upstream #2345) |
| others | ignored |

`pbeg`/`pend` are ignored: `abeg`/`aend` + `paus`/`pres` carry the policy-relevant state.

## supervisor.py

```python
class ReceiverSupervisor:
    def __init__(self, targets: list[TargetConfig], net: NetworkConfig, run_dir: Path,
                 binary: str, emit: Callable[[ReceiverEvent], None],
                 get_airplay_db: Callable[[str], float | None], clock: Clock) -> None
    async def run(self) -> None        # one child task per target; returns on cancellation
    async def stop(self) -> None       # SIGTERM all, wait 5 s, SIGKILL
```

Per target, a task loops:

1. Render the config (with the current saved `airplay_db`), ensure the reader is open.
2. `asyncio.create_subprocess_exec(binary, "-c", conf, stdin=DEVNULL, stdout=DEVNULL, stderr=PIPE)`. Emit `process_started`.
3. Pump stderr lines into `logging.getLogger(f"stereo.shairport.{key}")` (5.6.3 logs only to stderr).
4. On exit: if not stopping, emit `process_exited` (the Controller treats it like `active_end` + `pause`), log the exit code and last stderr lines, wait backoff (1, 2, 4 … 30 s; reset after 60 s of uptime), then loop.
5. On `stop()`: set the stopping flag first, so no `process_exited` (and no stray `aend` reaching the Controller after the flag) triggers standby.

`binary` comes from config (default `/usr/local/bin/shairport-sync`); tests point it at `tests/fake_shairport.py`, which reads its config, writes scripted items to the FIFO named in it, and exits when told.

Startup order is enforced by systemd (`Requires=nqptp.service`, `After=avahi-daemon.service`). If NQPTP restarts, running instances keep stale shared memory; the research says to assume a restart is needed, so `doctor` flags NQPTP having started after any child, and the fix is `systemctl restart stereo` (documented, not automated).

## Tests

- `render`: golden files for option1 + layout A, option2 + layout B, the outdoor target, and audio path B (`asound.conf`). Includes `default_airplay_volume` from saved state and the -30.0 fallback.
- Parser: real 5.6.3-format byte streams split at every byte boundary (hypothesis), zero-length items, base64 written as one long line, unknown codes, bad `pvol` values (`"abc"`, `"-31"`, `"5"`, empty) → no event.
- Reader: FIFO survives a writer closing and reopening; events keep their order.
- Supervisor with `fake_shairport.py`: events arrive; crash → `process_exited` and restart with backoff (virtual time); `stop()` emits nothing; stderr lines land in the right logger.
