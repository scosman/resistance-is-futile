---
status: complete
---

# Phase 3: Amp layer

## Overview

Builds `stereo.amp`: the believed-state model (a level *range*, not a number), the `AmpDriver` protocol (the RS-232 seam), `IrAmpDriver` (named commands → IR chunks through an `IrTransport`, updating the believed state only from confirmed sends), and `AmpReconciler`, the single task that owns the transmitter and drives the believed state toward the Controller's desired state: priority loop, debounce, chunking with latest-wins, zone round-robin, preset/floor anchors, and the Fix / Repair / Nightly maintenance jobs. Everything is tested in virtual time against `FakeIrTransport` → `FakeDenonAmp`. No Controller (Phase 4).

## Steps

1. **`src/stereo/ir/codes.py`**: move `DENON_TOP_DB = 18.0` here (an AVR-888 fact the driver needs for the fully unknown range); `ir/fake.py` imports it from there.

2. **`src/stereo/amp/model.py`** (add to the existing `ZoneId`, `Level`, `db_to_level`, `level_to_db`):
   ```python
   SAFE_LEVEL: Level = -80            # -40 dB: highest level an anchor may jump up to

   @dataclass(frozen=True)
   class LevelRange:
       lo: Level; hi: Level           # lo <= hi, else ValueError
       @classmethod
       def at(cls, level) -> LevelRange
       exact: bool
       def __contains__(self, level) -> bool
       def shifted(self, delta, floor, top) -> LevelRange     # confirmed presses: both ends move, clamped
       def spread(self, delta, floor, top) -> LevelRange      # unknown outcome: only the far end moves
       def including(self, level) -> LevelRange               # preset outcome unknown

   @dataclass(frozen=True)
   class ZoneState:
       on: bool | None                # None = unknown (a power send failed mid-way)
       input: str | None              # None = unknown
       level: LevelRange

   @dataclass(frozen=True)
   class AmpState:
       zones: Mapping[ZoneId, ZoneState]
       ready_at: float = -inf         # monotonic time the amp accepts commands
       standby: bool                  # no zone believed on
       def with_zone(self, zone, **changes) -> AmpState

   @dataclass(frozen=True)
   class ZoneDesired:
       on: bool; input: str; level: Level
   ```
   `on: bool | None` departs from the architecture's `on: bool`: if a zone ON/OFF send fails after starting, assuming either outcome can leave the software stepping a zone that is really off (ignored presses → the believed level drifts from the real one → a later up-sequence can exceed the cap). Unknown makes the reconciler resend the discrete code first.

3. **`src/stereo/amp/driver.py`**:
   ```python
   @dataclass(frozen=True)
   class ZoneCaps:
       step: int; floor: Level; top: Level; cap: Level
       presets: tuple[Level, ...]; anchor: Literal["preset", "floor"]
       range_presses: int; inputs: frozenset[str]
       def unknown_range(self) -> LevelRange          # floor..top
       def anchor_ceiling(self, lo) -> Level          # max(lo, min(SAFE_LEVEL, cap))

   class SafetyError(AssertionError): ...            # a send would break a volume invariant

   class AmpDriver(Protocol):
       @property state -> AmpState; @property connected -> bool
       @property chunk_presses -> int                  # most presses one step() takes
       def caps(self, zone) -> ZoneCaps
       async def zone_power(self, zone, on) -> None
       async def power_off(self) -> None                # POWER_OFF, end of the nightly reset
       async def select_input(self, zone, name) -> None
       async def step(self, zone, presses) -> None      # signed, 1 <= |presses| <= chunk
       async def preset(self, zone, level) -> None
       async def wait_ready(self) -> None
   ```
   `cap` and `inputs` are additions to the spec's `ZoneCaps` so the reconciler (and a later RS-232 driver) need nothing but the driver.

4. **`src/stereo/amp/ir_driver.py`**: `IrAmpDriver(transport, cfg: AmpConfig, ir: IrConfig, clock, initial: AmpState, on_change)` and `initial_state(cfg) -> AmpState` (power, input and level all unknown: `on = None`). Every method `await wait_ready()` first (the amp ignores everything while settling), sends `chunk(code, n, press_gap_ms)` at `carrier_for(code)`, and updates `state` only after `send` returns, then calls `on_change(state)`.
   - `zone_power(z, on)`: MAIN_ON/OFF or ZONE2_ON/OFF. Confirmed → `on`; ON while believed standby → `ready_at = now + settle_s`. Unknown → `on = None`, and `ready_at` pushed out as if it woke.
   - `power_off()`: POWER_OFF. Confirmed → every zone off; unknown → zones believed on become `None`.
   - `select_input`: confirmed → `input = name`; unknown → `None`. Unknown name → `ValueError`.
   - `step(z, n)`: requires the zone believed on, `1 <= |n| <= chunk_presses`, and for `n > 0` `hi + n·step <= cap` (else `SafetyError`). Confirmed → `shifted`; unknown → `spread`.
   - `preset(z, level)`: requires the zone on, `level in caps.presets` and `level <= caps.anchor_ceiling(lo)` (else `SafetyError`), so an anchor never lands above -40 dB or above a cap that is lower. Confirmed → exact; unknown → `including(level)`.
   - `IrSendUnknown` updates the state then re-raises; `IrNotConnected` changes nothing and re-raises (the reconciler waits for the connection and recomputes the same unit).
   - Each sequence logged at INFO (`zone`, `cmd`, `count`) on logger `stereo.amp`.

