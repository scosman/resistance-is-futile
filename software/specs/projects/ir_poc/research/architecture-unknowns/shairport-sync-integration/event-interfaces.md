# Getting events from supervised instances: pipe vs hooks vs MQTT vs D-Bus

Research date 2026-11-29, shairport-sync 5.6.3 source and docs. Most of the detail here comes from reading the C source, because the docs are incomplete or stale in places. File and line references are to the 5.6.3 tag.

## Recommendation

**Use the metadata pipe (one FIFO per instance), read by `stereo` with asyncio.**

- It is local, has no broker dependency, and is the only interface that carries every event the policy needs (`abeg`/`aend`, `pbeg`/`pend`, `paus`/`pres`, `pvol`, `odsc`, `arst`).
- Ordering is preserved within one instance: one queue, one writer thread.
- Cost is one non-blocking fd per instance.

Hooks are a poor fit: a fork+exec per event, no ordering guarantee for volume, and arguments only for volume. MQTT puts the HAOS broker on the critical path. D-Bus needs a system bus, extra build flags and a binding library. MQTT remains useful as the *output* side to HA (as planned), not as the input from shairport.

## Where each event comes from (code paths)

| Event | Generated in | Notes |
|---|---|---|
| Active start | `activity_monitor.c going_active()` | Runs `run_this_before_entering_active_state` **first**, then sends `ssnc/abeg`, then sets D-Bus `Active=true`. Triggered on the inactive→active transition of the player state. |
| Active end | `activity_monitor.c going_inactive()` | Runs the hook, then `ssnc/aend`, then D-Bus `Active=false`. Fires after `active_state_timeout` seconds of continuous player-inactive state, or at once if the timeout is `0.0`. Also fires on graceful shutdown (4.3 note, [#1647](https://github.com/mikebrady/shairport-sync/issues/1647); `activity_monitor_stop()`). |
| Player inactive/active | `rtsp.c` | AirPlay 2 `SETRATEANCHORTIME` with rate 0 (**pause**) calls `activity_monitor_signify_activity(0)` and sends `ssnc/paus`. Rate 1 calls `signify(1)` and sends `ssnc/pres` (`rtsp.c ~1545-1580`). TEARDOWN/stop paths also signify 0. So **a pause starts the `active_state_timeout` countdown**, and resuming inside it cancels it. |
| Play begin/end | `player.c ~5525 / ~5570` | `pbeg` / `pend`, per play session (stream), not per track. |
| Volume | `player.c player_volume()` | Calls `command_set_volume()` (the hook), then `player_volume_without_notification()`, which sends `pvol`. Only applied when the connection is the *principal* connection (`rtsp.c ~3255`). |

**Initial-volume pitfall (code reading).** At the start of every play session, `player.c ~3826` calls `player_volume(suggested_volume(conn))`. That value is the connection's own volume if the client already sent one, otherwise `config.airplay_volume`. After a fresh process start this is `default_airplay_volume` (default **-24.0**), and it is also what gets offered to clients as `initialVolume` in GET /info (`rtsp.c ~1208`). So the first `pvol` of a session after a shairport restart may be -24.0, not the phone's real level. The phone's real value follows when it sends `SET_PARAMETER volume`. The policy's debounce and "latest wins" rule absorbs this. Never treat the first `pvol` of a session as authoritative for a big jump. Setting `default_airplay_volume` low (e.g. -30.0) makes the transient safe.

**Ordering across event types is not fixed (code reading).** For classic/realtime, `RECORD` signifies active (→ `abeg`) before `player_play()` (→ initial `pvol`, `pbeg`). For AirPlay 2 buffered (type 103), SETUP signifies *inactive* then calls `player_play()` (→ `pvol`, `pbeg`). Only the later `SETRATEANCHORTIME` brings `abeg` (`rtsp.c ~2955-2966`). So `pvol` and `pbeg` can come **before** `abeg`. The state machine must accept volume while "inactive": queue it as the latest target and apply it on active start. This already matches the functional spec ("Volume events arriving during the settle wait are queued; latest wins").

## 1. Metadata pipe (recommended)

**Build:** `--with-metadata` (implies the pipe; `configure.ac ~405-432`) or `--with-metadata-pipe`. In AirPlay 2 builds this also pulls in the metadata hub.

**Config:**
```
metadata = {
  enabled = "yes";              // default "yes" when built with metadata
  include_cover_art = "no";     // avoid PICT traffic through the pipe
  pipe_name = "/run/stereo/<target>.metadata";
  // bitrate_stats_interval = 1.0;  // enables ssnc/abrt + ssnc/arst (5.6.1+)
};
```
CLI equivalent: `--metadata-pipename=PIPE`. The sample config still lists `pipe_timeout`, but **no code reads it in 5.6.3** (`grep pipe_timeout` finds nothing outside docs).

**Wire format** (`metadata/pipe.c metadata_process()`), one item per event:
```
<item><type>73736e63</type><code>70766f6c</code><length>21</length>
<data encoding="base64">
LTE1LjAwLDAuMDAsMC4wMCwwLjAw</data></item>
```
- `type`/`code` are the four-char codes printed with `%x` (hex of the big-endian uint32, no `0x`): `ssnc`=`73736e63`, `core`=`636f7265`.
- If `length` is 0 there is no `<data>` element: `<item><type>..</type><code>..</code><length>0</length></item>\n`.
- With data, the payload is base64 written in 76-char chunks **without newlines between chunks**. The source comment says "lines" but the code writes no `\n`; it is still valid base64, since 57-byte groups are multiples of 3. Then `</data></item>\n`.
- Codes the supervisor needs (hex): `abeg` 61626567, `aend` 61656e64, `pbeg` 70626567, `pend` 70656e64, `paus` 70617573, `pres` 70726573, `prsm` 7072736d (classic resume), `pfls` 70666c73, `pvol` 70766f6c, `odsc` 6f647363, `sdsc` 73647363, `styp` 73747970, `svip` 73766970, `clip` 636c6970, `snam` 736e616d, `arst` 61727374, `abrt` 61627274.
- `pres` (AP2 resume) is sent by the code but **missing from the METADATA CODES.md table**.

**Payloads:**
- `abeg`, `aend`, `pbeg`, `pend`, `paus`, `pres`: no data.
- `pvol`: ASCII `"airplay_volume,volume,lowest_volume,highest_volume"`, each `%.2f`, in dB (`player.c player_send_volume_metadata()`).
  - `airplay_volume` runs 0.00 to -30.00, with **-144.00 = mute**. "This is linear on the volume control slider."
  - With `ignore_volume_control = "yes"` the code prints `"%.2f,0.00,0.00,0.00"`, e.g. `-15.00,0.00,0.00,0.00`. MQTT.md agrees: "If the volume setting is being ignored by Shairport Sync itself, the volume, lowest_volume and highest_volume values are zero."
  - With software or hardware volume active, fields 2-4 are the applied attenuation and the range (e.g. `-15.00,-20.00,-50.00,-6.00` for range 44 dB, max -6; illustrative). For mute, fields 2-4 are all 0.
  - Use field 1 only. Parse defensively: a missing or unparsable value is "no change", never "loud".
- `odsc`: output format string, e.g. `"44100/S16_LE/2"`, "sent once per session". `sdsc`: source format, e.g. `"ALAC/44100/S16_LE/2"`. `styp`: `"Classic"`, `"Realtime"` or `"Buffered"`. Log these to cover the spec's "received audio format (P3)" check.
- `arst` (5.6.1+, needs `bitrate_stats_interval > 0`): `"missing/too_late/retries"` cumulative totals, "about once per elapsed second during playback". A steadily rising `too_late` while active is the signature of the silent-stream bug [#2345](https://github.com/mikebrady/shairport-sync/issues/2345). This gives `stereo doctor` and the supervisor an objective "playing but silent" detector.

**Pipe semantics and reliability (code reading, `metadata/pipe.c`, `metadata/core.c`, `common.c try_to_open_pipe_for_writing`):**
- At start shairport does `mkfifo(path, 0666)`, accepting EEXIST, so `stereo` can pre-create the FIFO. It opens `O_WRONLY|O_NONBLOCK`, then clears `O_NONBLOCK`. **If no reader is attached (ENXIO), the item is silently dropped** and the open is retried on the next item.
- Writes are blocking `write()`s from a dedicated "metadata pipe" thread. A slow reader blocks only that thread. The producers enqueue into a 500-item `pc_queue`, and **`pc_queue_add_item` never waits for space: a full queue drops the item** (the wait loop is commented out). So a stalled reader loses events (including `aend`/`pvol`) but does not stall audio. `SIGPIPE` is ignored (`shairport.c ~3098`).
- If the reader closes and reopens, Linux FIFO semantics let the existing writer fd reconnect (inference). Items written while no reader was attached are lost. Treat the stream as lossy across reader restarts. In ir_poc the reader is the parent, so the two restart together.
- **Recommended Python pattern:** `os.mkfifo()` (if absent), then `fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)` *before* spawning the child. O_RDWR on a FIFO is Linux-specific but keeps a writer reference, so the reader never sees EOF between child restarts. Then `loop.add_reader(fd, ...)`, accumulate bytes, and split on `</item>\n`. Parse with a small regex rather than an XML parser: the stream is a sequence of fragments, not one document.
- **Latency:** in-process queue → thread → FIFO write, i.e. microseconds to low milliseconds (inference; no published measurement). The real latency is network plus iOS sending `SET_PARAMETER`. I found no measurement of how often iOS sends volume during a slider drag.

## 2. Hooks (`run_this_*`)

- `sessioncontrol.run_this_before_entering_active_state`, `run_this_after_exiting_active_state`, `run_this_before_play_begins`, `run_this_after_play_ends`. Legacy CLI `-B`/`-E` are the play hooks. These are called with **no extra arguments** (`command_execute(cmd, "", block)`).
- `general.run_this_when_volume_is_set = "/path/prog";`: `command_set_volume()` does `snprintf("%s %f", cmd, volume)`, then `poptParseArgvString`, `fork()`, `execv()`.
  - The appended value has **6 decimals**, e.g. `/path/prog -24.600000`, or `-144.000000` for mute.
  - The code adds the space itself, so the Events.md advice to "add a space character to the end of the name" is stale (harmless: popt collapses whitespace). Events.md also uses the wrong name `run_this_when_volume_changes` in one place; the real key is `run_this_when_volume_is_set`.
  - The value is the raw AirPlay volume, the same number as `pvol` field 1.
- `wait_for_completion = "no"` (default): each event is a **detached child**, so successive volume hooks can run concurrently and **reach the receiver out of order**. `"yes"` serialises them, but blocks the RTSP thread on your script, which delays audio-path handling. The active-end hook after a timeout never waits ("don't wait for completion -- it makes no sense", `activity_monitor.c`).
- Each hook needs the full path, a shebang, and a minimal environment.
- To feed a supervisor, the hook would itself have to IPC into `stereo` (socket or FIFO). That is strictly worse than the pipe.
- Cost is one fork+exec per volume step; a slider drag can produce bursts (rate unknown).

## 3. MQTT (`--with-mqtt-client`, needs `libmosquitto-dev`)

Topics are under `mqtt.topic` (default: the service name). Parsed topics (`mqtt.c ~380-460`):
- `active` = `"1"`/`"0"`, plus `active_start` / `active_end`, published on `abeg`/`aend`. The payload is empty, replaced by `empty_payload_substitute` (default `"--"`).
- `playing` = `"1"`/`"0"`, plus `play_start` / `play_end` / `play_flush` / `play_resume`.
- `volume` = the same `pvol` string (`"-15.00,0.00,0.00,0.00"` with ignore).
- Also `client_ip`, `client_name`, `client_model`, `server_ip`, `service_name`, `stream_type`, `output_format`.
- **`paus`/`pres` are not mapped to MQTT** (no case in `mqtt.c`). An AP2 pause is only visible as the eventual `active_end`.

Reliability notes:
- QoS **0** on every publish (`mosquitto_publish(..., 0, retain)`). `publish_retain` is optional (5.0+). **No Last-Will/availability** is set (no `mosquitto_will_set` in the source), so a dead instance is invisible.
- Broker outage means lost events (shairport uses `mosquitto_loop_start()`, whose thread normally reconnects. A publish while disconnected returns `MOSQ_ERR_NO_CONN`, logged only at debug level 1 ("Publish failed: not connected to broker"), and **the message is discarded** (`mqtt.c mqtt_publish()`). If the *initial* connect fails, only an `inform` line is logged ("Could not establish a mqtt connection"). Whether libmosquitto's loop then keeps retrying I did not verify). The ir_poc broker is the Mosquitto app *inside HAOS*, so an HA restart would drop `aend`/volume events. That defeats "restarts of MQTT/HA never cause a volume jump" unless `stereo` re-reads retained state, and retained *events* must not be replayed (functional spec).
- Known bugs: 5.6 stopped now-playing metadata over MQTT, fixed in 5.6.1 ([#2314](https://github.com/mikebrady/shairport-sync/issues/2314)). Sender identity topics can describe a previous device ([#2333](https://github.com/mikebrady/shairport-sync/issues/2333), marked fixed in dev).
- `enable_autodiscovery` creates HA entities directly. That is useful for the outdoor-plug-only case, but ir_poc wants `stereo` to own HA entities.

## 4. D-Bus native / MPRIS (`--with-dbus-interface`, `--with-mpris-interface`)

- Native interface `org.gnome.ShairportSync` on the **system** bus by default. Properties `Active` (b) and `Volume`: "a value between -30.0 and 0.0 ... It can also return -144.0 to indicate mute" ([documents/D-Bus.md](https://github.com/mikebrady/shairport-sync/blob/5.6.3/documents/D-Bus.md)). Changes arrive as `PropertiesChanged` signals.
- Multi-instance needs `dbus_nametag` per instance (5.6.3) → `org.gnome.ShairportSync.<Tag>`. Before 5.6.3 only the first instance got a name ([#2322](https://github.com/mikebrady/shairport-sync/issues/2322)).
- 5.6.3 fixed "when the volume changes, send the new level rather than the previous (stale) value" (release notes). So D-Bus volume was wrong before 5.6.3.
- Requires the system dbus-daemon in the container, the installed policy files, and a Python binding (dbus-next / jeepney). It is well typed, but has more moving parts than a FIFO and no benefit for one-way events.
- Remote volume *writes* back to the phone don't work on current AirPlay 2 ([#2167](https://github.com/mikebrady/shairport-sync/issues/2167)), so the D-Bus write side buys nothing here.

## Summary table

| | Pipe | Hooks | MQTT | D-Bus |
|---|---|---|---|---|
| Active start/end | `abeg`/`aend` | yes (no args) | `active` 1/0 | `Active` prop |
| Pause/resume (AP2) | `paus`/`pres` | no | no | indirect |
| Volume format | `"-15.00,0.00,0.00,0.00"` | argv `-15.000000` | same string as pipe | double -15.0 |
| Ordering | FIFO per instance | not guaranteed (concurrent forks) | per topic, QoS 0 | signal order |
| Loss modes | no reader attached; 500-item queue full | fork failure | broker down; QoS 0 | bus down |
| Extra deps | none | none | broker (HAOS) | system bus + lib |
| Build flag | `--with-metadata` | none | `--with-mqtt-client` | `--with-dbus-interface` |
