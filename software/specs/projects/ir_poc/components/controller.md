---
status: complete
---

# Component: Controller, reconciler, volume and safety

Packages `stereo.amp` and `stereo.control`. The policy core: what each zone should be doing, and how the IR driver gets the amp there without ever being too loud.

## Level model: a range, not a number

Over IR the software never reads the amp, so the believed level is stored as a **range**:

```python
Level = int                      # half-dB; -40.0 dB == -80

@dataclass(frozen=True)
class LevelRange:
    lo: Level
    hi: Level
    @property
    def exact(self) -> bool: return self.lo == self.hi
```

`ZoneState.level` is a `LevelRange`. Exact after a preset, after reaching the floor, or after any confirmed step from an exact level. Updates (with `floor` and `top` the zone's range ends):

| Event | New range |
|---|---|
| Confirmed n up-presses | `lo+n·step`, `hi+n·step`, each clamped to `top` |
| Confirmed n down-presses | `lo-n·step`, `hi-n·step`, each clamped to `floor` |
| Up chunk of n, `IrSendUnknown` (0..n may have happened) | `lo` unchanged, `hi+n·step` (clamped) |
| Down chunk of n, `IrSendUnknown` | `lo-n·step` (clamped), `hi` unchanged |
| Preset p confirmed | `p, p` |
| Preset `IrSendUnknown` | `min(lo,p)`, `max(hi,p)` |
| No saved state at all | `floor, top` (fully unknown) |

This one structure covers exact tracking, "unknown", and partial knowledge after a failed or interrupted sequence. It also makes the safety rule simple: **never send an up-step that could take `hi` above the cap.**

## Volume curve (curve.py)

Per zone, from config `min_db`, `cap_db`, `step`:

```python
class VolumeCurve:
    def from_airplay(self, airplay_db: float) -> Level
        # -144 (mute) or anything < -30 → min. Clamp to [-30, 0].
        # db = min_db + (airplay_db + 30) / 30 * (cap_db - min_db)
        # quantize to the zone step (nearest), clamp to [min, cap]
    def from_pct(self, pct: float) -> Level      # Record Volume / P2 slider: airplay_db = pct/100*30 - 30
    def to_pct(self, level: Level) -> float      # for HA display; clamped 0..100
    def offset(self, level: Level, offset_db: float, other: "VolumeCurve") -> Level
        # Option 1 Zone 2: level + offset, quantized/clamped by the Zone 2 curve
```

Linear in dB because AirPlay's slider is linear in its own dB ("set volume to 80" = -6 AirPlay dB). Bad input (NaN, None, a parse failure upstream) never reaches the curve: the metadata parser drops it.

## AmpDriver and IrAmpDriver (amp/driver.py, amp/ir_driver.py)

```python
@dataclass(frozen=True)
class ZoneCaps:
    step: int                     # half-dB per press
    floor: Level; top: Level      # range ends (floor = level after stepping below the bottom)
    cap: Level                    # nothing may ever take the zone above this
    presets: tuple[Level, ...]    # usable anchors (config presets_db)
    anchor: Literal["preset", "floor"]
    range_presses: int
    inputs: frozenset[str]        # input names the zone accepts

class IrAmpDriver(AmpDriver):
    def __init__(self, transport: IrTransport, cfg: AmpConfig, ir: IrConfig, clock: Clock,
                 initial: AmpState, on_change: Callable[[AmpState], None]) -> None
```

- `zone_power(z, True)`: sends MAIN_ON / ZONE2_ON. If the amp was in standby, sets `ready_at = now + settle_s`. `zone_power(z, False)`: MAIN_OFF / ZONE2_OFF.
- `select_input(z, name)`: `await wait_ready()`, one press of the input code.
- `step(z, n)`: `await wait_ready()`, one chunk of |n| presses of VOL_UP/VOL_DOWN; updates the range per the table.
- `preset(z, level)`: `await wait_ready()`, one press.
- Every method updates `state` only after `transport.send` returns, then calls `on_change`. `IrNotConnected` is retried by waiting for the connection (nothing was sent); `IrSendUnknown` updates the range as above and re-raises to the reconciler, which logs it and carries on.

A later RS-232 driver implements the same protocol with exact sets and real queries; `step` and `preset` become no-ops behind a `set_level` fast path (not designed here).

## AmpReconciler (amp/reconciler.py)

One task. Owns the driver (and so the transmitter). Inputs from the Controller:

```python
def set_desired(self, zone: ZoneId, d: ZoneDesired, *, playing: bool) -> None   # sync, wakes the loop
def request(self, job: Job) -> None
Job = FixJob(zones) | RepairJob(zone, then_off=True) | NightlyJob(zones)
```

`playing` tells the reconciler whether audio is currently audible on that zone (an active, unpaused target, or the record player). It decides which anchors are allowed.

### Loop

```
forever:
    wait until woken (desired changed, job queued, transport reconnected) or a debounce deadline passes
    if transport not connected: continue (state is kept; work resumes on reconnect)
    action = next_action()
    if action is None: continue
    run action (at most one chunk / one press), catching IrSendUnknown (log, continue)
```

`next_action()` picks one unit of work, in this order:

1. **Power on.** Any zone with `desired.on and not state.on` → `zone_power(z, True)`. First, so the settle clock starts as early as possible.
2. **Running job step.** If a job is running and not preempted, its next unit (below).
3. **Input.** Zone on and `state.input != desired.input` → `select_input`.
4. **Volume.** Zone on and the desired level differs from the believed range: if the desired level changed less than `debounce_ms` ago, set the debounce deadline and skip; else `volume_unit(z)`.
5. **Power off.** Zone with `not desired.on and state.on` and no repair job pending for it → `zone_power(z, False)`.

Between zones, volume units alternate (round-robin), so one zone's long sequence delays the other by at most one chunk.

### volume_unit(z): one chunk toward the target

With target `t` and believed range `[lo, hi]`:

- **Exact (`lo == hi`):** `n = (t - lo) / step`, clipped to `±chunk_presses`, and for `n > 0` also clipped so `hi + n·step ≤ cap`. Send `step(z, n)`.
- **Partly known and playing (any width):** step as if the level were `hi` (so the real level never ends above `t`). Volume changes don't anchor a partly known range while playing (functional spec: anchors "never jump up" and run "only while silent"); the standby repair re-anchors later.
- **Fully unknown (`[floor, top]`, state lost or amp power-cycled) and playing:** the normal anchor rule (below): a preset at or below `max(lo, min(SAFE, cap))` (the -40 dB preset, or nothing for a zone capped lower), falling back to the floor anchor when no preset qualifies or the zone is floor-method; then step to `t`. With the state unknown this is the quickest safe recovery and stays within safety invariant 2; stepping down from the top instead would leave the zone near the floor for the whole session, and a floor anchor takes minutes through silence. A volume change during a floor anchor doesn't abandon it.
- **Inexact and silent:** anchor first (below), then the next unit steps from the exact level. A floor anchor in progress is abandoned when playback starts.

### Anchors

- **preset:** candidates = zone presets `p ≤ max(lo, min(SAFE, cap))` with `SAFE = -80` (-40 dB). Choose the highest candidate (while silent). Every possible actual level is either above it (so it is a drop) or below the lower of -40 dB and the cap (so the jump lands on a quiet level that is never above the cap, even for a zone capped below -40 dB). `IrAmpDriver.preset` enforces the same ceiling. While playing (Fix only) the candidates are `p ≤ lo`, drops only; a preset zone below every preset falls back to the floor anchor (also a drop). The 0 dB preset is never a candidate: the defaults list only -20 and -40, and config validation rejects any preset above -20 dB. A preset above the zone's cap (e.g. -20 dB with Zone 2's -25 dB cap) stays usable: by the rule above it is only chosen when `lo` is already at or above it, so it is always a drop.
- **floor:** step down `ceil((hi - floor) / step) + 2` presses in chunks; each confirmed chunk narrows `hi` toward `floor`. Done when `hi == floor`, at which point `lo == hi == floor`. Allowed while silent, and while playing only when the user pressed Fix.
- If a zone's method is `preset` but no candidate exists, it falls back to `floor`.