5. **`src/stereo/amp/reconciler.py`**:
   ```python
   @dataclass(frozen=True) class FixJob:     zones: tuple[ZoneId, ...]
   @dataclass(frozen=True) class RepairJob:  zone: ZoneId; then_off: bool = True
   @dataclass(frozen=True) class NightlyJob: zones: tuple[ZoneId, ...]
   type Job = FixJob | RepairJob | NightlyJob
   type JobOutcome = Literal["done", "dropped"]

   class AmpReconciler:
       def __init__(self, driver, clock, *, debounce_s,        # chunk size from the driver
                    on_job_done: Callable[[Job, JobOutcome], None] | None = None,
                    retry_s: float = 1.0) -> None
       def set_desired(self, zone, d: ZoneDesired, *, playing: bool) -> None
       def desired(self, zone) -> ZoneDesired | None
       def playing(self, zone) -> bool
       def request(self, job: Job) -> None
       def on_connection(self, connected: bool) -> None   # wire the transport callback here
       @property idle -> bool
       async def wait_idle(self) -> None
       async def run(self) -> None                          # forever
   ```
   - Starts with no desired state for any zone (no opinion = nothing to do), so startup sends nothing; the Controller sets desired when it has one.
   - Loop: wait for the amp to be ready (so nothing is planned before a power-on settle), clear the wake event, compute `next_action()`; if not connected or nothing runnable, wait for a wake or the earliest debounce deadline (`clock.call_at`); else run one unit. `IrSendUnknown` → warning, continue. `IrNotConnected` → wait for a wake or `retry_s`. Job callbacks are emitted from the loop, never from inside `set_desired`/`request`.
   - `next_action`: per zone, the zone's next unit (its job task if it has one, else: desired on → power on / input / volume; desired off → power off). A power-on unit anywhere wins (settle starts early); otherwise zones round-robin. When every zone part of a nightly job is resolved, its POWER_OFF unit runs (skipped if any zone is desired on).
   - Volume unit (target `t` clamped to `[floor, cap]`, range `[lo, hi]`): debounced (`debounce_s` since the desired level last changed); exact → step `(t - lo) // step` clipped to `±chunk` and to the cap; partly known and playing (any width) → the same from `hi`, no anchor (functional spec: anchors only while silent; the standby repair re-anchors); fully unknown (`[floor, top]`) and playing → the normal anchor rule (preset at or below `anchor_ceiling(lo)`, else floor), then the target; inexact and silent → anchor. Playback starting abandons a floor anchor in progress (unless a Fix holds it).
   - Anchor: `preset` → the highest configured preset `<= anchor_ceiling(lo)`, one press; no candidate or `floor` → down-presses in chunks, `ceil((hi - floor) / step) + 2` in total (remaining count kept per zone; restarted from the new range after an unknown send).
   - Jobs, as per-zone tasks:
     - `FixJob`: each zone believed on gets a forced anchor, whatever the range. While playing (the only anchor allowed then): a preset only as a drop (`p <= lo`), otherwise (or with the floor method) the floor anchor; zones off are skipped. Then the normal volume path steps back.
     - `RepairJob`: power on if needed, forced anchor (any range), step to the desired level (re-anchoring if a send leaves the range inexact), select the desired input, then zone off if `then_off` and the zone isn't desired on (`then_off=False`: done before the off). Requires a desired state. Dropped when `set_desired(..., playing=True)` arrives for the zone, or at once if requested while the zone is playing. Normal power-off waits while a task is pending.
     - `NightlyJob`: a repair task per zone, then POWER_OFF. A new task for a zone replaces the old one (old part dropped), except that a Fix part for a zone already under repair is done at once (the repair anchors anyway).
   - `on_job_done(job, outcome)` once every part is resolved: `done` if all parts finished, else `dropped`.
   - Any other exception in a unit is logged (`reconciler stopped`) and re-raised: fail-stop.

