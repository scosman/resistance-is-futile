---
status: complete
---

# Architecture: All speakers on the Denon

Read [`functional_spec.md`](functional_spec.md) first (its decisions log D1–D18 is binding). Paths are relative to `stereo_v2/software/`. Protocol facts: [`../../research/all-speakers-on-denon/serial-control-of-modes/commands-and-responses.md`](../../research/all-speakers-on-denon/serial-control-of-modes/commands-and-responses.md) (checked against the Denon v5.4.0 PDF, AVR-2308CI, the same document `serial/protocol.py` uses). Single document: no component designs.

## Overview

Two new things, both on the existing seams:

1. **A surround mode per zone desire.** `ZoneDesired` gets an optional `surround`; `ZoneState` gets the reported `surround`. The Controller fills it for main (Kitchen switch on/off, or the park mode when main is desired off). `SerialAmp` sends `MS…` edge-triggered, like input and level, with a read (`MS?`) after every input change and power-on. Fix also applies the per-mode amp settings (`CV…`, `PSROOM EQ:…`).
2. **Outdoor = a normal Denon target on Zone 2.** No new control code: the per-zone target layout (the old "Option 2" shape) already works. Only config: "Outdoor Speakers" with `zones = ["zone2"]` on the X-Fi analog out.

What does not change: the IR driver and `ButtonAmp` (never see a `surround`: config refuses `[amp.surround]` with IR), shairport-sync rendering (`output_rate = 48000` suits both X-Fi outputs), the store format (the mode isn't saved; it's read from the amp), and the Kitchen Speakers HA entity.

## Data model (`amp/model.py`)

```python
@dataclass(frozen=True)
class ZoneState:
    on: bool | None
    input: str | None
    level: LevelRange
    surround: str | None = None
    """The amp's reported surround mode, main only (e.g. "5CH STEREO"); None = unknown / not read."""

@dataclass(frozen=True)
class ZoneDesired:
    on: bool
    input: str
    level: Level
    surround: str | None = None
    """The mode to send (a protocol MS name, e.g. "7CH STEREO"); None = no mode control."""
```

Defaults keep every existing constructor call working. `store.py` is unchanged (it rebuilds `ZoneState` with three fields; `surround` defaults to None, which is right: unknown until read).

## Protocol (`serial/protocol.py`)

New constants and messages:

```python
SETTABLE_MODES = frozenset({"DIRECT", "PURE DIRECT", "STEREO", "STANDARD", "DOLBY DIGITAL",
    "DTS SURROUND", "7CH STEREO", "ROCK ARENA", "JAZZ CLUB", "MONO MOVIE", "MATRIX",
    "VIDEO GAME", "VIRTUAL"})            # the MS command table (v5.4.0 p.7-8)
_REPORTED_AS = {"7CH STEREO": frozenset({"7CH STEREO", "5CH STEREO"})}
CHANNELS = ("FL", "FR", "C", "SW", "SL", "SR", "SBL", "SBR")
ROOM_EQ = ("AUDYSSEY", "BYP.LR", "FLAT", "MANUAL", "OFF")
CHANNEL_RANGE: tuple[Level, Level] = (-24, 24)   # -12..+12 dB in half-dB

def mode_reported(want: str, reported: str | None) -> bool:
    """True if the amp reporting `reported` is in mode `want` (7CH STEREO runs as 5CH STEREO
    with the SB amps on Zone 2)."""

@dataclass(frozen=True)
class SurroundMode:
    name: str            # text after "MS", e.g. "5CH STEREO"

@dataclass(frozen=True)
class ChannelLevel:
    channel: str         # one of CHANNELS (also "SB", 1-speaker SB)
    level: Level | None  # half-dB from 0 dB; None = SW "00" (off)

@dataclass(frozen=True)
class RoomEq:
    value: str           # text after "PSROOM EQ:", e.g. "OFF"

type Message = Power | ZonePower | Volume | Input | Mute | SurroundMode | ChannelLevel | RoomEq | Unknown
type Query = Literal["PW", "ZM", "MV", "SI", "Z2", "MU", "MS", "CV"]
```

