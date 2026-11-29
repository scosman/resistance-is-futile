---
status: complete
---

# Phase 5: Receivers

## Overview

Builds `stereo.receivers`: per-target shairport-sync config rendering (plus the audio path B `asound.conf`), the metadata FIFO reader and item parser that turn shairport's pipe into `ReceiverEvent`s, and the `ReceiverSupervisor` that spawns, restarts and stops one shairport-sync child per target. Tested without shairport: golden config files, byte-stream parser tests (hypothesis for read boundaries), real FIFOs, and a scripted `tests/fake_shairport.py` child for the supervisor. App wiring (supervisor → Controller queue) is Phase 6; the supervisor takes `emit` and `get_airplay_db` callables (`controller.post`, `controller.airplay_db`).

## Steps

1. **`src/stereo/control/curve.py`**: move `valid_airplay_db(db) -> bool` here from `controller.py` (finite, and -144 or within [-30, 0]), so the metadata parser and the Controller share one rule. Controller imports it.

2. **`src/stereo/receivers/shairport_conf.py`**:
   ```python
   AUDIO_PATH_B_SLAVES = ("hw:CARD=HD,DEV=1", "hw:CARD=HD,DEV=0")   # optical → main, analog → Zone 2
   FALLBACK_AIRPLAY_DB = -30.0
   def conf_path(run_dir: Path, key: str) -> Path              # <run_dir>/<key>.conf
   def pipe_path(run_dir: Path, key: str) -> Path              # <run_dir>/<key>.metadata
   def asound_path(run_dir: Path) -> Path                      # <run_dir>/asound.conf
   def uses_audio_path_b(target: TargetConfig) -> bool        # output == "stereo_both"
   def render(target, net, run_dir, airplay_db, *, dev=False) -> str
   def render_asound() -> str
   def alsa_config_path(run_dir: Path) -> str                  # "/usr/share/alsa/alsa.conf:<asound>"
   ```
   `render` emits the libconfig text from receivers.md: `general` (name, `service_type = "airplay2"`, address from `net.address` (ports) or `target.address` + `interface` (nics), port, `airplay_device_id = <id>L`, `default_airplay_volume`, then per kind `ignore_volume_control = "yes"` or `"no"` + `volume_max_db = <int>.0` + `volume_range_db`), `sessioncontrol` (`active_state_timeout = 20.0`, `wait_for_completion = "no"`), `alsa` (`output_device`, `output_rate = 48000`, `disable_standby_mode = "auto"`), `metadata` (enabled, no cover art, `pipe_name`, `bitrate_stats_interval = 1.0`), `diagnostics` (`log_verbosity` 0, 1 with `dev`). `default_airplay_volume` is the saved `airplay_db` formatted `%.2f` when it is within [-30, 0], else -30.00: shairport-sync ignores an out-of-range value (mute -144 included) and falls back to its own -24 dB default, which is louder. Strings are libconfig-escaped (`\\`, `"`).
   `render_asound` returns the `pcm.stereo_both` plug/multi definition from receivers.md.

3. **`src/stereo/receivers/metadata.py`**:
   ```python
   @dataclass(frozen=True)
   class Item: type: str; code: str; data: bytes
   def parse_item(fragment: bytes) -> Item | None             # regex; None if malformed
   class MetadataParser:
       def __init__(self, target: str, clock: Clock) -> None
       def feed(self, chunk: bytes) -> list[ReceiverEvent]
   class MetadataReader:
       def __init__(self, target: str, path: Path, emit: Callable[[ReceiverEvent], None],
                    clock: Clock) -> None
       def open(self) -> None     # mkfifo if absent (replace a non-FIFO); O_RDWR|O_NONBLOCK; add_reader
       def close(self) -> None
   ```
   Parser: buffer, split on `</item>\n`, regex `<item><type>(hex)</type><code>(hex)</code><length>(\d+)</length>` + optional `<data encoding="base64">…</data>` (whitespace tolerated around the data, base64 validated, decoded length must equal `<length>`). Buffer capped at 64 KiB: on overflow drop up to the next `<item>` (or everything). `ssnc` mapping per receivers.md: `abeg`/`aend`/`paus`/`pres`/`prsm` → events; `pvol` → `volume` with field 1 if `valid_airplay_db`, else DEBUG + dropped; `odsc`/`sdsc`/`styp` → INFO log; `arst` → DEBUG log, and a `too_late` count that keeps rising for 10 s while active (between `abeg` and `aend`) logs one WARNING "playing but silent" until it stops rising. `core` and unknown codes ignored. The `clock` argument is an addition to the spec's signature, for the 10 s detector in virtual time.
   Reader: reads until `EAGAIN` on each readable callback and emits parsed events in order.