### Jobs

Jobs are small state machines run one unit at a time by the loop, so normal work (power-on, volume) can interleave and preempt them.

- **RepairJob(zone, then_off=True)**, at standby (`then_off=False`: the job reports done once restored, before the off; a zone desired off is still powered off by the normal path): power the zone on if it isn't, anchor (any method; the zone is silent), step to the zone's **desired level**, select the **desired input**, then, if `then_off` and the zone isn't desired on, zone off. Contract: while the repair runs, the zone's desired state holds what it restores (`on = False`, `input = airplay_input`, `level = last_level`, `playing = False`); the repair itself owns the power-on and the final off, and normal power-off waits until it is resolved. Preempted if `set_desired(..., playing=True)` arrives for the zone (AirPlay resumed, record player on): the job is dropped, and whatever was confirmed so far stays in the range. A repair requested for a zone that is playing is dropped at once. A repair requires a desired state (`request` raises otherwise).
- **FixJob(zones)** (HA button): first a power resync for each zone with a desired state: re-send the discrete power code for the desired state (ZONE ON / ZONE OFF) and, for a zone desired on, its input, whatever the believed state says (IR is never read back, so a missed ON otherwise leaves the zone believed on but really off, and nothing would ever send it again). Both codes are idempotent on the amp. A resent ON waits out the settle window, since the amp may really be in standby. Then, for each zone that is on, anchor immediately, even while playing (the user pressed the button; Fix is the only anchor allowed while playing: a preset only as a drop, otherwise the floor anchor, which is always a drop), then the normal volume loop steps back to the desired level. Zones that are off are not anchored.
- **NightlyJob(zones)**: zones on (`zone_power`), `wait_ready`, then a RepairJob per zone, then POWER_OFF as a final "everything off". Preempted like RepairJob.