Encoding:

- `encode_mode(name)` → `f"MS{name}"`; ValueError if not in `SETTABLE_MODES`.
- `encode_channel_level(channel, level)` → `f"CV{channel} {nn:02d}"` + `"5"` for a half step, where `nn = 50 + level // 2` (`-12 dB` → `CVSL 38`, `-5.5 dB` → `CVSL 445`); ValueError outside `CHANNEL_RANGE` or an unknown channel. **Note the space** between channel and value (document: `CVFL 50<CR>`).
- `encode_room_eq(value)` → `f"PSROOM EQ:{value}"`; `ROOM_EQ_QUERY = "PSROOM EQ: ?"` (document spelling, with the space).
- `encode_query("MS")` → `MS?`; `encode_query("CV")` → `CV?`.

Parsing (added before the final `Unknown`):

- `MS…`: `MSQUICK…` → Unknown; else `SurroundMode(line[2:])`.
- `CV(SBL|SBR|SB|FL|FR|SL|SR|SW|C) (\d\d)(5?)` (longest names first) → `ChannelLevel`; `SW 00` → level None; anything else starting `CV` (e.g. `CVEND`) → Unknown.
- `PSROOM EQ:(.+)` → `RoomEq` (strip).
- `Z2CV…` stays Unknown (existing).

Golden tests for each line form, including the half step, `CVSW 00`, `MS5CH STEREO`, `MSQUICK0`, `CVEND`.

## Config (`config.py`)

```python
class SurroundModeConfig(_Model):
    levels_db: dict[str, float] = {}        # channel -> dB; checked: CHANNELS, range, 0.5 dB steps
    room_eq: Literal["AUDYSSEY", "BYP.LR", "FLAT", "MANUAL", "OFF"] | None = None

class SurroundConfig(_Model):
    kitchen_on: str                         # in SETTABLE_MODES
    kitchen_off: str                        # in SETTABLE_MODES, != kitchen_on
    modes: dict[str, SurroundModeConfig] = {}   # keys must be kitchen_on or kitchen_off

class AmpConfig(_Model):
    ...
    surround: SurroundConfig | None = None  # requires driver = "serial"

class SerialConfig(_Model):
    ...
    mode_timeout_s: Annotated[float, Field(gt=0)] = 3.0
    """Wait for the new mode's MS line after an MS set (the DSP reconfigures; tuned live)."""
    cv_collect_ms: Annotated[int, Field(gt=0)] = 300
    """Window for the multi-line CV? reply."""
```

`Config._check_targets` adds, when `amp.surround` is set: no target drives both zones; `record_player.zones` has no `zone2`. Error messages name the key, like the existing rules.

`config/all_denon.toml` (new):

```toml
# All speakers on the Denon: "Stereo" drives main (JBLs on Front B, kitchen on Surround L/R through
# the surround mode), "Outdoor Speakers" drives Zone 2 (the SB amps, Amp Assign = ZONE2).
include = "common.toml"

[amp.zones.zone2]
cap_db = -12.0                 # outdoor speakers; tuned live (was -19 for the kitchen)

[amp.surround]
kitchen_on = "7CH STEREO"      # reported as "5CH STEREO" (SB amps on Zone 2)
kitchen_off = "STEREO"

[amp.surround.modes."7CH STEREO"]
levels_db = { FL = 0.0, FR = 0.0, SL = -6.0, SR = -6.0 }   # kitchen trim; tuned live
room_eq = "OFF"                # Audyssey was calibrated for the JBLs' room

[amp.surround.modes.STEREO]
levels_db = { FL = 0.0, FR = 0.0 }

[record_player]
zones = ["main"]

[[targets]]
key = "stereo"
name = "Stereo"
kind = "denon"
zones = ["main"]
port = 7000
device_id = "0x02A1B2C3D4E0"
output = "hw:CARD=HD,DEV=1"    # X-Fi optical -> Denon DVD

[[targets]]
key = "outdoor"
name = "Outdoor Speakers"
kind = "denon"
zones = ["zone2"]
port = 7002
device_id = "0x02A1B2C3D4E2"
output = "hw:CARD=HD,DEV=0"    # X-Fi analog -> Denon CD -> Zone 2
```