6. **`tests/amp/rig.py`** + **`tests/amp/conftest.py`** (`make_rig` fixture): a `Rig` (FakeClock, `FakeDenonAmp` from the option1 config, `FakeIrTransport`, `IrAmpDriver`, `AmpReconciler` running as a task) with helpers: `settle()` (run until idle), `sent()` (decoded commands), `truth(zone)`, `believed(zone)`, and a check that the reconciler task hasn't crashed. Every press is checked: no zone above its cap, and no non-volume-up press raises a level above min(-40 dB, cap); presets pressed while a zone plays are recorded.

## Tests

- `tests/test_model.py` (extend): `LevelRange` rejects lo > hi; `exact`, `in`; `shifted` clamps both ends; `spread` up/down moves only the far end; `including`; `AmpState.standby` with `None` zones; `with_zone`.
- `tests/amp/test_ir_driver.py`:
  - `initial_state` is fully unknown (`on = None`); `anchor_ceiling` including a cap below -40 dB; `caps` from config (levels, presets, inputs, cap, top).
  - zone on from standby sets `ready_at`; second zone on doesn't; methods wait for `ready_at` (fake amp never sees an ignored_settle press).
  - step updates the range and the fake amp agrees; chunk size and sign validated; step on an off zone raises.
  - cap: up-step that could take `hi` above the cap raises `SafetyError` and sends nothing; with a fully unknown range every up-step raises.
  - preset: exact on success; not a configured preset → `ValueError`; above `anchor_ceiling(lo)` → `SafetyError`, including a zone capped below -40 dB.
  - `IrSendUnknown` per method: up/down spread, preset including, input `None`, power `None` (and settle pushed out), `power_off` → `None` for zones that were on; exception re-raised; true amp level stays inside the believed range.
  - `IrNotConnected` leaves the state unchanged.
  - `on_change` called after every confirmed or unknown update; gaps from `press_gap_ms` in the timings.
- `tests/amp/test_reconciler.py` (virtual time, full stack to `FakeDenonAmp`):
  - startup with no desired sends nothing; `set_desired` matching the believed state sends nothing.
  - fast start: exact state, desired on → only MAIN_ON.
  - slow start: input differs → ON, settle, input, steps; volume burst during settle → only the final target is stepped to.
  - burst of 20 level changes in 300 ms → one sequence, started `debounce_s` after the last.
  - chunking: a long move is sent as chunks of `chunk_presses`; target reversal mid-sequence reverses at the next chunk.
  - two zones: round-robin interleaves chunks (neither waits more than one chunk); both zones on together.
  - cap: desired above the cap stops at the cap; fully unknown range while silent anchors before any up-step; a zone capped below -40 dB floor-anchors instead of jumping to the -40 dB preset.
  - anchors (silent): preset picks the highest preset ≤ anchor_ceiling(lo) (from -10 dB → -20 preset; from -60 dB → -40 preset); no candidate → floor; floor anchor sends `ceil((hi-floor)/step)+2` down-presses then steps up; with a no-preset fake amp and `anchor = "floor"` the repair ends exact.
  - partly known range while playing (narrow, and wide) → steps from `hi`, no anchor; fully unknown while playing → -40 dB preset then the target (floor-method zone: floor anchor, not abandoned by a volume change); same while silent → anchor; Zone 2 chunk failing mid-song → no anchor, real level stays below the target; resuming playback abandons a silent floor anchor.
  - transmit failure mid-chunk → range widens → next silent adjustment anchors; true level always inside the range and never above the cap.
  - `IrNotConnected` (disconnected transport and injected failure) → nothing changes, work resumes on reconnect / after `retry_s`.
  - power-off when desired off; zone believed `None` gets the discrete code resent.
  - jobs: Fix anchors zones that are on (even exact and playing) then steps back, skips zones that are off, reports `done`; Repair: anchor → back to desired level → input → off, `done`; Repair preempted by playing → `dropped`, zone stays on; Repair on an off zone powers it on first; Repair without desired → `ValueError`; Nightly: zones on, settle, repair both, POWER_OFF, `done`; Nightly preempted → no POWER_OFF; Fix on a zone under repair resolves at once; Fix while playing below every preset floor-anchors (no jump up); Repair requested while playing → `dropped` at once; a bug in a unit is logged and stops the loop.
  - `wait_idle` returns only at quiescence.
  - hypothesis: random sequences of desired changes (including levels above the cap and below the floor), playing flags, jobs, injected transmit failures, disconnects and time steps; after every step the fake amp's true level is inside the believed range and never above the cap, and the reconciler task hasn't crashed; no preset is pressed on a playing zone unless a Fix was requested (then only as a drop) or the believed range was fully unknown at send start; at quiescence exact zones equal their (clamped) desired level and on/off matches. Run twice: the option1 config, and Zone 2 capped at -45 dB (below -40 dB) so the cap side of the anchor ceiling is exercised.