## Controller (control/controller.py)

The single owner of policy state. Consumes one `asyncio.Queue` of `ReceiverEvent | HaCommand | TimerEvent`. Every handler is synchronous (no awaits): it updates state, recomputes desired, and calls the reconciler, the outdoor controller and the store. That makes each handler atomic and easy to test.

```python
@dataclass
class TargetState:
    active: bool = False         # between active_start and active_end
    paused: bool = False
    airplay_db: float | None     # latest receiver volume (persisted)
    @property
    def playing(self) -> bool: return self.active and not self.paused

@dataclass
class ControllerState:
    targets: dict[str, TargetState]
    record_on: bool
    record_since: datetime | None
    owner: dict[ZoneId, str | None]   # "airplay:<key>" | "record" | None
    last_level: dict[ZoneId, Level]   # last desired level per zone (resume level)
```

### Ownership

A zone has at most one owner. It is on while it has an owner, or while its standby repair hasn't finished.

- `active_start` or `resume` for target T: T takes every zone in `T.zones` **that is not held by the record player** and **not blocked by the Kitchen Speakers switch** (the record player and the kitchen switch both win). Cancels those zones' standby timers. If the record player is on, its zones stay on Phono and T drives none of them (sources are always aligned).
- `pause` or `active_end` for T (also `process_exited`): T stays owner but is not playing; start the zones' standby timers (`standby_delay_s`).
- Record switch on: record takes `record_player.zones` (main + zone2), preempting any AirPlay owner there. Zone 2 is subject to the Kitchen Speakers switch (skipped when it is off). Starts the auto-off timer (`auto_off_h`, measured from `record_since`, which is persisted, so a restart doesn't extend it). Sources are always aligned: when both zones are on, they play the same source (Phono under the record player, AirPlay input under AirPlay).
- Record switch off, or auto-off: record releases its zones. A zone with an active, playing AirPlay target is re-owned by it (input switches to CD at once); otherwise the zone is released (standby).
- Kitchen Speakers switch off: if AirPlay or the record player owns Zone 2, it is released at once. While off, neither AirPlay starts/resumes nor the record player take Zone 2.
- Kitchen Speakers switch on: if the record player is on and Zone 2 has no owner, the record player takes Zone 2 (Phono at the offset level). Otherwise, if the driving AirPlay target is active, Zone 2 joins (if paused, with a standby timer). If neither is active, Zone 2 joins on the next start.
- Session reset: the record player switching on or off starts a new session and turns the Kitchen Speakers switch back on. The AirPlay session-end rule (on again after `standby_delay_s` with no AirPlay playing) also resets it.
- One volume: AirPlay volume events update `last_level[main]` even while the record player owns main, so the HA Volume slider always tracks the AirPlay level and the amp volume changes.
- Release to a standby repair (standby expiry, record off): `last_level[zone]` is first set to the driving target's AirPlay level when known, so the repair restores the AirPlay resume level (Power On Level = Last).

### Desired state per zone

```
owner == "airplay:T":   on, input = zone.airplay_input,
                        level = curve(T.airplay_db)            (main, or the only zone)
                              = offset(main level, zone2_offset_db)  (Zone 2 in Option 1)
owner == "record":      on, input = record_player.input,
                        level = last_level[main]                       (main)
                              = offset(main level, zone2_offset_db)    (Zone 2, same as AirPlay)
                        (Volume pct → curve.from_pct → new last_level)
owner is None:          off (also while a repair is pending: the repair powers the zone
                        on and off itself), input/level = airplay_input / last_level
                        (what the repair restores), playing = False
```

Volume events update `T.airplay_db` (persisted) whether or not T is active; desired only changes while T owns the zone. So volume arriving before `active_start` is simply the starting level when it does start.

### Timers (control/scheduler.py)

- **Standby timer**, per zone: posts `TimerEvent("standby", zone)`. On fire, if the zone's owner isn't playing: owner = None, `reconciler.request(RepairJob(zone))`.
- **Record auto-off**: posts `TimerEvent("record_auto_off")`.
- **Session end**: posts `TimerEvent("session_end")`. Fired when Zone 2's driving target hasn't played for `standby_delay_s`. Turns the Kitchen Speakers switch back on. Armed on pause / active_end / process_exited; cancelled on active_start / resume. `restart=False` (like standby: a second pause doesn't push it out).
- **Nightly**: computes the next local `nightly_reset` time; at fire, runs the job only if every zone is off, no target is active and the record player is off. Otherwise it logs "skipped" and waits for the next night. `last_nightly` is persisted.

Timers use the injected `Clock` (`monotonic()`, `now()`, `call_at()`), so tests run in virtual time.

### HA commands

- `fix_volume` → `FixJob(zones that have a desired state)`, on or off.
- `record_player(on)` → ownership rules above.
- `kitchen_speakers(on)` → ownership rules above. On/off only; no volume control. Zone 2 keeps the fixed `zone2_offset_db` from main. Not persisted: a restart turns it back on.
- `volume(pct)` → `last_level[main] = curve.from_pct(pct)`; if main is on (any owner), desired level updates immediately. The slider ("Volume") always shows and controls the Denon main level, whether or not AirPlay or the record player is active. AirPlay's own saved volume is untouched (one-way protocol), so the next AirPlay volume event moves the amp back to the curve of that value.
- `zone2_volume(pct)` (P2): reserved, not implemented in this project.

### Startup

1. Load `StateStore` (file, else retained MQTT, else fully unknown ranges).
2. Targets all inactive. Zones believed on are given standby timers, so a restart during playback that never resumes still ends in a repair and off.
3. Record player: restored from saved state with its original `since` (auto-off continues).
4. Reconciler starts with desired = believed state (no IR sent at startup).

## Outdoor controller (outdoor.py)

Separate from the amp path, same pattern: `active_start`/`resume` for an outdoor target → `HomebridgeRest.switch(plug_accessory, on=True)` (cancels its standby timer); `pause`/`active_end` → standby timer; fire → `switch(off)`. Volume is shairport's software volume, so `stereo` only logs it. The plug's state is not tracked (Homebridge is the source of truth); a failed REST call is retried 3× with backoff and on the next transition.

## HA entities (ha/bridge.py)

MQTT discovery under `homeassistant/`, one device "Stereo", availability `stereo/status` (LWT `offline`, `online` after connect):

| Entity | Type | Topic(s) |
|---|---|---|
| Fix stereo volume | button | cmd `stereo/cmd/fix` |
| Record Player | switch | cmd `stereo/cmd/record`, state `stereo/record` (retained) |
| Kitchen Speakers | switch | cmd `stereo/cmd/kitchen`, state `stereo/kitchen` (retained) |
| Volume | number 0–100, slider | cmd `stereo/cmd/record_volume`, state `stereo/main/pct` (retained) |
| Main volume / Zone 2 volume | sensor (dB) | `stereo/<zone>/db`; attributes `exact`, `lo_db`, `hi_db` |
| Main / Zone 2 power | binary_sensor | `stereo/<zone>/on` |
| Main / Zone 2 input | sensor | `stereo/<zone>/input` |
| `<target>` playing | binary_sensor | `stereo/target/<key>/playing` |
| IR connected | binary_sensor (diagnostic) | `stereo/ir_connected` |

Command topics are subscribed non-retained, and any message with the retain flag is ignored, so a retained command can never replay at startup. State topics are published retained on change and on (re)connect.

## Safety

Invariants, each enforced in code and covered by a test:

1. **Cap:** no up-step is sent that could make `hi` exceed the zone cap (reconciler clip plus an assertion in `IrAmpDriver.step`). Covers curve bugs, offsets and record volume too.
2. **Anchor never jumps loud:** an anchor's target is ≤ `max(lo, min(-40 dB, cap))`.
3. **Curve bounds:** every desired level is in `[min_db, cap_db]` (pydantic validation of config, clamp in the curve).
4. **Bad input is no change:** unparsable `pvol`, NaN or out-of-range values are dropped by the parser; the Controller never receives them.
5. **Startup sends nothing:** the reconciler starts with desired = believed state, so a restart can't trigger a volume move.
6. **Unknown never steps up:** with a fully unknown range (`hi = top`), invariant 1 blocks every up-step until an anchor has run.

Hypothesis stateful tests drive random sequences of events (receiver events, HA commands, timer fires, transport failures) through Controller → reconciler → `IrAmpDriver` → `FakeIrTransport` → `FakeDenonAmp`, and check after every step that the fake amp's true level is within the believed range and never above cap. At quiescence (no work pending) it must equal the desired level whenever the range is exact.

## Tests (scenarios, in addition to the property tests)

Each runs in virtual time with the full stack down to `FakeDenonAmp`, and asserts the amp's final true state and the IR commands sent:
- Fast start: exact state, AirPlay start → only MAIN_ON sent.
- Slow start: input differs → ON, settle, input, steps; volume burst during settle → only the last target is stepped to.
- Volume burst of 20 events in 300 ms → one debounced sequence.
- Cancel: target changes mid-sequence → direction reverses at the next chunk.
- Pause 5 min → repair (both anchor methods; preset and no-preset fake amps) → airplay input → off; resume at 4 min → nothing sent.
- Option 1: both zones on together; Zone 2 follows main with the offset; standby repairs both.
- Record player: on from standby; Volume slider moves main; off → input back to CD, repair, off; auto-off after 4 h (virtual); AirPlay start keeps record player on (main stays on Phono, Zone 2 goes to AirPlay); AirPlay volume updates main's level under the record player.
- Volume change while playing with a partly known range (e.g. after a failed chunk) → steps from `hi`, no anchor; the same while silent → anchor then back; a fully unknown range while playing → the -40 dB preset (floor anchor for a floor-method zone) then the target.
- Fix while playing: power and input resent, then preset as a drop then back; below every preset → floor anchor then back; floor method → floor anchor then back.
- Fix after a missed ZONE ON (amp in standby, believed on): ON resent, settle waited, input resent, anchored, back at the desired level. Fix on zones desired off resends ZONE OFF only.
- Transmit failure mid-chunk → range widens → while playing, steps from `hi` (never above the target); the next silent adjustment or the standby repair anchors; never above cap.
- Nightly: runs when idle; skipped when anything is on, and runs the next night.
- Restart: saved state reloads, no IR at startup, standby timers for zones believed on.