Main's `airplay_input = "dvd"` comes from `common.toml`; check it is not overridden. Delete `config/option2.toml`; tests that use it (`tests/conftest.py` `option2_data`, `tests/test_config.py`) move to `all_denon.toml` where they test the per-zone layout, or to inline data. `option1.toml` and `live.toml` stay (rollback, D16).

## Controller (`control/controller.py`)

The Kitchen switch has two mechanisms, chosen by config once in `__init__`:

```python
self._surround = cfg.amp.surround
self._kitchen_zone = ZoneId.MAIN if self._surround else ZoneId.ZONE2
```

Replace the module constant `KITCHEN` uses with `self._kitchen_zone` where they mean "the zone whose session resets the switch" (`_track_session`: `cfg.zone_owner(self._kitchen_zone)`; `_kitchen_off`'s `session_end` arming), and keep the Zone 2 gating only for the Zone 2 mechanism:

- `_start_playing`, `_record_start`: skip a zone only if `not self._surround and zone == ZONE2 and not self._kitchen_on` (today's rule).
- `_kitchen_start` / `_kitchen_off`, surround mechanism: set `self._kitchen_on`; if main has an owner, `self._held.discard(ZoneId.MAIN)` (so the next `_sync` pushes the new mode even after a restart); `_kitchen_off` arms `session_end` if the main target isn't playing (as today). Zone 2 is never touched.
- `_desired(zone)`: after the existing logic, for `zone == MAIN` and `self._surround`:
  - owned (AirPlay or record player): `surround = kitchen_on if self._kitchen_on else kitchen_off`
  - not owned (desired off): `surround = kitchen_on` (the park mode, D9)
  - Zone 2 and the Zone 2 mechanism: `surround = None`.
- Update the module docstring (the Kitchen switch paragraph) for both mechanisms.

Nothing else in the Controller changes for outdoor playback: the "Outdoor Speakers" target drives Zone 2 through the existing per-target code (`_start_playing`, `_follow_volume` → Zone 2 curve, `_arm_standby`, `_release`, the nightly blocker counts it as a Denon target).

**Outdoor volume slider** (D13 as amended): the existing `HaCommand("zone2_volume", pct=…)` (today logged as "not implemented") mirrors the `"volume"` branch on Zone 2:

```python
case "zone2_volume":
    if not self._cfg.zone2_volume_slider:   # option1: Zone 2 follows main at the offset
        log.info("Zone 2 volume slider needs Zone 2's own target; ignored"); return
    self._last_level[ZoneId.ZONE2] = self._curves[ZoneId.ZONE2].from_pct(cmd.pct)
    if self._owner[ZoneId.ZONE2] is not None:
        self._held.discard(ZoneId.ZONE2)
```

`ControllerStatus` gets `zone2_volume_pct` (Zone 2's `last_level` through the Zone 2 curve, like `volume_pct`). `Config.zone2_volume_slider` (property): Zone 2's target drives Zone 2 only (true for `all_denon.toml`; false for `option1.toml`, where "Stereo" drives both zones).

## SerialAmp (`serial/amp.py`)

### State

- `_ZoneWant.surround: _Field[str]`, plus `surround_stale: bool` ("read `MS?` before deciding").
- `_record`: `w.surround.want = d.surround`; the power-on reset (`w.on.done = w.input.done = w.level.done = None`) also resets `w.surround.done` and sets `w.surround_stale = True`. (Main can come on with the chassis already on for Zone 2: `ZMON` alone, no `_read_all`, so the reported mode may be old.)
- `_apply`: `SurroundMode(name)` → `_update_zone(MAIN, surround=name)` but **return None** (a mode change at the amp is not adopted and must not call `on_external`, D8). `ChannelLevel`, `RoomEq` → no state, return None (they still reach a waiting `_command`).
- `_read_all`: `_MAIN_READ` gets `("MS", SurroundMode)` after `SI?`. `_standby_unknown` / `_unknown_zone` set `surround=None`.
- `describe()` adds the mode for main: `main=on,dvd,-40.0dB,5CH STEREO`.

### Zone order

`_pass` steps zones that are wanted on before zones going off (`_zone_order`). On the real AVR-888, switching off the last zone that is on puts the chassis in standby by itself (`PWSTANDBY`). Without this order, a wake for Zone 2 alone (outdoor from standby, main was the last zone on) would turn main off before Zone 2 goes on, triggering auto-standby and looping on `PWON`.

### The mode step

In `_zone_step(MAIN)`, desired on, after the level:

```python
if w.surround.pending:
    if w.surround_stale:
        w.surround_stale = False
        await self._query_surround()           # MS?; updates z.surround
        return True
    if not protocol.mode_reported(w.surround.want, z.surround):
        return await self._set_surround(w.surround.want)
    w.surround.done = w.surround.want
```

Desired off, while `z.on is True`: after the resume level and **before** the zone power-off, the same block (the park mode, D9). If the zone is already off, mark it done (nothing is sent to a zone that is off).

`_set_input` (main, after the set is confirmed or given up): `w.surround.done = None; w.surround_stale = True` — the input recalls its own mode (rule D); without a mode change there is no event (rule E), so read it. One extra `MS?` after a full power-on read is accepted (simple beats clever here).

### Sending a mode

Generalize `_set` to take the matcher and the "already true" check instead of deriving them from `kind`:

```python
async def _set[T](self, zone, f: _Field[T], value: T, cmd: str,
                  matches: Callable[[Message], bool], reports: Callable[[], bool],
                  query: Callable[[], Awaitable[bool]], *, timeout_s: float | None = None) -> None
```

Existing callers pass `_of(kind, zone)`, `lambda: self._reports(zone, kind, value)`, `lambda: self._query(zone, kind)`. `_set_surround(mode)` passes:

- `matches = lambda m: isinstance(m, SurroundMode) and protocol.mode_reported(mode, m.name)` — the amp first repeats the **old** mode (rule G); only the new one confirms.
- `timeout_s = self._s.mode_timeout_s`.
- `query = MS?`, `reports = mode_reported(mode, z.surround)`.

Retries, the "set not confirmed" warning and the absent handling are the existing `_set` loop.

The `CV…` burst after a mode change (rules B, C) parses as `ChannelLevel` lines with no waiter: `_apply` ignores them (DEBUG log only).

### Fix: the amp settings

`_FixRun` gets `settings: bool = False` (done). In `_pass`, after the zone steps and before standby:

```python
for run in self._fixes:
    if run.read and not run.settings:
        await self._apply_settings(run); return None
```

`_apply_settings(run)` (sets `run.settings = True` at the end, whatever happens):

1. If `self._amp_cfg.surround` is None, or main is not on, or main isn't desired on: log INFO "amp settings need main on" (only in the main-off case) and return.
2. `order = [other, want]`, `want = w.surround.want`, `other` = the other of `kitchen_on`/`kitchen_off`.
3. For each mode `m` in order: if `not mode_reported(m, z.surround)`: send `MS{m}` (scratch `_Field`, same matcher and timeout). Then, if `modes[m]` has levels: `CV?` with `collect=True` over `cv_collect_ms`; for each configured channel whose reported level differs (or wasn't reported): send `encode_channel_level`, wait for its `ChannelLevel` echo (`reply_timeout_s`); no echo → one `CV?` re-check, then a WARNING with the channel. If `room_eq` is set: `PSROOM EQ: ?`; if the reply differs, send `PSROOM EQ:{v}` and wait for its `RoomEq` echo (warning if none).
4. After the loop the amp is in `want`; set `w.surround.done = want` if `mode_reported(want, z.surround)`, else `None` (the normal step retries).

`_fix_open(zone)` also counts `w.surround.pending` for main. A Fix is done once read, settings applied and no field pending (existing `_finish_jobs`).

Commands are paced like every other (`min_gap_ms`), none inside the settle.

## FakeDenon (`serial/fake.py`)

Model the mode rules so the driver is tested against them:

- `FakeZone` (main) gets `modes: dict[str, str]` (input code → mode, default `"STEREO"`), `sb_zone2: bool = True` (on the fake: reports `7CH STEREO` as `5CH STEREO`), `levels: dict[str, dict[str, Level]]` (reported mode → channel → level, default 0) and `room_eq: dict[str, str]` (default `"AUDYSSEY"`).
- `MS?` → `MS<reported>`. `MS<mode>` (settable): mode changes → lines `MS<old>`, `MS<new>`, then the CV burst (rule G, B); same mode → only `MS<mode>` (rule F); not settable → ignored.
- Input set (`SI…`) on main: echo, then if the new input's mode differs from the current one, `MS<new>` + CV burst (rule D), else nothing (rule E).
- CV burst / `CV?`: `CVFL`, `CVFR`, `CVC`, `CVSW`, `CVSL`, `CVSR` for the current mode (no SB with `sb_zone2`), `50` for channels the mode doesn't use (rule C).
- `CV<ch> <nn>`: store for the current mode, echo `CV<ch> <nn>`; a set to the current value is not echoed (as `MV`).
- `PSROOM EQ: ?` → `PSROOM EQ:<v>`; `PSROOM EQ:<v>` → store, echo.
- Sets during the settle are ignored (existing rule).
- `remote_mode(name)`: a change at the amp (emits `MS<old>`, `MS<new>`, burst).
- `auto_standby: bool = True`: a zone-off command (`ZMOFF`/`Z2OFF`, and `remote_power(zone, False)`) that leaves no zone on puts the chassis in standby and emits `PWSTANDBY` after the zone line (the real AVR-888's behaviour). `False` disables it for tests that send their own `PWSTANDBY`.
- `describe_fake` (tools) prints main's mode.

## HA bridge (`ha/bridge.py`)

- New sensor: `("sensor", "main_surround", {"name": "Main surround mode", "state_topic": "stereo/main/surround"})`.
- `state_payloads`: `stereo/main/surround` = `status.amp.zones[MAIN].surround or UNKNOWN`.
- New slider, only when `cfg.zone2_volume_slider`: `("number", "outdoor_volume", {"name": "Outdoor volume", "command_topic": "stereo/cmd/outdoor_volume", "state_topic": "stereo/zone2/pct", …})` with the indoor "Volume" number's other fields (0–100, step 1, slider, `%`). `state_payloads`: `stereo/zone2/pct` = `f"{status.zone2_volume_pct:.1f}"`. `start()` subscribes to the command topic and `parse_command` maps it to `HaCommand("zone2_volume", pct=…)` with the same checks as the indoor slider (0..100, finite).
- Regenerate `tests/ha/golden/discovery_option1.json` (new sensor only); add a golden for `all_denon.toml` (new sensor and the outdoor slider).

## Tools (`serial/tools.py`)

- `describe_message`: `SurroundMode` → `mode 5CH STEREO`; `ChannelLevel` → `channel SL -6.0 dB` (`off` for None); `RoomEq` → `room eq OFF`.
- `describe_zone`: the mode when known.
- `check_command` is unchanged: `MS…`, `CV…`, `PSROOM EQ…` already pass (only `MV`/`Z2` digit sets are checked). The live tuning (D6) uses `stereo serial send`.

## Docs

- `README.md`: the config list (`all_denon.toml`; `option2.toml` gone), audio paths (optical → DVD for main, analog → CD for Zone 2), the Kitchen switch mechanism, the amp settings and Fix, the tuning procedure (D6).
- `../README.md` ("Current direction": no outdoor amp).
- `BACKLOG.md`: the "All speakers on the Denon" item points to this project.
- `AGENTS.md`'s config row changes in the deployment phase (when `all_denon.toml` is live).
- Check [`live_runbook.md`](live_runbook.md) against the built code and tools (commands, log lines, entity names) and fix it.

## Error handling

Unchanged strategy: a set without confirmation is queried and retried (`retries`), then logged as a WARNING and treated as done; the amp not answering → "absent" handling; a bug → fail-stop. New log lines (INFO): `sending MS7CH STEREO` style is the existing DEBUG `tx`; add an INFO `"surround mode" {zone, mode, reason: switch|input|power-on|park|fix}` when a mode set is sent, and INFO `"amp settings" {mode, sent: [...]}` per mode in Fix. These are what the live test reads in the journal.

## Testing

Commands: `../AGENTS.md` ("Develop and test on the Mac").

| Area | Tests |
|---|---|
| `tests/serial/test_protocol.py` | Golden parse/encode for MS, CV (half step, `SW 00`, `CVEND`), `PSROOM EQ`, `MSQUICK0`; `mode_reported`; range errors. |
| `tests/serial/test_fake_denon.py` | Rules D, E, F, G; per-input mode memory; per-mode CV; no echo for a same-value CV; `sb_zone2` reporting. |
| `tests/serial/test_amp.py` | Mode sent after on/input/level; `MS?` after an input change (both rule D and rule E cases: no needless `MS` send); old-mode line first does not confirm; mode timeout → query → retry → warning; park mode before `ZMOFF` and only if it differs; zone already off → nothing; external mode change not undone and no `on_external`; Kitchen toggle while on sends one `MS`; CV burst ignored; Fix applies both modes' settings in order (other, then desired), skips equal values, ends in the desired mode, skips with main off (INFO); Fix done only after settings. |
| `tests/serial/test_amp_properties.py` | Extend the random-edge property: when idle and main on and desired on with a `surround`, the fake's mode `mode_reported` the desired one. |
| `tests/control/test_controller.py` | New section with `all_denon.toml`: the desired `surround` for main (owned on/off, record player, released → park); Kitchen toggles never touch Zone 2; session reset rules with main as the kitchen zone; toggle while held unholds main; outdoor target: start → Zone 2 on CD at the curve level (cap -12), volume follows, pause → standby after the delay, independent of main and the record player; record player main only. Outdoor slider: moves Zone 2 while outdoor plays (main untouched), the next outdoor AirPlay volume takes over, idle sends nothing, `zone2_volume_pct` follows; ignored on `option1.toml`. Existing Zone 2 mechanism tests stay green on `option1.toml`. |
| `tests/serial/test_controller_serial.py` | End-to-end Controller + SerialAmp + FakeDenon on `all_denon.toml`: AirPlay start → `SIDVD`, mode 5CH; Kitchen off/on; record player → Phono with the mode re-checked; release → park `MS7CH STEREO` then `ZMOFF`; outdoor alone → `PWON`, `Z2ON`, `Z2CD`, level, later `Z2OFF` + `PWSTANDBY`. |
| `tests/test_config.py` | `all_denon.toml` loads; every new rule (surround with IR, bad mode names, same on/off, bad mode keys, bad channel, off-step / out-of-range dB, bad Room EQ, a target driving both zones, record player on zone2). `option2.toml` tests moved. |
| `tests/ha/test_bridge.py` | New sensor discovery and state (known and unknown). Outdoor slider: discovered only on `all_denon.toml`; its command (valid, out of range, not a number) and its state, like the indoor Volume slider's tests. |
| `tests/test_app.py` | App end-to-end on the fake serial amp with `all_denon.toml`: both receivers' configs render (`DEV=1` and `DEV=0`), HA sees the new sensor. |