4. **`src/stereo/receivers/supervisor.py`**:
   ```python
   class ReceiverSupervisor:
       def __init__(self, targets, net, run_dir, binary, emit, get_airplay_db, clock, *,
                    dev: bool = False, stop_timeout_s: float = 5.0) -> None
       async def run(self) -> None      # TaskGroup, one loop per target; returns once stopped
       async def stop(self) -> None     # stopping flag, SIGTERM all, wait 5 s, SIGKILL
   ```
   Per target: open the reader once (kept across restarts), then loop: write `<key>.conf` (and `asound.conf` for audio path B) atomically with the current `get_airplay_db(key)`; spawn `binary -c <conf>` (stdin/stdout DEVNULL, stderr PIPE; env adds `ALSA_CONFIG_PATH` for audio path B); emit `process_started`; pump stderr lines to `stereo.shairport.<key>` (INFO), keeping the last 5; on exit, unless stopping, emit `process_exited`, log a WARNING with the exit code and tail, sleep the backoff (1, 2, 4 … 30 s; reset to 1 after 60 s uptime; a stop wakes it). A spawn error (binary missing) is logged and retried with the same backoff, with no events. Every emit (reader included) is suppressed once the stopping flag is set. On cancellation the child is killed and reaped; the reader closes either way.

5. **`tests/fake_shairport.py`**: stand-in for `shairport-sync -c <conf>`. Reads `pipe_name` from the conf, opens the FIFO for writing, and runs a script from `<conf dir>/<key>.script`: sections separated by `---`, section N for the Nth spawn (the last repeats; the count is kept in `<key>.runs`). Commands: `item <code> [text]` (an `ssnc` item in the 5.6.3 wire format), `stderr <text>`, `env <NAME>` (prints `NAME=value` to stderr), `wait <file>` (until the file exists), `hold` (until signalled), `exit <code>`. Defaults to `hold`.

## Tests

- `tests/receivers/test_shairport_conf.py`: golden files for Option 1 `stereo` (layout A, saved -12.5 dB), Option 2 `front_room` (layout B: address + interface, no saved volume → -30.00), the outdoor target (software volume), audio path B (`stereo_both` conf and `asound.conf`); `dev` raises `log_verbosity`; mute/out-of-range saved volume → -30.00; names with quotes escaped; path helpers. `UPDATE_GOLDEN=1` rewrites the files.
- `tests/receivers/test_metadata.py`: every mapped code → its event; `pvol` field 1 (ignore-volume and software-volume formats, -144 mute); bad `pvol` (`abc`, `-31`, `5`, `nan`, empty, zero-length item) → no event; malformed base64, length mismatch, garbage fragments → skipped, later items still parsed; `core` and unknown codes ignored; base64 longer than 76 chars on one line; the research's verbatim `pvol` example; hypothesis: a realistic stream split at arbitrary boundaries gives the same events as one chunk; overflow drops to the next `<item>`; odsc/sdsc/styp logged at INFO; `arst` silent detector warns once after 10 s of rising `too_late` while active, not when inactive or when it stops rising.
- `tests/receivers/test_metadata_reader.py`: real FIFO: events arrive in order; a writer closing and a new one opening keeps the reader working (no EOF); `open` creates the FIFO and replaces a stale regular file; `close` removes the reader and closes the fd.
- `tests/receivers/test_supervisor.py` (real child processes, virtual-time backoff): `process_started`, then scripted items become events; the rendered conf is written with the saved `airplay_db` and re-rendered on restart with the latest value; crash → `process_exited`, restart only after 1 s then 2 s (virtual), backoff reset after 60 s uptime; stderr lines land in `stereo.shairport.<key>`; exit log carries the code and tail; `stop()` emits no `process_exited` and no metadata events after the flag, SIGKILLs a child ignoring SIGTERM after the timeout, and `run()` returns; a stop during backoff returns at once; missing binary → logged and retried, no events; audio path B child gets `ALSA_CONFIG_PATH` and `asound.conf` is written; two targets run side by side; cancelling `run()` kills the children.
